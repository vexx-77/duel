# -*- coding: utf-8 -*-
"""
🤠 Дикий Запад — игровой бот для ОДНОЙ группы Telegram.
Дуэли (как в Iris), рейтинг ELO, честная экономика без доната и магазинов.
"""
import asyncio
import html
import itertools
import logging
import os
import random
import time
from contextlib import suppress
from dataclasses import dataclass, field

import aiosqlite
from dotenv import load_dotenv
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Filter
from aiogram.types import (BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeChat, CallbackQuery,
                           ChatAdministratorRights,
                           ChatMemberUpdated, InlineKeyboardButton as Btn,
                           InlineKeyboardMarkup, Message)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))       # /app
DATA_DIR = os.path.join(BASE_DIR, "data")                  # /app/data
os.makedirs(DATA_DIR, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _int(v):
    try:
        return int(str(v).replace(" ", "").strip())
    except (TypeError, ValueError):
        return 0


TOKEN = (os.getenv("token") or "").strip()
ALLOWED_GROUP = _int(os.getenv("allowed_group"))
ADMINS = {_int(x) for x in (os.getenv("bot_admin") or "").split(",") if _int(x)}

# ───────── настройки ─────────
DB_PATH = os.path.join(DATA_DIR, "game.db")
START_COINS = 500
START_RATING = 1000
DELETE_COMMANDS = True      # удалять сообщения-команды игроков (нужно право удаления)
INFO_TTL = 60               # через сколько сек удалять профиль/топ/магазин и т.п.
ERR_TTL = 8                 # ошибки
RESULT_TTL = 180            # итог дуэли
CHALLENGE_TIMEOUT = 90      # сколько ждать принятия вызова
TURN_TIMEOUT = 45           # сколько на ход
DAILY_CD = 24 * 3600
WORK_CD = 3600
ELO_K = 32
FLOOD_DELAY = 1.0
PAIR_LIMIT = 3              # сколько дуэлей одной пары за сутки идут в рейтинг (анти-фарм)
STREAK_BONUS_CAP = 300      # потолок бонуса за серию
# баланс выстрела, всё в процентах (посчитано: при оптимальной игре ~50/50 независимо от очерёдности)
# шансы по ходам: 15 → 35 → 45 → 55 → 65 → 75 → 85 → 90
FIRST_SHOT = 15             # самый первый выстрел дуэли — навскидку
BASE_CHANCE = 25            # база со второго хода
STEP_CHANCE = 10            # +% за каждый ход (стрелки сближаются)
AIM_BONUS = 10              # +% за «целиться» (макс 2 раза подряд)
MAX_CHANCE = 90

RANKS = [(1500, "💀 Легенда Дикого Запада"), (1300, "🎯 Снайпер"),
         (1150, "🤠 Ковбой"), (1000, "🔫 Стрелок"), (0, "🐣 Салага")]

JOBS = [
    ("пас коров на ранчо", 60, 120), ("подковал лошадей шерифу", 70, 130),
    ("играл на банджо в салуне", 50, 140), ("поймал бандита за награду", 100, 180),
    ("мыл золото в ручье", 30, 200), ("охранял дилижанс", 80, 150),
    ("чистил плевательницы в салуне", 40, 90), ("продал лопату золотоискателю", 60, 160),
]

MISS = [
    "💨 {} промахнулся — пуля ушла в небо.",
    "🌵 {} попал… в кактус.",
    "🐦 {} спугнул ворону, но не соперника.",
    "🔩 Осечка у {}!",
    "😵 {} ослеплён солнцем и мажет.",
    "🪣 {} прострелил ведро. Ведро не выжило.",
]

NOT_YOURS = "🚫 Это не твоя кнопка!"

bot: Bot = None  # type: ignore
r = Router()


# ───────── база ─────────
class DB:
    c: aiosqlite.Connection

    async def open(self):
        self.c = await aiosqlite.connect(DB_PATH)
        self.c.row_factory = aiosqlite.Row
        await self.c.executescript(f"""
        CREATE TABLE IF NOT EXISTS users(
            id INTEGER PRIMARY KEY, name TEXT, username TEXT,
            coins INTEGER DEFAULT {START_COINS}, rating INTEGER DEFAULT {START_RATING},
            wins INTEGER DEFAULT 0, losses INTEGER DEFAULT 0,
            streak INTEGER DEFAULT 0, best_streak INTEGER DEFAULT 0,
            won INTEGER DEFAULT 0, lost INTEGER DEFAULT 0,
            last_daily REAL DEFAULT 0, last_work REAL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS pairs(a INTEGER, b INTEGER, ts REAL);
        CREATE TABLE IF NOT EXISTS escrow(duel INTEGER PRIMARY KEY, a INTEGER, b INTEGER, stake INTEGER);
        """)
        await self.c.commit()

    async def touch(self, u):
        await self.c.execute(
            "INSERT INTO users(id,name,username) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE "
            "SET name=excluded.name, username=excluded.username",
            (u.id, u.full_name[:64], (u.username or "").lower()))
        await self.c.commit()

    async def get(self, uid):
        async with self.c.execute("SELECT * FROM users WHERE id=?", (uid,)) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def by_username(self, un):
        async with self.c.execute("SELECT * FROM users WHERE username=?", (un.lower(),)) as cur:
            row = await cur.fetchone()
        return dict(row) if row else None

    async def add(self, uid, n):
        await self.c.execute("UPDATE users SET coins=coins+? WHERE id=?", (n, uid))
        await self.c.commit()

    async def spend(self, uid, n) -> bool:
        cur = await self.c.execute(
            "UPDATE users SET coins=coins-? WHERE id=? AND coins>=?", (n, uid, n))
        await self.c.commit()
        return cur.rowcount > 0

    async def set(self, uid, **kw):
        cols = ",".join(f"{k}=?" for k in kw)
        await self.c.execute(f"UPDATE users SET {cols} WHERE id=?", (*kw.values(), uid))
        await self.c.commit()

    async def top(self, col, n=10):
        async with self.c.execute(
                f"SELECT id,name,{col} AS v,wins,losses FROM users ORDER BY {col} DESC LIMIT ?", (n,)) as cur:
            return [dict(x) for x in await cur.fetchall()]

    async def pair_count(self, a, b):
        a, b = sorted((a, b))
        await self.c.execute("DELETE FROM pairs WHERE ts<?", (time.time() - 86400,))
        async with self.c.execute("SELECT COUNT(*) FROM pairs WHERE a=? AND b=?", (a, b)) as cur:
            return (await cur.fetchone())[0]

    async def pair_add(self, a, b):
        a, b = sorted((a, b))
        await self.c.execute("INSERT INTO pairs VALUES(?,?,?)", (a, b, time.time()))
        await self.c.commit()

    async def escrow_add(self, did, a, b, stake):
        await self.c.execute("INSERT OR REPLACE INTO escrow VALUES(?,?,?,?)", (did, a, b, stake))
        await self.c.commit()

    async def escrow_del(self, did):
        await self.c.execute("DELETE FROM escrow WHERE duel=?", (did,))
        await self.c.commit()

    async def escrow_refund_all(self):
        async with self.c.execute("SELECT * FROM escrow") as cur:
            rows = await cur.fetchall()
        for row in rows:
            await self.c.execute("UPDATE users SET coins=coins+? WHERE id IN (?,?)",
                                 (row["stake"], row["a"], row["b"]))
        await self.c.execute("DELETE FROM escrow")
        await self.c.commit()
        return len(rows)


db = DB()


# ───────── утилиты ─────────
_tasks = set()


def bg(coro):
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return t


async def _del(chat, mid, delay):
    if delay:
        await asyncio.sleep(delay)
    with suppress(Exception):
        await bot.delete_message(chat, mid)


def autodel(msg, delay):
    if msg and delay:
        bg(_del(msg.chat.id, msg.message_id, delay))


def mention(uid, name):
    return f'<a href="tg://user?id={uid}">{html.escape(name or "?")}</a>'


def me(u):
    return mention(u.id, u.full_name)


def fmt(n):
    return f"{n:,}".replace(",", " ")


def rank(rating):
    return next(t for lim, t in RANKS if rating >= lim)


def left(s):
    s = int(s)
    h, m = s // 3600, (s % 3600) // 60
    return f"{h} ч {m} мин" if h else f"{max(1, m)} мин"


def th(m: Message):
    return m.message_thread_id if m.is_topic_message else None


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(x) for x in rows])


