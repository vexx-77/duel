import asyncio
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

BOOST = {"until": 0.0, "kind": "", "mult": 1.0, "disc": 0, "cap": 0}
ACT = {}
FILE = os.path.join(GLOBAL_DIR, "event.json")
LEN = 1800
FROM_H, TO_H = 8, 20.5
EVENTS = [("mult", 60), ("disc", 40)]


def active():
    return time.time() < BOOST["until"]


def mult():
    return BOOST["mult"] if active() and BOOST["kind"] == "mult" else 1.0


def discount(price):
    if not (active() and BOOST["kind"] == "disc"):
        return price
    off = min(round(price * BOOST["disc"] / 100), BOOST["cap"])
    return max(1, price - off)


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


def apply(st):
    BOOST.update(until=st["end"], kind=st["kind"], mult=2.5, disc=10, cap=200)


def hm(ts):
    return datetime.fromtimestamp(ts, MSK).strftime("%H:%M")


def text(st):
    when = f"⏰ До <b>{hm(st['end'])}</b> МСК (30 минут)"
    if st["kind"] == "mult":
        return ("🔥 <b>ЗОЛОТЫЕ ПОЛ ЧАСА</b>\n━━━━━ ✦ ━━━━━\n<blockquote>"
                "💰 Награды за <b>работу</b>, <b>бонус</b> и <b>задания</b> — <b>×2,5</b>\n"
                f"{when}</blockquote>\n<i>Успей сходить на работу, забрать бонус и закрыть задания!</i>")
    return ("🏷 <b>РАСПРОДАЖА ШЛЯП</b>\n━━━━━ ✦ ━━━━━\n<blockquote>"
            "🎩 Скидка <b>10%</b> на все шляпы (не больше 200 💰)\n"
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


async def unpin(gid, mid):
    """Открепить сообщение; при неудаче пробует снять последний закреп и сообщает админу бота причину."""
    from ctx import bot
    err = None
    try:
        await bot.unpin_chat_message(gid, mid)
        return True
    except Exception as e:
        err = e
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


async def start(st):
    from ctx import bot
    apply(st)
    st["msgs"] = {}
    st["started"] = True
    save(st)
    for gid, pin in await chats():
        try:
            s = await bot.send_message(gid, text(st))
        except Exception:
            continue
        st["msgs"][str(gid)] = [s.message_id, False]
        if pin:
            try:
                await bot.pin_chat_message(gid, s.message_id, disable_notification=False)
                st["msgs"][str(gid)][1] = True
            except Exception as e:
                logging.error("Событие: не закрепил в %s: %s", gid, e)
        save(st)
    st["started"] = True
    save(st)
    evt("event", kind=st["kind"], chats=len(st["msgs"]))


async def stop(st):
    from ctx import bot
    for gid, (mid, pinned) in st.get("msgs", {}).items():
        if pinned:
            await unpin(int(gid), mid)
        with suppress(Exception):
            await bot.send_message(int(gid), "⌛ Событие закончилось. Следующее — в случайное время завтра.",
                                   reply_to_message_id=mid)
    st["done"] = True
    save(st)


async def loop():
    last_sweep = 0.0
    while True:
        try:
            if time.time() - last_sweep > 120:
                last_sweep = time.time()
                await sweep()
            st, now = load(), time.time()
            today = datetime.now(MSK).strftime("%Y%m%d")
            if st.get("day") != today:
                if st.get("started") and not st.get("done"):
                    await stop(st)
                d = datetime.now(MSK).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
                at = d + random.uniform(FROM_H, TO_H) * 3600
                if at < now:
                    at = now + random.uniform(60, 600) if datetime.now(MSK).hour < 20 else 0
                kind = random.choices([k for k, _ in EVENTS], [w for _, w in EVENTS])[0]
                st = {"day": today, "at": at, "end": at + LEN, "kind": kind, "started": False, "done": not at}
                save(st)
            if st.get("started") and not st.get("done"):
                if now < st["end"]:
                    apply(st)
                else:
                    await stop(st)
            elif not st.get("started") and not st.get("done") and now >= st["at"]:
                await start(st)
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
