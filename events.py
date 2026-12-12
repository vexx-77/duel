import asyncio
import contextvars
import json
import logging
import os
import random
import time
from contextlib import suppress
from datetime import datetime
from config import ADMIN_IDS, DATA_DIR, GLOBAL_DIR, MSK
from storage import store
from evlog import evt

ACT = {}
FILE = os.path.join(GLOBAL_DIR, "event.json")
LEN = 1800
MULT = 2.5
EVENTS = [("mult", 60), ("disc", 40)]
FROM_MIN, TO_MIN, STEP = 8 * 60, 20 * 60, 10  # окно старта по МСК, шаг 10 минут
STATE = {"day": "", "chats": {}}  # у каждого чата своё событие: STATE["chats"][str(chat_id)]
DISC = contextvars.ContextVar("disc_pct", default=0.0)


def _ev(cid):
    e = STATE["chats"].get(str(cid))
    if e and e.get("started") and not e.get("done") and time.time() < e["end"]:
        return e
    return None


def mult_chat(cid):
    e = _ev(cid)
    return MULT if e and e["kind"] == "mult" else 1.0


def _any_active():
    return any(_ev(k) for k in list(STATE["chats"]))


async def _user_gids(uid):
    from social import user_chats_sync
    return await asyncio.to_thread(user_chats_sync, uid)


async def mult_user(chat, uid):
    """Множитель наград: в группе — по событию этого чата, в личке — если событие идёт хотя бы в одном чате игрока."""
    if chat is not None and chat.id < 0:
        return mult_chat(chat.id)
    if not _any_active():
        return 1.0
    return MULT if any(mult_chat(g) > 1 for g in await _user_gids(uid)) else 1.0


async def disc_user(chat, uid):
    """Скидка на шляпы в процентах: в группе — этого чата, в личке — лучшая из чатов игрока."""
    if chat is not None and chat.id < 0:
        e = _ev(chat.id)
        return e["disc"] if e and e["kind"] == "disc" else 0.0
    if not _any_active():
        return 0.0
    best = 0.0
    for g in await _user_gids(uid):
        e = _ev(g)
        if e and e["kind"] == "disc":
            best = max(best, e["disc"])
    return best


def discount(price):
    """Цена со скидкой (процент берётся из контекста обработчика: disc_user → DISC.set)."""
    pct = DISC.get()
    if not pct:
        return price
    return max(1, price - round(price * pct / 100))


def touch(cid):
    now = time.time()
    if now - ACT.get(cid, 0) > 600:
        ACT[cid] = now
        asyncio.get_running_loop().create_task(_save_act(cid, now))


async def _save_act(cid, now):
    with suppress(Exception):
        async with store.tx(("g", cid)) as t:
            t.w(("g", cid))["act"] = now


def load():
    try:
        with open(FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save(d):
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, FILE)


def fpct(x):
    return f"{x:.2f}".replace(".", ",").rstrip("0").rstrip(",")


def hm(ts):
    return datetime.fromtimestamp(ts, MSK).strftime("%H:%M")


def text(e):
    when = f"⏰ До <b>{hm(e['end'])}</b> МСК (30 минут)"
    if e["kind"] == "mult":
        return ("🔥 <b>ЗОЛОТЫЕ ПОЛ ЧАСА</b>\n━━━━━ ✦ ━━━━━\n<blockquote>"
                "💰 Награды за <b>работу</b>, <b>бонус</b> и <b>задания</b> — <b>×2,5</b>\n"
                f"{when}</blockquote>\n<i>Успей сходить на работу, забрать бонус и закрыть задания!</i>")
    return ("🏷 <b>РАСПРОДАЖА ШЛЯП</b>\n━━━━━ ✦ ━━━━━\n<blockquote>"
            f"🎩 Скидка <b>{fpct(e['disc'])}%</b> на все шляпы\n"
            f"{when}</blockquote>\n<i>Открой меню командой /hats и примерь обновку!</i>")