def parse_amount(tok, balance):
    t = tok.lower()
    if t in ("все", "всё", "all", "вабанк", "ва-банк"):
        return balance
    t = t.replace("кк", "000000").replace("к", "000").replace("k", "000")
    return int(t) if t.isdigit() else None


async def say(m: Message, text, ttl=INFO_TTL, markup=None):
    if DELETE_COMMANDS:
        bg(_del(m.chat.id, m.message_id, 0))
    s = await bot.send_message(m.chat.id, text, reply_markup=markup, message_thread_id=th(m))
    autodel(s, ttl)
    return s


async def err(m, text):
    return await say(m, f"{me(m.from_user)}, {text}", ttl=ERR_TTL)


_last_cmd = {}
ALL_CMDS = set()


class Cmd(Filter):
    """Команды и со слэшем, и без: «дуэль 100», «/duel 100», «!дуэль»."""

    def __init__(self, *names):
        self.names = set(names)
        ALL_CMDS.update(names)

    async def __call__(self, m: Message):
        if not m.text or not m.from_user:
            return False
        parts = m.text.split()
        w = parts[0].lower()
        if w[0] in "/!.":
            w = w[1:]
        w = w.split("@")[0]
        if w not in self.names:
            return False
        now = time.monotonic()
        if now - _last_cmd.get(m.from_user.id, 0) < FLOOD_DELAY:
            return False
        _last_cmd[m.from_user.id] = now
        return {"args": parts[1:]}


