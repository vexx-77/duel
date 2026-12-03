import asyncio
import json
import logging
import os
import random
import secrets
import time
import types
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn
from contextlib import suppress
from datetime import datetime
import events
from config import DIV, GAMES, GLOBAL_DIR, MSK
from util import fmt
from storage import store
from core import kb, mention
from evlog import evt
from ctx import bot, r

FILE = os.path.join(GLOBAL_DIR, "duelday.json")
BONUS = 150
LIFE = 300
FROM_H, TO_H = 8, 21
KINDS = ["duel", "rr", "dice"]
VOTES = {}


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


def nm(uid):
    return (store.gidx.get(uid) or {}).get("name") or str(uid)


def text(v):
    a, b = v["a"], v["b"]
    return (f"⚔️ <b>ДУЭЛЬ ДНЯ</b>\n{DIV}\n{mention(a, nm(a))} 🔴 против {mention(b, nm(b))} 🔵\n"
            f"Выберите игру — голосуют только вы двое. Совпали голоса — играете в неё, нет — решит жребий. "
            f"Победитель получает <b>+{BONUS} 💰</b>.\nЕсли не ответите за {LIFE // 60} минут, сообщение исчезнет.")


def markup(tok, v):
    row = []
    for k in KINDS:
        mark = "".join(c for u, c in ((v["a"], "🔴"), (v["b"], "🔵")) if v["votes"].get(str(u)) == k)
        row.append(Btn(text=f"{GAMES[k][0]} {GAMES[k][2]} {mark}".strip(), callback_data=f"dd:{tok}:{k}"))
    return kb(row)


async def pick(gid):
    now = time.time()
    pool = [u for u, ts in events.RECENT.get(gid, {}).items() if now - ts < 86400 and u in store.gidx]
    if len(pool) < 2:
        gr = await store.group_ratings(gid)
        pool = [u for u, v in gr.items() if v[1] and u in store.gidx]
    if len(pool) < 2:
        return None
    return random.sample(pool, 2)


async def announce(gid):
    ab = await pick(gid)
    if not ab:
        return False
    v = {"gid": gid, "a": ab[0], "b": ab[1], "votes": {}, "mid": 0, "done": False}
    tok = secrets.token_urlsafe(5)
    try:
        s = await bot.send_message(gid, text(v), reply_markup=markup(tok, v))
    except Exception:
        return True
    v["mid"] = s.message_id
    VOTES[tok] = v
    asyncio.get_running_loop().create_task(expire(tok))
    evt("duelday", chat={"id": gid, "title": "", "type": "group"}, a=ab[0], b=ab[1])
    return True


async def expire(tok):
    await asyncio.sleep(LIFE)
    v = VOTES.pop(tok, None)
    if v and not v["done"]:
        with suppress(Exception):
            await bot.delete_message(v["gid"], v["mid"])


async def start_game(v, kind):
    from games import GAMES_LIVE, HOOKS, make_game
    a, b = v["a"], v["b"]
    res = await make_game(v["gid"], None, types.SimpleNamespace(id=a, full_name=nm(a), username=None), kind, b, nm(b), 0, 0)
    if res:
        with suppress(Exception):
            await bot.send_message(v["gid"], "⚠️ Дуэль дня не началась: игрок сейчас занят.")
        return
    g = next((x for x in GAMES_LIVE.values() if x.chat == v["gid"] and x.a == a and x.b == b and x.state == "wait"), None)
    if g:
        def done(w, gid=v["gid"]):
            if w:
                asyncio.get_running_loop().create_task(award(gid, w))
        HOOKS[g.id] = done


async def award(gid, w):
    async with store.tx(("u", w)) as t:
        t.w(("u", w))["coins"] += BONUS
    evt("duelday_win", w=w, amt=BONUS)
    with suppress(Exception):
        await bot.send_message(gid, f"🏅 {mention(w, nm(w))} побеждает в дуэли дня: <b>+{BONUS} 💰</b>")


@r.callback_query(F.data.startswith("dd:"))
async def vote_cb(c: CallbackQuery):
    _, tok, kind = c.data.split(":")
    v = VOTES.get(tok)
    if not v or v["done"]:
        return await c.answer("Дуэль дня уже закончилась", show_alert=True)
    uid = c.from_user.id
    if uid not in (v["a"], v["b"]):
        return await c.answer("Голосуют только участники дуэли дня", show_alert=True)
    v["votes"][str(uid)] = kind
    if len(v["votes"]) == 2:
        v["done"] = True
        votes = list(v["votes"].values())
        pickd = votes[0] if votes[0] == votes[1] else random.choice(votes)
        with suppress(Exception):
            await c.message.edit_text(f"⚔️ <b>ДУЭЛЬ ДНЯ</b>\n{DIV}\nИграем: <b>{GAMES[pickd][2]}</b>. "
                                      f"{mention(v['b'], nm(v['b']))}, прими вызов ниже 👇")
        await c.answer("Оба проголосовали")
        await start_game(v, pickd)
        await asyncio.sleep(20)
        with suppress(Exception):
            await bot.delete_message(v["gid"], v["mid"])
        VOTES.pop(tok, None)
        return
    with suppress(Exception):
        await c.message.edit_reply_markup(reply_markup=markup(tok, v))
    await c.answer("Голос принят")


async def loop():
    while True:
        try:
            now = datetime.now(MSK)
            today = now.strftime("%Y%m%d")
            st = load()
            if st.get("day") != today:
                d0 = now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
                st = {"day": today, "chats": {}}
                for gid, _ in await events.chats():
                    at = d0 + random.uniform(FROM_H, TO_H - 0.5) * 3600
                    st["chats"][str(gid)] = {"at": max(at, time.time() + 60) if now.hour < TO_H - 1 else 0,
                                             "done": now.hour >= TO_H - 1}
                save(st)
            ts, ch = time.time(), False
            for gid, e in st["chats"].items():
                if e["done"] or ts < e["at"]:
                    continue
                if now.hour >= TO_H or await announce(int(gid)):
                    e["done"] = True
                    ch = True
            if ch:
                save(st)
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("dday")
        await asyncio.sleep(30)
