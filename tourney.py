import asyncio
import json
import logging
import os
import random
import time
import types
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn
from contextlib import suppress
from datetime import datetime
import ctx
import events
from config import DIV, GLOBAL_DIR, MSK
from util import esc, fmt
from storage import store
from core import kb, link_name, mention
from evlog import evt
from ctx import bot, r

FEE, STEP, EXTRA_MAX, MIN_P, MAX_P, RISK = 500, 100, 500, 4, 16, 0.25
FILE = os.path.join(GLOBAL_DIR, "tourney.json")
TS = {}
MATCH = {}
RUN = {}
READY_WAIT = 300


def load():
    global TS
    try:
        with open(FILE, encoding="utf-8") as f:
            TS = {int(k): v for k, v in json.load(f).items()}
    except Exception:
        TS = {}


def save():
    tmp = FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({str(k): v for k, v in TS.items()}, f, ensure_ascii=False)
    os.replace(tmp, FILE)


def name(uid, st=None):
    if st and str(uid) in st["players"]:
        return st["players"][str(uid)]["n"]
    return (store.gidx.get(uid) or {}).get("name") or str(uid)


def pot(st):
    return sum(FEE + p["e"] for p in st["players"].values())


def plink(uid, fallback):
    row = {**(store.gidx.get(uid) or {}), "id": uid}
    row["name"] = row.get("name") or fallback
    row["hide_link"] = bool((store.cache.get(("u", uid)) or {}).get("hide_link"))
    return link_name(row, True)  # сообщение регистрации только редактируется — не пингует


def reg_text(st):
    pl = st["players"]
    lines = [f"• {plink(int(u), p['n'])}" + (f" (+{fmt(p['e'])} 💰)" if p["e"] else "") for u, p in pl.items()] or ["<i>пока никого</i>"]
    return (f"🏆 <b>ТУРНИР ВЫХОДНОГО ДНЯ</b>\n{DIV}\n"
            f"Взнос: <b>{fmt(FEE)} 💰</b> · старт в воскресенье в <b>19:00 МСК</b>\n"
            f"Нужно от {MIN_P} до {MAX_P} игроков · игроков: <b>{len(pl)}</b> · банк: <b>{fmt(pot(st))} 💰</b>\n"
            "Выбывание по одной игре; перед матчем нажми «Я здесь».\n"
            "🥇 1 место — 90% базового банка, 🥈 2 место — 10%.\n"
            f"➕ Можно поднять ставку (до +{fmt(EXTRA_MAX)} 💰). Победитель получает надбавку 25% к ней и ставки остальных, "
            "не победившие свою надбавку теряют. Шансов это не меняет.\n"
            f"<blockquote>" + "\n".join(lines) + "</blockquote>")


def reg_kb(gid):
    return kb([Btn(text=f"✅ Участвовать — {fmt(FEE)} 💰", callback_data=f"tn:j:{gid}")],
              [Btn(text=f"➕ Поднять ставку +{STEP}", callback_data=f"tn:x:{gid}"),
               Btn(text="🚪 Выйти", callback_data=f"tn:l:{gid}")])


async def refund_all(st):
    for uid, p in st["players"].items():
        async with store.tx(("u", int(uid))) as t:
            t.w(("u", int(uid)))["coins"] += FEE + p["e"]


async def edit_reg(gid, st):
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(reg_text(st), chat_id=gid, message_id=st["msg"], reply_markup=reg_kb(gid))