# ───────── доступ только из одной группы ─────────
_seen = {}
LOCKED = True               # пока у бота нет права удалять сообщения — игра заблокирована
_lock_warned = 0.0
LOCK_TEXT = ("🔒 <b>Бот заблокирован</b>\n"
             "Сделай меня админом с правом <b>удалять сообщения</b> — без него я не смогу держать чат чистым.")


def has_delete_right(member) -> bool:
    return member.status == "administrator" and bool(getattr(member, "can_delete_messages", False))


async def refresh_lock():
    global LOCKED
    try:
        LOCKED = not has_delete_right(await bot.get_chat_member(ALLOWED_GROUP, bot.id))
    except Exception as e:
        logging.error("Не смог проверить права в группе: %s", e)
        LOCKED = True
    return LOCKED


async def nope(chat_id, title=None):
    logging.warning("Чужой чат %s (%s) — Nope и выхожу", chat_id, title)
    with suppress(Exception):
        await bot.send_message(chat_id, "Nope")
    with suppress(Exception):
        await bot.leave_chat(chat_id)


def is_cmd(text):
    if not text:
        return False
    w = text.split()[0].lower()
    if w[0] in "/!.":
        w = w[1:]
    return w.split("@")[0] in ALL_CMDS


class Gate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        global _lock_warned
        chat = event.message.chat if isinstance(event, CallbackQuery) and event.message else getattr(event, "chat", None)
        if not chat or chat.id != ALLOWED_GROUP:
            if isinstance(event, CallbackQuery):
                with suppress(Exception):
                    await event.answer()
            elif chat and chat.type in ("group", "supergroup"):
                await nope(chat.id, chat.title)
            return
        u = event.from_user
        if not u or u.is_bot:
            return
        if LOCKED:
            if isinstance(event, CallbackQuery):
                with suppress(Exception):
                    await event.answer("🔒 Бот заблокирован: нет права удалять сообщения", show_alert=True)
            elif is_cmd(event.text) and time.time() - _lock_warned > 60:
                _lock_warned = time.time()
                with suppress(Exception):
                    await bot.send_message(chat.id, LOCK_TEXT, message_thread_id=th(event))
            return
        key = (u.full_name, u.username)
        if _seen.get(u.id, (None, 0))[0] != key or time.time() - _seen[u.id][1] > 600:
            await db.touch(u)
            _seen[u.id] = (key, time.time())
        return await handler(event, data)


@r.my_chat_member()
async def on_my_member(e: ChatMemberUpdated):
    global LOCKED
    if e.chat.type not in ("group", "supergroup"):
        return
    st = e.new_chat_member.status
    if st not in ("member", "administrator", "restricted"):
        return
    if e.chat.id != ALLOWED_GROUP:
        return await nope(e.chat.id, e.chat.title)
    was = LOCKED
    LOCKED = not has_delete_right(e.new_chat_member)
    if LOCKED and (not was or e.old_chat_member.status in ("left", "kicked")):
        with suppress(Exception):
            await bot.send_message(e.chat.id, LOCK_TEXT)
    elif was and not LOCKED:
        with suppress(Exception):
            await bot.send_message(e.chat.id, "🔓 <b>Права получены, бот работает!</b>\nНапиши /help")