async def chats():
    out = []
    now = time.time()
    for dn in os.listdir(DATA_DIR):
        if dn.startswith("group_") and dn[6:].lstrip("-").isdigit():
            gid = int(dn[6:])
            g = await store.read(("g", gid))
            if not g["gone"] and g["ev"] and now - max(g["act"], ACT.get(gid, 0)) < 3 * 86400:
                out.append((gid, g["pin"]))
    return out


MARKS = ("ЗОЛОТЫЕ ПОЛ ЧАСА", "ЗОЛОТЫЕ ПОЛЧАСА", "РАСПРОДАЖА ШЛЯП")


ALERTED = set()


def _gone(e):
    s = str(e).lower()
    return any(k in s for k in ("not found", "message_id_invalid", "not modified", "message to unpin", "message to delete"))


async def unpin(gid, mid):
    """Открепить сообщение; при неудаче пробует снять последний закреп и сообщает админу бота причину."""
    from ctx import bot
    err = None
    try:
        await bot.unpin_chat_message(gid, mid)
        return True
    except Exception as e:
        err = e
        if _gone(e):
            return True  # сообщения уже нет или оно уже откреплено — делать нечего
    try:  # запасной путь: снять последний закреп без id (он и есть наше событие)
        pm = (await bot.get_chat(gid)).pinned_message
        if pm and pm.message_id == mid:
            await bot.unpin_chat_message(gid)
            return True
    except Exception as e:
        err = e
    logging.error("Событие: не открепил %s в %s: %s", mid, gid, err)
    if (gid, mid) not in ALERTED:
        ALERTED.add((gid, mid))
        for aid in ADMIN_IDS:
            with suppress(Exception):
                await bot.send_message(aid, f"⚠️ Не смог открепить событие в чате {gid} (сообщение {mid}):\n{err}")
    return False


async def sweep():
    """Открепить просроченные закрепы событий, не завися от сохранённого состояния (перезапуск, потеря файла):
    смотрим, что закреплено в чате сейчас, и снимаем своё сообщение-событие старше получаса."""
    from ctx import bot
    now = time.time()
    for dn in os.listdir(DATA_DIR):
        if not (dn.startswith("group_") and dn[6:].lstrip("-").isdigit()):
            continue
        gid = int(dn[6:])
        g = await store.read(("g", gid))
        if g["gone"] or now - max(g["act"], ACT.get(gid, 0)) > 3 * 86400:
            continue
        for _ in range(3):
            try:
                pm = (await bot.get_chat(gid)).pinned_message
            except Exception:
                break
            txt = (pm.text or "") if pm else ""
            if not (pm and pm.from_user and pm.from_user.id == bot.id and any(k in txt for k in MARKS)
                    and now - pm.date.timestamp() > LEN + 120):
                break
            if not await unpin(gid, pm.message_id):
                break
        await asyncio.sleep(0.15)


def plan(now):
    """Своё случайное время старта чата на сегодня: 8:00–20:00 МСК с шагом 10 минут (только будущее)."""
    mid = datetime.now(MSK).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    slots = [mid + m * 60 for m in range(FROM_MIN, TO_MIN + 1, STEP) if mid + m * 60 > now + 30]
    if not slots:
        return {"at": 0, "end": 0, "kind": "mult", "disc": 0, "started": False, "done": True, "mid": 0, "pinned": False, "svc": 0}
    at = random.choice(slots)
    kind = random.choices([k for k, _ in EVENTS], [w for _, w in EVENTS])[0]
    return {"at": at, "end": at + LEN, "kind": kind, "disc": random.randint(5, 15),
            "started": False, "done": False, "mid": 0, "pinned": False, "svc": 0}


SVC_TTL = 15 * 60  # через сколько удалить служебное «бот закрепил сообщение»