@r.callback_query(F.data.startswith("tn:j:") | F.data.startswith("tn:x:") | F.data.startswith("tn:l:"))
async def reg_cb(c: CallbackQuery):
    _, act, gid = c.data.split(":")
    gid = int(gid)
    st = TS.get(gid)
    uid = c.from_user.id
    if not st or st["state"] != "reg":
        return await c.answer("Регистрация закрыта", show_alert=True)
    note = None
    async with store.tx(("u", uid)) as t:
        P = t.r(("u", uid))
        me_ = st["players"].get(str(uid))
        if act == "j":
            if me_:
                note = "Ты уже участвуешь"
            elif len(st["players"]) >= MAX_P:
                note = "Мест нет"
            elif P["coins"] < FEE:
                note = f"Нужно {fmt(FEE)} 💰"
            else:
                t.w(("u", uid))["coins"] -= FEE
                st["players"][str(uid)] = {"n": P["name"], "e": 0}
                note = "Ты в турнире!"
        elif act == "x":
            if not me_:
                note = "Сначала нажми «Участвовать»"
            elif me_["e"] >= EXTRA_MAX:
                note = "Максимальная ставка"
            elif P["coins"] < STEP:
                note = f"Нужно {fmt(STEP)} 💰"
            else:
                t.w(("u", uid))["coins"] -= STEP
                me_["e"] += STEP
                note = f"Ставка +{STEP}"
        else:
            if not me_:
                note = "Ты не участвуешь"
            else:
                t.w(("u", uid))["coins"] += FEE + me_["e"]
                st["players"].pop(str(uid))
                note = "Взнос возвращён"
    save()
    await edit_reg(gid, st)
    await c.answer(note)


async def open_reg(gid, pin, wk):
    st = {"week": wk, "state": "reg", "players": {}, "msg": 0, "pinned": False}
    try:
        s = await bot.send_message(gid, reg_text(st), reply_markup=reg_kb(gid))
    except Exception:
        return
    st["msg"] = s.message_id
    if pin:
        with suppress(Exception):
            await bot.pin_chat_message(gid, s.message_id, disable_notification=True)
            st["pinned"] = True
    TS[gid] = st
    save()
    import notify
    await notify.replies(gid, s.message_id, notify.split(notify.subs(gid, "tour"), head=False)[1])
    evt("tourney_open", chat={"id": gid, "title": "", "type": "group"})


async def finish_reg(gid, st, text):
    if st.get("pinned"):
        with suppress(Exception):
            await bot.unpin_chat_message(gid, st["msg"])
    with suppress(Exception):
        await bot.send_message(gid, text, reply_to_message_id=st["msg"])
    st["state"] = "done"
    save()


async def cancel(gid, st, why):
    await refund_all(st)
    await finish_reg(gid, st, f"🏆 Турнир отменён: {why}. Взносы возвращены.")


@r.callback_query(F.data.startswith("tn:r:"))
async def ready_cb(c: CallbackQuery):
    key = c.data.split(":", 2)[2]
    m = MATCH.get(key)
    if not m or c.from_user.id not in (m["a"], m["b"]):
        return await c.answer("Это не твой матч", show_alert=True)
    m["ready"].add(c.from_user.id)
    if len(m["ready"]) == 2:
        m["ev"].set()
    await c.answer("Готов!")


def usr(uid, nm):
    return types.SimpleNamespace(id=uid, full_name=nm, username=None)


async def play(gid, a, b, nm):
    from games import GAMES_LIVE, HOOKS, make_game
    for attempt in range(8):
        kind = random.choice(["duel", "rr", "dice"])
        res = await make_game(gid, None, usr(a, nm[a]), kind, b, nm[b], 0, 0)
        if res:
            await asyncio.sleep(20)
            continue
        g = next((x for x in GAMES_LIVE.values() if x.chat == gid and x.a == a and x.b == b and x.state == "wait"), None)
        if not g:
            continue
        fut = asyncio.get_running_loop().create_future()
        HOOKS[g.id] = lambda w, f=fut: f.done() or f.set_result(w)
        try:
            w = await asyncio.wait_for(fut, 3 * 3600)
        except asyncio.TimeoutError:
            w = None
        if w in (a, b):
            return w
    return random.choice([a, b])