# ───────── ДУЭЛИ ─────────
@dataclass
class Duel:
    id: int
    chat: int
    a: int
    an: str
    b: int | None
    bn: str | None
    stake: int
    msg: int = 0
    state: str = "wait"     # wait / fight / done
    turn: int = 0
    rnd: int = 0
    ra: int = 0
    rb: int = 0
    ver: int = 0
    aim: dict = field(default_factory=dict)
    shots: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def other(self, u):
        return self.b if u == self.a else self.a

    def name(self, u):
        return self.an if u == self.a else self.bn

    def m(self, u):
        return mention(u, self.name(u))


DUELS: dict[int, Duel] = {}
BUSY: dict[int, int] = {}
SEQ = itertools.count(1)


def chance(d: Duel, u):
    base = FIRST_SHOT if d.rnd == 0 else BASE_CHANCE + STEP_CHANCE * d.rnd
    return min(MAX_CHANCE, base + AIM_BONUS * d.aim.get(u, 0))


def duel_text(d: Duel):
    head = f"⚔️ <b>ДУЭЛЬ #{d.id}</b>\n"
    if d.state == "wait":
        tgt = d.m(d.b) if d.b else "<i>любой смельчак</i>"
        st = f"💰 Ставка: <b>{fmt(d.stake)}</b>" if d.stake else "🎖 Без ставки — только на рейтинг"
        return (f"{head}{d.m(d.a)} бросает перчатку → {tgt}\n{st}\n\n"
                f"⏳ {CHALLENGE_TIMEOUT} сек, чтобы принять вызов")
    lines = [head + f"🤠 {d.m(d.a)} <i>({d.ra})</i>\n        🆚\n🤠 {d.m(d.b)} <i>({d.rb})</i>"]
    if d.stake:
        lines.append(f"💰 Банк: <b>{fmt(d.stake * 2)}</b>")
    if d.log:
        lines.append("\n" + "\n".join(d.log[-(12 if d.state == "done" else 6):]))
    if d.state == "fight":
        lines.append(f"\n👉 Ходит {d.m(d.turn)} · шанс попадания {chance(d, d.turn)}%\n"
                     f"⏳ {TURN_TIMEOUT} сек на ход")
    return "\n".join(lines)


def duel_kb(d: Duel):
    if d.state == "wait":
        return kb([Btn(text="✅ Принять", callback_data=f"d:acc:{d.id}"),
                   Btn(text="❌ Отказ" if d.b else "❌ Отменить", callback_data=f"d:no:{d.id}")])
    if d.state == "fight":
        p = chance(d, d.turn)
        return kb([Btn(text=f"🔫 Выстрел ({p}%)", callback_data=f"d:shot:{d.id}"),
                   Btn(text="🎯 Целиться", callback_data=f"d:aim:{d.id}")],
                  [Btn(text="🏳 Сдаться", callback_data=f"d:flee:{d.id}")])
    return None


async def redraw(d: Duel):
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(duel_text(d), chat_id=d.chat, message_id=d.msg,
                                    reply_markup=duel_kb(d))


def release(d: Duel):
    DUELS.pop(d.id, None)
    for u in (d.a, d.b):
        if u and BUSY.get(u) == d.id:
            BUSY.pop(u, None)


async def close_simple(d: Duel, text, ttl=15):
    d.state = "done"
    d.ver += 1
    release(d)
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(f"⚔️ <b>ДУЭЛЬ #{d.id}</b>\n{text}", chat_id=d.chat, message_id=d.msg)
    bg(_del(d.chat, d.msg, ttl))


def arm(d: Duel):
    d.ver += 1
    bg(_timeout(d, d.ver, CHALLENGE_TIMEOUT if d.state == "wait" else TURN_TIMEOUT))


async def _timeout(d: Duel, ver, sec):
    await asyncio.sleep(sec)
    async with d.lock:
        if d.ver != ver or d.id not in DUELS:
            return
        if d.state == "wait":
            await close_simple(d, "⌛ Вызов так никто и не принял.")
        elif d.state == "fight":
            u = d.turn
            await finish(d, d.other(u), u, f"⌛ {d.m(u)} так и не выстрелил — техническое поражение.")