async def on_pinned(m):
    """Служебное сообщение о закреплении нашего события: запоминаем и удаляем через 15 минут."""
    pm = m.pinned_message
    e = STATE["chats"].get(str(m.chat.id))
    if not e or not pm or pm.message_id != e.get("mid") or e.get("svc"):
        return
    e["svc"], e["svc_at"] = m.message_id, time.time() + SVC_TTL
    save(STATE)


async def clean_service(now, force=False):
    """Удалить служебные сообщения о закреплении, у которых вышел срок (или все, если force). Уже удалённые — не ошибка."""
    from ctx import bot
    for k, e in list(STATE["chats"].items()):
        if e.get("svc") and (force or now >= e.get("svc_at", 0)):
            try:
                await bot.delete_message(int(k), e["svc"])
            except Exception as ex:
                if not _gone(ex):
                    logging.warning("Событие: не удалил служебное сообщение в %s: %s", k, ex)
            e["svc"] = 0
            save(STATE)


async def start(gid, e, pin):
    from ctx import bot
    e["started"] = True  # сначала помечаем, чтобы перезапуск не отправил событие дважды
    save(STATE)
    try:
        import notify
        kd = "gold" if e["kind"] == "mult" else "sale"
        head, chunks = notify.split(notify.subs(gid, kd))
        s = await bot.send_message(gid, text(e) + notify.tags(head))
    except Exception as ex:
        logging.error("Событие: не отправил в %s: %s", gid, ex)
        e["done"] = True
        return save(STATE)
    e["mid"] = s.message_id
    if pin:
        try:
            await bot.pin_chat_message(gid, s.message_id, disable_notification=False)
            e["pinned"] = True
        except Exception as ex:
            logging.error("Событие: не закрепил в %s: %s", gid, ex)
    save(STATE)
    await notify.replies(gid, s.message_id, chunks)
    evt("event", ek=e["kind"], chat_id=gid, disc=e["disc"])


async def stop(gid, e):
    from ctx import bot
    if e.get("pinned") and e.get("mid"):
        await unpin(gid, e["mid"])
    if e.get("mid"):
        with suppress(Exception):
            await bot.send_message(gid, "⌛ Событие закончилось. Следующее — в случайное время завтра.",
                                   reply_to_message_id=e["mid"], allow_sending_without_reply=True)
    e["done"] = True
    save(STATE)


async def loop():
    global STATE
    last_sweep = 0.0
    while True:
        try:
            if time.time() - last_sweep > 120:
                last_sweep = time.time()
                await sweep()
            st, now = load(), time.time()
            if not isinstance(st.get("chats"), dict):  # старый формат (одно событие на всех)
                st = {"day": st.get("day", ""), "chats": {}}
            today = datetime.now(MSK).strftime("%Y%m%d")
            if st.get("day") != today:
                STATE = st
                for k, e in list(st["chats"].items()):
                    if e.get("started") and not e.get("done"):
                        await stop(int(k), e)
                await clean_service(now, force=True)
                st = {"day": today, "chats": {}}
                save(st)
            STATE = st
            await clean_service(now)
            elig = dict(await chats())
            for gid in elig:
                if str(gid) not in st["chats"]:
                    st["chats"][str(gid)] = plan(now)
                    save(st)
            for k, e in list(st["chats"].items()):
                gid = int(k)
                if e.get("started") and not e.get("done"):
                    if now >= e["end"]:
                        await stop(gid, e)
                elif not e.get("started") and not e.get("done") and now >= e["at"]:
                    if gid in elig:
                        await start(gid, e, elig[gid])
                    else:
                        e["done"] = True
                        save(st)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("events")
        await asyncio.sleep(20)


RECENT = {}


def seen(cid, uid):
    d = RECENT.setdefault(cid, {})
    d[uid] = time.time()
    if len(d) > 80:
        for k in sorted(d, key=d.get)[:20]:
            d.pop(k, None)