async def match(gid, a, b, rnd, nm):
    key = f"{gid}_{a}_{b}"
    m = MATCH[key] = {"a": a, "b": b, "ready": set(), "ev": asyncio.Event()}
    text = (f"⚔️ <b>Раунд {rnd}</b>: {mention(a, nm[a])} против {mention(b, nm[b])}\n"
            f"Оба нажмите «Я здесь» в течение {READY_WAIT // 60} минут, потом начнётся игра.")
    with suppress(Exception):
        await bot.send_message(gid, text, reply_markup=kb([Btn(text="✅ Я здесь", callback_data=f"tn:r:{key}")]))
    with suppress(asyncio.TimeoutError):
        await asyncio.wait_for(m["ev"].wait(), READY_WAIT)
    MATCH.pop(key, None)
    rd = m["ready"]
    if len(rd) == 2:
        w = await play(gid, a, b, nm)
    elif rd:
        w = next(iter(rd))
        with suppress(Exception):
            await bot.send_message(gid, f"🏳 {mention(w, nm[w])} проходит дальше: соперник не явился.")
    else:
        w = random.choice([a, b])
        with suppress(Exception):
            await bot.send_message(gid, f"🎲 Оба не явились — по жребию проходит {mention(w, nm[w])}.")
    return w, (b if w == a else a)


async def payout(gid, st, first, second):
    B = len(st["players"]) * FEE
    players = st["players"]
    extras_lost = sum(p["e"] for u, p in players.items() if int(u) != first)
    mine = players[str(first)]["e"]
    prize1 = round(B * 0.9) + extras_lost + mine + round(mine * RISK)
    prize2 = B - round(B * 0.9)
    async with store.tx(("u", first), ("u", second)) as t:
        t.w(("u", first))["coins"] += prize1
        t.w(("u", second))["coins"] += prize2
    return prize1, prize2


async def run(gid, st):
    nm = {int(u): p["n"] for u, p in st["players"].items()}
    alive = list(nm)
    random.shuffle(alive)
    rnd, second = 1, None
    st["state"] = "run"
    save()
    with suppress(Exception):
        await bot.send_message(gid, f"🏁 <b>Турнир начался!</b> Участников: {len(alive)}. "
                                    "Играем на выбывание, следите за сообщениями.", reply_to_message_id=st["msg"])
    while len(alive) > 1:
        nxt = []
        if len(alive) % 2:
            bye = alive.pop()
            nxt.append(bye)
            with suppress(Exception):
                await bot.send_message(gid, f"🎟 {mention(bye, nm[bye])} в раунде {rnd} проходит без игры.")
        pairs = [(alive[i], alive[i + 1]) for i in range(0, len(alive), 2)]
        res = await asyncio.gather(*[match(gid, a, b, rnd, nm) for a, b in pairs])
        nxt += [w for w, _ in res]
        if len(pairs) == 1 and len(nxt) == 1:
            second = res[0][1]
        alive, rnd = nxt, rnd + 1
    first = alive[0]
    p1, p2 = await payout(gid, st, first, second)
    evt("tourney_end", first=first, second=second, p1=p1, p2=p2, players=len(nm))
    await finish_reg(gid, st, f"🏆 <b>ТУРНИР ЗАВЕРШЁН</b>\n{DIV}\n🥇 {mention(first, nm[first])} — <b>{fmt(p1)} 💰</b>\n"
                              f"🥈 {mention(second, nm[second])} — <b>{fmt(p2)} 💰</b>")


async def loop():
    load()
    for gid, st in list(TS.items()):
        if st["state"] == "run":
            await cancel(gid, st, "бот был перезапущен во время турнира")
    while True:
        try:
            now = datetime.now(MSK)
            wk = now.strftime("%G-W%V")
            if now.weekday() == 5 and 12 <= now.hour:
                for gid, pin in await events.chats():
                    if TS.get(gid, {}).get("week") != wk:
                        await open_reg(gid, pin, wk)
            for gid, st in list(TS.items()):
                if st["state"] != "reg":
                    continue
                if st["week"] != wk:
                    await cancel(gid, st, "срок регистрации истёк")
                elif now.weekday() == 6 and now.hour >= 19:
                    if now.hour >= 22:
                        await cancel(gid, st, "старт не состоялся вовремя")
                    elif len(st["players"]) < MIN_P:
                        await cancel(gid, st, f"записалось меньше {MIN_P} игроков")
                    elif gid not in RUN:
                        RUN[gid] = asyncio.create_task(run(gid, st))
                        RUN[gid].add_done_callback(lambda t, g=gid: RUN.pop(g, None))
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("tourney")
        await asyncio.sleep(30)