async def finish(d: Duel, w, l, why):
    d.state = "done"
    d.ver += 1
    d.log.append(why)
    W, L = await db.get(w), await db.get(l)
    ranked = await db.pair_count(w, l) < PAIR_LIMIT
    await db.pair_add(w, l)
    ea = 1 / (1 + 10 ** ((L["rating"] - W["rating"]) / 400))
    delta = max(1, round(ELO_K * (1 - ea))) if ranked else 0
    st = W["streak"] + 1 if ranked else W["streak"]
    pot = d.stake * 2
    await db.add(w, pot)
    await db.set(w, rating=W["rating"] + delta, wins=W["wins"] + 1, streak=st,
                 best_streak=max(st, W["best_streak"]), won=W["won"] + d.stake)
    await db.set(l, rating=max(0, L["rating"] - delta), losses=L["losses"] + 1,
                 streak=0 if ranked else L["streak"], lost=L["lost"] + d.stake)
    money = f"+{fmt(pot)} 💰, " if pot else ""
    d.log += ["", f"🏆 Победа: {d.m(w)} — {money}+{delta} ⭐", f"💀 {d.m(l)} — −{delta} ⭐"]
    if not ranked:
        d.log.append(f"ℹ️ Эта пара уже сыграла {PAIR_LIMIT} дуэли за сутки — рейтинг и серия не меняются")
    elif st % 3 == 0:
        bonus = min(STREAK_BONUS_CAP, 50 * st)
        await db.add(w, bonus)
        d.log.append(f"🔥 {st} побед подряд! Бонус +{fmt(bonus)} 💰")
    await db.escrow_del(d.id)
    release(d)
    await redraw(d)
    bg(_del(d.chat, d.msg, RESULT_TTL))


@r.message(Cmd("дуэль", "duel", "вызов", "дуель"))
async def duel_cmd(m: Message, args: list):
    u = m.from_user
    if u.id in BUSY:
        return await err(m, "ты уже участвуешь в дуэли ⏳")
    p = await db.get(u.id)
    tid = tname = None
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created:
        tid, tname = rep.from_user.id, rep.from_user.full_name
        await db.touch(rep.from_user)
    stake = 0
    for a in args:
        if a.startswith("@"):
            row = await db.by_username(a[1:])
            if not row:
                return await err(m, "не знаю такого игрока. Пусть сначала напишет что-нибудь в чат.")
            tid, tname = row["id"], row["name"]
        else:
            v = parse_amount(a, p["coins"])
            if v is None:
                return await err(m, "формат: <code>дуэль [ставка]</code> ответом на сообщение "
                                    "или <code>дуэль @ник [ставка]</code>")
            stake = v
    if tid == u.id:
        return await err(m, "стреляться с самим собой — плохая идея 🙃")
    if tid and tid in BUSY:
        return await err(m, "этот игрок сейчас занят другой дуэлью.")
    if stake > p["coins"]:
        return await err(m, f"не хватает золота, у тебя {fmt(p['coins'])} 💰")
    if tid:
        t = await db.get(tid)
        if t and t["coins"] < stake:
            return await err(m, f"у {mention(tid, tname)} нет столько золота ({fmt(t['coins'])} 💰).")
    d = Duel(id=next(SEQ), chat=m.chat.id, a=u.id, an=u.full_name, b=tid, bn=tname, stake=stake)
    DUELS[d.id] = d
    BUSY[u.id] = d.id
    s = await say(m, duel_text(d), ttl=0, markup=duel_kb(d))
    d.msg = s.message_id
    arm(d)


@r.callback_query(F.data.startswith("d:"))
async def duel_cb(c: CallbackQuery):
    _, act, did = c.data.split(":")
    d = DUELS.get(int(did))
    if not d:
        return await c.answer("Эта дуэль уже закончилась.")
    async with d.lock:
        if d.state == "wait":
            return await on_wait(c, d, act, c.from_user)
        if d.state == "fight":
            return await on_fight(c, d, act, c.from_user.id)
    await c.answer()


async def on_wait(c: CallbackQuery, d: Duel, act, user):
    u = user.id
    if act == "no":
        if u == d.a:
            await c.answer("Вызов отменён")
            return await close_simple(d, f"🚫 {d.m(d.a)} передумал и отменил вызов.")
        if u == d.b:
            await c.answer()
            return await close_simple(d, f"🐔 {d.m(d.b)} струсил и отказался от дуэли.")
        return await c.answer(NOT_YOURS, show_alert=True)
    if act != "acc":
        return await c.answer()
    if u == d.a:
        return await c.answer("Нельзя принять свой же вызов 🙃", show_alert=True)
    if d.b and u != d.b:
        return await c.answer("🚫 Этот вызов не тебе!", show_alert=True)
    if u in BUSY:
        return await c.answer("⏳ Ты уже в другой дуэли!", show_alert=True)
    await db.touch(user)
    if not await db.spend(d.a, d.stake):
        await c.answer()
        return await close_simple(d, f"💸 У {d.m(d.a)} больше нет золота на ставку. Дуэль отменена.")
    if not await db.spend(u, d.stake):
        await db.add(d.a, d.stake)
        return await c.answer(f"💸 Для дуэли нужно {fmt(d.stake)} 💰", show_alert=True)
    d.b, d.bn = u, user.full_name
    BUSY[u] = d.id
    await db.escrow_add(d.id, d.a, d.b, d.stake)
    d.ra, d.rb = (await db.get(d.a))["rating"], (await db.get(d.b))["rating"]
    d.turn = random.choice([d.a, d.b])
    d.state = "fight"
    d.log.append(f"🪙 Монетка решила: первым стреляет {d.m(d.turn)}")
    arm(d)
    await redraw(d)
    await c.answer("Дуэль началась! 🔫")


async def on_fight(c: CallbackQuery, d: Duel, act, u):
    if u not in (d.a, d.b):
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "flee":
        await c.answer("Ты сдался 🏳")
        return await finish(d, d.other(u), u, f"🏳 {d.m(u)} бросает револьвер и сдаётся.")
    if u != d.turn:
        return await c.answer("⏳ Сейчас не твой ход!", show_alert=True)
    en = d.other(u)
    if act == "aim":
        if d.aim.get(u, 0) >= 2:
            return await c.answer("🎯 Ты уже прицелился по максимуму — стреляй!", show_alert=True)
        d.aim[u] = d.aim.get(u, 0) + 1
        d.log.append(f"🎯 {d.m(u)} тщательно целится… (+{AIM_BONUS}%)")
    elif act == "shot":
        p = chance(d, u)
        d.shots[u] = d.shots.get(u, 0) + 1
        d.aim[u] = 0
        if random.randint(1, 100) <= p:
            await c.answer("💥 В яблочко!")
            return await finish(d, u, en, f"💥 {d.m(u)} попадает точно в цель! ({p}%)")
        else:
            d.log.append(random.choice(MISS).format(d.m(u)))
    else:
        return await c.answer()
    d.rnd += 1
    d.turn = en
    arm(d)
    await redraw(d)
    await c.answer()


# ───────── ЭКОНОМИКА ─────────
@r.message(Cmd("профиль", "проф", "стата", "profile", "me"))
async def profile(m: Message, args: list):
    rep = m.reply_to_message
    u = rep.from_user if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created else m.from_user
    await db.touch(u)
    p = await db.get(u.id)
    games = p["wins"] + p["losses"]
    wr = round(p["wins"] / games * 100) if games else 0
    busy = "\n⚔️ <i>Сейчас в дуэли</i>" if u.id in BUSY else ""
    await say(m,
              f"👤 <b>{me(u)}</b>\n{rank(p['rating'])}\n\n"
              f"⭐ Рейтинг: <b>{p['rating']}</b>\n"
              f"💰 Золото: <b>{fmt(p['coins'])}</b>\n"
              f"⚔️ Дуэли: {p['wins']} 🏆 / {p['losses']} 💀 ({wr}%)\n"
              f"🔥 Серия: {p['streak']} (рекорд {p['best_streak']})\n"
              f"📈 Выиграно: {fmt(p['won'])} · 📉 Проиграно: {fmt(p['lost'])}{busy}")


async def top_text(col):
    rows = await db.top(col)
    title = "⭐ <b>Лучшие стрелки</b>" if col == "rating" else "💰 <b>Богачи Дикого Запада</b>"
    med = ["🥇", "🥈", "🥉"]
    lines = [title, ""]
    for i, x in enumerate(rows):
        pos = med[i] if i < 3 else f"{i + 1}."
        extra = f" · {x['wins']}/{x['losses']}" if col == "rating" else ""
        lines.append(f"{pos} {html.escape(x['name'] or '?')} — <b>{fmt(x['v'])}</b>{extra}")
    return "\n".join(lines if rows else [title, "", "Пока пусто"])


def top_kb(col, owner):
    return kb([Btn(text=("• " if col == "rating" else "") + "⭐ Рейтинг", callback_data=f"top:rating:{owner}"),
               Btn(text=("• " if col == "coins" else "") + "💰 Золото", callback_data=f"top:coins:{owner}")],
              [Btn(text="✖ Закрыть", callback_data=f"x:{owner}")])


@r.message(Cmd("топ", "top", "рейтинг"))
async def top(m: Message, args: list):
    col = "coins" if args and args[0].lower() in ("богачей", "денег", "золота", "деньги", "coins") else "rating"
    await say(m, await top_text(col), markup=top_kb(col, m.from_user.id))


@r.callback_query(F.data.startswith("top:"))
async def top_cb(c: CallbackQuery):
    _, col, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(await top_text(col), reply_markup=top_kb(col, owner))
    await c.answer()


@r.callback_query(F.data.startswith("x:"))
async def close_cb(c: CallbackQuery):
    if c.from_user.id != int(c.data.split(":")[1]):
        return await c.answer(NOT_YOURS, show_alert=True)
    with suppress(TelegramBadRequest):
        await c.message.delete()
    await c.answer()


@r.message(Cmd("бонус", "bonus", "daily", "ежедневка"))
async def daily(m: Message, args: list):
    p = await db.get(m.from_user.id)
    wait = DAILY_CD - (time.time() - p["last_daily"])
    if wait > 0:
        return await err(m, f"бонус уже забран 🎁 Следующий через {left(wait)}.")
    amt = random.randint(250, 500)
    await db.add(p["id"], amt)
    await db.set(p["id"], last_daily=time.time())
    await say(m, f"🎁 {me(m.from_user)} получает ежедневный бонус: <b>+{amt}</b> 💰")


@r.message(Cmd("работа", "работать", "work"))
async def work(m: Message, args: list):
    p = await db.get(m.from_user.id)
    wait = WORK_CD - (time.time() - p["last_work"])
    if wait > 0:
        return await err(m, f"ты вымотался 😮‍💨 Отдохни {left(wait)}.")
    job, lo, hi = random.choice(JOBS)
    amt = random.randint(lo, hi)
    await db.add(p["id"], amt)
    await db.set(p["id"], last_work=time.time())
    await say(m, f"⛏ {me(m.from_user)} {job} и заработал <b>+{amt}</b> 💰")


# ───────── ПОМОЩЬ ─────────
HELP = f"""🤠 <b>Дикий Запад</b>

⚔️ <b>Дуэли</b>
<code>дуэль 100</code> — ответом на сообщение: вызвать игрока
<code>дуэль @ник 100</code> — вызвать по нику
<code>дуэль 100</code> без ответа — открытый вызов для всех
<code>дуэль</code> без суммы — бой только на рейтинг

Ходы по очереди: 🔫 <b>Выстрел</b> или 🎯 <b>Целиться</b> (+{AIM_BONUS}% к следующему выстрелу, до 2 раз). Первый выстрел — навскидку ({FIRST_SHOT}%), потом стрелки сближаются: {BASE_CHANCE + STEP_CHANCE}% → {BASE_CHANCE + 2 * STEP_CHANCE}% → {BASE_CHANCE + 3 * STEP_CHANCE}%… (макс {MAX_CHANCE}%). Кто стреляет первым — не важно, шансы равны. Победитель забирает банк и ⭐ рейтинг. Не походил за {TURN_TIMEOUT} сек — проиграл.
Одна и та же пара влияет на рейтинг максимум {PAIR_LIMIT} раза в сутки.

💰 <b>Золото</b> — только на ставки, купить ничего нельзя
<code>бонус</code> — раз в сутки
<code>работа</code> — раз в час
<code>профиль</code> — карточка (ответом — чужая)
<code>топ</code> / <code>топ богачей</code>

Суммы: <code>500</code>, <code>2к</code>, <code>всё</code>"""


@r.message(Cmd("помощь", "help", "start", "команды", "игра"))
async def help_cmd(m: Message, args: list):
    await say(m, HELP, ttl=90, markup=kb([Btn(text="✖ Закрыть", callback_data=f"x:{m.from_user.id}")]))


# ───────── АДМИН ─────────
@r.message(Cmd("give", "take", "выдать", "забрать"))
async def admin_money(m: Message, args: list):
    if m.from_user.id not in ADMINS:
        return
    sign = -1 if m.text.split()[0].lower().lstrip("/!.").split("@")[0] in ("take", "забрать") else 1
    rep = m.reply_to_message
    if rep and rep.from_user and args and args[0].isdigit():
        uid, amt = rep.from_user.id, int(args[0])
        await db.touch(rep.from_user)
    elif len(args) >= 2 and args[0].lstrip("-").isdigit() and args[1].isdigit():
        uid, amt = int(args[0]), int(args[1])
    else:
        return await err(m, "формат: <code>/give 100</code> ответом или <code>/give id 100</code>")
    if not await db.get(uid):
        return await err(m, "игрок не найден в базе.")
    await db.add(uid, sign * amt)
    p = await db.get(uid)
    await say(m, f"🛠 {mention(uid, p['name'])}: {'+' if sign > 0 else '−'}{fmt(amt)} 💰 "
                 f"(теперь {fmt(p['coins'])})", ttl=ERR_TTL * 2)


@r.message(Cmd("stopduels", "стопдуэли"))
async def admin_stop(m: Message, args: list):
    if m.from_user.id not in ADMINS:
        return
    n = 0
    for d in list(DUELS.values()):
        async with d.lock:
            if d.state == "fight":
                await db.add(d.a, d.stake)
                await db.add(d.b, d.stake)
                await db.escrow_del(d.id)
            if d.state != "done":
                await close_simple(d, "🛑 Дуэль отменена администратором, ставки возвращены.")
                n += 1
    await say(m, f"🛑 Отменено дуэлей: {n}", ttl=ERR_TTL)


# ───────── запуск ─────────
async def main():
    global bot
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not TOKEN or not ALLOWED_GROUP:
        raise SystemExit("Заполни token и allowed_group в .env")
    await db.open()
    if n := await db.escrow_refund_all():
        logging.info("Вернул ставки из %s незавершённых дуэлей", n)
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    dp = Dispatcher()
    dp.message.outer_middleware(Gate())
    dp.callback_query.outer_middleware(Gate())
    dp.include_router(r)
    cmds = [
        BotCommand(command="duel", description="⚔️ Дуэль (ответом, можно со ставкой)"),
        BotCommand(command="profile", description="👤 Профиль"),
        BotCommand(command="top", description="🏆 Топ"),
        BotCommand(command="bonus", description="🎁 Ежедневный бонус"),
        BotCommand(command="work", description="⛏ Работа"),
        BotCommand(command="help", description="❓ Помощь"),
    ]
    for scope in (BotCommandScopeAllGroupChats(), BotCommandScopeChat(chat_id=ALLOWED_GROUP)):
        try:
            await bot.set_my_commands(cmds, scope=scope)
        except Exception as e:
            logging.error("Не удалось выставить меню команд (%s): %s", scope.type, e)
    with suppress(Exception):   # при добавлении через «Добавить в группу» Telegram сразу предложит эти права
        flags = {k: False for k, f in ChatAdministratorRights.model_fields.items() if f.is_required()}
        flags["can_delete_messages"] = True
        await bot.set_my_default_administrator_rights(ChatAdministratorRights(**flags))
    if await refresh_lock():
        logging.warning("Нет права удалять сообщения в группе — бот заблокирован, пока его не выдадут")
    me_ = await bot.get_me()
    if not me_.can_read_all_group_messages:
        logging.warning("Privacy mode включён: команды без слэша («дуэль», «профиль») бот не увидит, "
                        "пока не сделаешь его админом группы или не выключишь /setprivacy в @BotFather")
    await bot.delete_webhook(drop_pending_updates=True)
    logging.info("Бот запущен для группы %s", ALLOWED_GROUP)
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
