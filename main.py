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
                           ChatAdministratorRights, ChatMemberUpdated, InlineKeyboardButton as Btn,
                           InlineKeyboardMarkup, Message)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))


def _int(v):
    try:
        return int(str(v).replace(" ", "").strip())
    except (TypeError, ValueError):
        return 0


TOKEN = (os.getenv("token") or "").strip()
ALLOWED_GROUP = _int(os.getenv("allowed_group"))


def _del_time():
    v = str(os.getenv("del_time") or "").strip()
    if not v.lstrip("-").isdigit():
        return 60
    return max(0, min(86400, int(v)))


DEL_TIME = _del_time()


def cap(sec):
    return min(sec, DEL_TIME) if DEL_TIME else 0


DB_PATH = os.path.join(DATA_DIR, "game.db")
START_COINS = 500
START_RATING = 1000
DELETE_COMMANDS = True
INFO_TTL = DEL_TIME
ERR_TTL = cap(8)
CANCEL_TTL = cap(15)
RESULT_TTL = DEL_TIME
LOSS_CD = 60
DICE_ANIM = 4
CHALLENGE_TIMEOUT = 90
TURN_TIMEOUT = 30
DAILY_CD = 24 * 3600
WORK_CD = 3600
ELO_K = 32
FLOOD_DELAY = 1.0
PAIR_LIMIT = 3
STREAK_BONUS_CAP = 300

DUEL_FIRST_SHOT = 5
DUEL_CHANCE = 10
DUEL_AIM = 5
DUEL_MAX_AIM = 2

RR_CHAMBERS = 6
RR_SPINS = 1

DIV = "┄┄┄┄┄┄┄┄┄┄┄┄┄┄"

RANKS = [(1500, "👑 Легенда"), (1300, "💎 Мастер"), (1150, "🔥 Ветеран"),
         (1000, "🎯 Стрелок"), (0, "🌱 Новичок")]

JOBS = [
    ("разгрузил фуру с арбузами", 60, 130), ("починил соседу роутер", 50, 120),
    ("отстоял смену за барной стойкой", 70, 140), ("выгулял шесть собак разом", 40, 110),
    ("помог другу с переездом", 60, 150), ("раздал пачку листовок у метро", 30, 90),
    ("собрал шкаф без инструкции", 80, 160), ("продал старый велосипед", 50, 200),
]

DUEL_MISS = [
    "{} стреляет — пуля свистит мимо уха.",
    "{} жмёт на спуск. Мимо.",
    "{} мажет: рука дрогнула.",
    "У {} осечка.",
    "{} попадает в стену за спиной соперника.",
    "{} стреляет и сбивает чью-то шляпу. Не ту.",
]

GAMES = {
    "duel": ("🎯", "ДУЭЛЬ"),
    "rr": ("🔫", "РУССКАЯ РУЛЕТКА"),
    "dice": ("🎲", "КУБИК"),
}
STAT_COLS = {"duel": ("wins", "losses"), "rr": ("rr_wins", "rr_losses"), "dice": ("dice_wins", "dice_losses")}
DICE_FAIR = "🛡 Кубик бросает сам Telegram — бот не может подкрутить результат."

NOT_YOURS = "Это не твоя кнопка"

bot = None
r = Router()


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
        async with self.c.execute("PRAGMA table_info(users)") as cur:
            cols = {row["name"] for row in await cur.fetchall()}
        for col in ("rr_wins", "rr_losses", "dice_wins", "dice_losses"):
            if col not in cols:
                await self.c.execute(f"ALTER TABLE users ADD COLUMN {col} INTEGER DEFAULT 0")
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
                f"SELECT id,name,{col} AS v FROM users ORDER BY {col} DESC LIMIT ?", (n,)) as cur:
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


def winrate(w, l):
    return f"{round(w / (w + l) * 100)}%" if w + l else "—"


def th(m: Message):
    return m.message_thread_id if m.is_topic_message else None


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(x) for x in rows if x])


def close_btn(owner):
    return Btn(text="✕ Закрыть", callback_data=f"x:{owner}")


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
    return await say(m, f"⚠️ {me(m.from_user)}, {text}", ttl=ERR_TTL)


_last_cmd = {}
ALL_CMDS = set()


class Cmd(Filter):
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


_seen = {}
LOCKED = True
_lock_warned = 0.0
LOCK_TEXT = (f"🔒 <b>Игра на паузе</b>\n{DIV}\n"
             "Мне нужны права админа с галочкой <b>«Удаление сообщений»</b> — "
             "без неё я не смогу держать чат в чистоте.")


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


async def nope(chat_id):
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
                await nope(chat.id)
            return
        u = event.from_user
        if not u or u.is_bot:
            return
        if LOCKED:
            if isinstance(event, CallbackQuery):
                with suppress(Exception):
                    await event.answer("🔒 Игра на паузе: нет права удалять сообщения", show_alert=True)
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
    if e.new_chat_member.status not in ("member", "administrator", "restricted"):
        return
    if e.chat.id != ALLOWED_GROUP:
        return await nope(e.chat.id)
    was = LOCKED
    LOCKED = not has_delete_right(e.new_chat_member)
    if LOCKED and (not was or e.old_chat_member.status in ("left", "kicked")):
        with suppress(Exception):
            await bot.send_message(e.chat.id, LOCK_TEXT)
    elif was and not LOCKED:
        with suppress(Exception):
            await bot.send_message(e.chat.id, f"🔓 <b>Всё готово, можно играть</b>\n{DIV}\nМеню — /help")


@dataclass
class Game:
    id: int
    kind: str
    chat: int
    a: int
    an: str
    b: int | None
    bn: str | None
    stake: int
    msg: int = 0
    thread: int | None = None
    state: str = "wait"
    turn: int = 0
    rnd: int = 0
    ra: int = 0
    rb: int = 0
    ver: int = 0
    aim: dict = field(default_factory=dict)
    bullet: int = 0
    pulls: int = 0
    spins: dict = field(default_factory=dict)
    must_self: bool = False
    dice: dict = field(default_factory=dict)
    dice_msgs: list = field(default_factory=list)
    result: list = field(default_factory=list)
    log: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def other(self, u):
        return self.b if u == self.a else self.a

    def name(self, u):
        return self.an if u == self.a else self.bn

    def m(self, u):
        return mention(u, self.name(u))

    def title(self):
        e, t = GAMES[self.kind]
        return f"{e} <b>{t}</b>  <code>#{self.id}</code>"


GAMES_LIVE: dict[int, Game] = {}
LAST_LOSS: dict[int, float] = {}
BUSY: dict[int, int] = {}
SEQ = itertools.count(1)


def duel_chance(g: Game, u):
    base = DUEL_FIRST_SHOT if g.rnd == 0 else DUEL_CHANCE
    return base + DUEL_AIM * g.aim.get(u, 0)


def rr_left(g: Game):
    return RR_CHAMBERS - g.pulls


def rr_drum(g: Game):
    return " ".join(["○"] * g.pulls + ["●"] * rr_left(g))


def rr_spin(g: Game):
    g.bullet = random.randrange(RR_CHAMBERS)
    g.pulls = 0


def rr_pull(g: Game) -> bool:
    if g.pulls == g.bullet:
        return True
    g.pulls += 1
    return False


def player_line(g: Game, u, color):
    rating = g.ra if u == g.a else g.rb
    extra = ""
    if g.kind == "rr" and g.state == "fight":
        extra = "  🔄" if g.spins.get(u, 0) else "  ✖️"
    if g.kind == "dice" and u in g.dice:
        extra = f"  🎲 <b>{g.dice[u]}</b>"
    arrow = "  ◂" if g.state == "fight" and g.turn == u and g.kind != "dice" else ""
    return f"{color} {g.m(u)} · {rating}{extra}{arrow}"


def game_text(g: Game):
    if g.state == "wait":
        tgt = g.m(g.b) if g.b else "<i>любой желающий</i>"
        st = f"💰 Ставка: <b>{fmt(g.stake)}</b>" if g.stake else "⭐ Ставка: только рейтинг"
        fair = f"\n{DICE_FAIR}" if g.kind == "dice" else ""
        return (f"{g.title()}\n{DIV}\n"
                f"{g.m(g.a)} бросает вызов\n"
                f"Соперник: {tgt}\n{st}{fair}\n{DIV}\n"
                f"⏱ На ответ {CHALLENGE_TIMEOUT} сек")
    if g.state == "done":
        parts = [g.title(), DIV, *g.result, DIV,
                 player_line(g, g.a, "🔴"), player_line(g, g.b, "🔵")]
        if g.log:
            parts.append("<blockquote expandable>" + "\n".join(g.log[-30:]) + "</blockquote>")
        return "\n".join(parts)
    parts = [g.title(), DIV, player_line(g, g.a, "🔴"), player_line(g, g.b, "🔵")]
    if g.stake:
        parts.append(f"💰 Банк: <b>{fmt(g.stake * 2)}</b>")
    if g.kind == "rr":
        parts.append(f"🛢 Барабан: {rr_drum(g)}")
    if g.log:
        parts.append("<blockquote>" + "\n".join(g.log[-5:]) + "</blockquote>")
    else:
        parts.append(DIV)
    if g.kind == "duel":
        parts.append(f"▶️ Ход {g.m(g.turn)} · шанс <b>{duel_chance(g, g.turn)}%</b>")
    elif g.kind == "rr":
        if g.must_self:
            parts.append(f"▶️ {g.m(g.turn)}, щёлк вхолостую — теперь <b>стреляй в себя</b>")
        else:
            parts.append(f"▶️ Револьвер у {g.m(g.turn)} · патрон в любом из <b>{rr_left(g)}</b> гнёзд")
    else:
        parts.append("🎲 Кубики летят…")
        parts.append(DICE_FAIR)
        return "\n".join(parts)
    parts.append(f"⏱ {TURN_TIMEOUT} сек на ход")
    return "\n".join(parts)


def game_kb(g: Game):
    if g.state == "wait":
        return kb([Btn(text="✅ Принять", callback_data=f"g:acc:{g.id}"),
                   Btn(text="✖️ Отказаться" if g.b else "✖️ Отменить", callback_data=f"g:no:{g.id}")])
    if g.state != "fight":
        return None
    if g.kind == "duel":
        aim_row = [Btn(text=f"🔭 Прицелиться +{DUEL_AIM}%", callback_data=f"g:aim:{g.id}")] \
            if g.aim.get(g.turn, 0) < DUEL_MAX_AIM else []
        return kb([Btn(text=f"🎯 Выстрел · {duel_chance(g, g.turn)}%", callback_data=f"g:shot:{g.id}")],
                  aim_row,
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    if g.kind == "dice":
        return None
    if g.must_self:
        return kb([Btn(text="🫵 Выстрелить в себя", callback_data=f"g:self:{g.id}")],
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    spin_row = [Btn(text="🔄 Крутануть барабан", callback_data=f"g:spin:{g.id}")] \
        if g.spins.get(g.turn, 0) else []
    return kb([Btn(text="🎯 В соперника", callback_data=f"g:opp:{g.id}"),
               Btn(text="🫵 В себя", callback_data=f"g:self:{g.id}")],
              spin_row,
              [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])


async def redraw(g: Game):
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(game_text(g), chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))


def release(g: Game):
    GAMES_LIVE.pop(g.id, None)
    for u in (g.a, g.b):
        if u and BUSY.get(u) == g.id:
            BUSY.pop(u, None)


def drop_dice(g: Game, delay=0):
    for mid in g.dice_msgs:
        bg(_del(g.chat, mid, delay))
    g.dice_msgs = []


async def close_simple(g: Game, text, ttl=None):
    ttl = CANCEL_TTL if ttl is None else ttl
    g.state = "done"
    g.ver += 1
    release(g)
    drop_dice(g)
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(f"{g.title()}\n{DIV}\n{text}", chat_id=g.chat, message_id=g.msg)
    if ttl:
        bg(_del(g.chat, g.msg, ttl))


def arm(g: Game):
    g.ver += 1
    bg(_timeout(g, g.ver, CHALLENGE_TIMEOUT if g.state == "wait" else TURN_TIMEOUT))


async def _timeout(g: Game, ver, sec):
    await asyncio.sleep(sec)
    async with g.lock:
        if g.ver != ver or g.id not in GAMES_LIVE:
            return
        if g.state == "wait":
            await close_simple(g, "⌛ Никто не принял вызов.")
        elif g.state == "fight":
            u = g.turn
            await finish(g, g.other(u), u, f"⌛ {g.m(u)} не успел сходить — техническое поражение.")


async def finish(g: Game, w, l, why):
    g.state = "done"
    g.ver += 1
    g.log.append(why)
    LAST_LOSS[l] = time.time()
    W, L = await db.get(w), await db.get(l)
    ranked = await db.pair_count(w, l) < PAIR_LIMIT
    await db.pair_add(w, l)
    ea = 1 / (1 + 10 ** ((L["rating"] - W["rating"]) / 400))
    delta = max(1, round(ELO_K * (1 - ea))) if ranked else 0
    st = W["streak"] + 1 if ranked else W["streak"]
    pot = g.stake * 2
    wcol, lcol = STAT_COLS[g.kind]
    await db.add(w, pot)
    await db.set(w, rating=W["rating"] + delta, streak=st, best_streak=max(st, W["best_streak"]),
                 won=W["won"] + g.stake, **{wcol: W[wcol] + 1})
    await db.set(l, rating=max(0, L["rating"] - delta), streak=0 if ranked else L["streak"],
                 lost=L["lost"] + g.stake, **{lcol: L[lcol] + 1})
    money = f" · +{fmt(pot)} 💰" if pot else ""
    g.result = [f"🏆 <b>Победа:</b> {g.m(w)}", f"     +{delta} ⭐{money}",
                f"💀 <b>Поражение:</b> {g.m(l)}", f"     −{delta} ⭐ · отдых {LOSS_CD} сек"]
    if not ranked:
        g.result.append(f"ℹ️ Эта пара сегодня уже сыграла {PAIR_LIMIT} раза — рейтинг не меняется")
    elif st % 3 == 0:
        bonus = min(STREAK_BONUS_CAP, 50 * st)
        await db.add(w, bonus)
        g.result.append(f"🔥 Серия из {st} побед · +{fmt(bonus)} 💰")
    await db.escrow_del(g.id)
    release(g)
    drop_dice(g, 2)
    await redraw(g)
    if RESULT_TTL:
        bg(_del(g.chat, g.msg, RESULT_TTL))


def loss_wait(uid):
    return LOSS_CD - (time.time() - LAST_LOSS.get(uid, 0))


async def dice_flow(g: Game):
    try:
        while True:
            vals, msgs = {}, []
            for u in (g.a, g.b):
                if g.state != "fight":
                    return
                s = await bot.send_dice(g.chat, emoji="🎲", message_thread_id=g.thread)
                msgs.append(s.message_id)
                g.dice_msgs.append(s.message_id)
                await asyncio.sleep(DICE_ANIM)
                if g.state != "fight":
                    return
                vals[u] = g.dice[u] = s.dice.value
                g.log.append(f"🎲 {g.m(u)} выбрасывает <b>{s.dice.value}</b>")
                await redraw(g)
            if vals[g.a] != vals[g.b]:
                break
            g.log.append("🤝 Ничья — перебрасываем")
            g.dice = {}
            await redraw(g)
            await asyncio.sleep(1.5)
            for mid in msgs:
                bg(_del(g.chat, mid, 0))
                g.dice_msgs.remove(mid)
        async with g.lock:
            if g.state != "fight":
                return
            w = g.a if vals[g.a] > vals[g.b] else g.b
            await finish(g, w, g.other(w), f"🏁 Итог: {vals[w]} против {vals[g.other(w)]}")
    except Exception as e:
        logging.error("Кубик #%s сломался: %s", g.id, e)
        async with g.lock:
            if g.state == "fight":
                await db.add(g.a, g.stake)
                await db.add(g.b, g.stake)
                await db.escrow_del(g.id)
                await close_simple(g, "⚠️ Telegram не дал бросить кубик. Игра отменена, ставки возвращены.")


async def challenge(m: Message, args: list, kind: str):
    u = m.from_user
    if u.id in BUSY:
        return await err(m, "ты уже в игре — доиграй сначала.")
    if (w := loss_wait(u.id)) > 0:
        return await err(m, f"после поражения нужно перевести дух — ещё {int(w) + 1} сек.")
    p = await db.get(u.id)
    tid = tname = None
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created:
        tid, tname = rep.from_user.id, rep.from_user.full_name
        await db.touch(rep.from_user)
    stake = 0
    cmd = {"duel": "дуэль", "rr": "рулетка", "dice": "кубик"}[kind]
    for a in args:
        if a.startswith("@"):
            row = await db.by_username(a[1:])
            if not row:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            tid, tname = row["id"], row["name"]
        else:
            v = parse_amount(a, p["coins"])
            if v is None:
                return await err(m, f"формат: <code>{cmd} 100</code> ответом на сообщение "
                                    f"или <code>{cmd} @ник 100</code>")
            stake = v
    if tid == u.id:
        return await err(m, "сам с собой не получится.")
    if tid and tid in BUSY:
        return await err(m, "соперник сейчас в другой игре.")
    if stake > p["coins"]:
        return await err(m, f"не хватает монет — у тебя {fmt(p['coins'])} 💰")
    if tid:
        t = await db.get(tid)
        if t and t["coins"] < stake:
            return await err(m, f"у {mention(tid, tname)} только {fmt(t['coins'])} 💰")
    g = Game(id=next(SEQ), kind=kind, chat=m.chat.id, a=u.id, an=u.full_name, b=tid, bn=tname, stake=stake,
             thread=th(m))
    GAMES_LIVE[g.id] = g
    BUSY[u.id] = g.id
    s = await say(m, game_text(g), ttl=0, markup=game_kb(g))
    g.msg = s.message_id
    arm(g)


@r.message(Cmd("дуэль", "duel", "дуель", "вызов"))
async def duel_cmd(m: Message, args: list):
    await challenge(m, args, "duel")


@r.message(Cmd("рулетка", "roulette", "rr", "рр"))
async def rr_cmd(m: Message, args: list):
    await challenge(m, args, "rr")


@r.message(Cmd("кубик", "кости", "dice", "куб"))
async def dice_cmd(m: Message, args: list):
    await challenge(m, args, "dice")


@r.callback_query(F.data.startswith("g:"))
async def game_cb(c: CallbackQuery):
    _, act, gid = c.data.split(":")
    g = GAMES_LIVE.get(int(gid))
    if not g:
        return await c.answer("Игра уже закончилась")
    async with g.lock:
        if g.state == "wait":
            return await on_wait(c, g, act, c.from_user)
        if g.state == "fight":
            if c.from_user.id not in (g.a, g.b):
                return await c.answer(NOT_YOURS, show_alert=True)
            if act == "flee":
                u = c.from_user.id
                await c.answer("Ты сдался")
                return await finish(g, g.other(u), u, f"🏳 {g.m(u)} сдаётся.")
            if c.from_user.id != g.turn:
                return await c.answer("Сейчас ход соперника", show_alert=True)
            if g.kind == "duel":
                return await on_duel(c, g, act, c.from_user.id)
            return await on_rr(c, g, act, c.from_user.id)
    await c.answer()


async def on_wait(c: CallbackQuery, g: Game, act, user):
    u = user.id
    if act == "no":
        if u == g.a:
            await c.answer("Вызов отменён")
            return await close_simple(g, f"✖️ {g.m(g.a)} отозвал вызов.")
        if u == g.b:
            await c.answer()
            return await close_simple(g, f"🐔 {g.m(g.b)} отказался от вызова.")
        return await c.answer(NOT_YOURS, show_alert=True)
    if act != "acc":
        return await c.answer()
    if u == g.a:
        return await c.answer("Свой вызов принять нельзя", show_alert=True)
    if g.b and u != g.b:
        return await c.answer("Этот вызов не тебе", show_alert=True)
    if u in BUSY:
        return await c.answer("Ты уже в другой игре", show_alert=True)
    if (w := loss_wait(u)) > 0:
        return await c.answer(f"После поражения отдых — ещё {int(w) + 1} сек", show_alert=True)
    await db.touch(user)
    if not await db.spend(g.a, g.stake):
        await c.answer()
        return await close_simple(g, f"💸 У {g.m(g.a)} больше нет монет на ставку. Отмена.")
    if not await db.spend(u, g.stake):
        await db.add(g.a, g.stake)
        return await c.answer(f"Для игры нужно {fmt(g.stake)} 💰", show_alert=True)
    g.b, g.bn = u, user.full_name
    BUSY[u] = g.id
    await db.escrow_add(g.id, g.a, g.b, g.stake)
    g.ra, g.rb = (await db.get(g.a))["rating"], (await db.get(g.b))["rating"]
    g.turn = random.choice([g.a, g.b])
    g.state = "fight"
    if g.kind == "rr":
        rr_spin(g)
        g.spins = {g.a: RR_SPINS, g.b: RR_SPINS}
        g.log.append(f"🛢 Один патрон, {RR_CHAMBERS} гнёзд. Барабан раскручен.")
        g.log.append(f"🪙 Жребий: револьвер у {g.m(g.turn)}")
    elif g.kind == "dice":
        g.log.append("🎲 Бросаем по очереди, у кого больше — тот и победил")
        await redraw(g)
        bg(dice_flow(g))
        return await c.answer("Бросаем!")
    else:
        g.log.append(f"🪙 Жребий: первым стреляет {g.m(g.turn)}")
    arm(g)
    await redraw(g)
    await c.answer("Поехали!")


async def on_duel(c: CallbackQuery, g: Game, act, u):
    en = g.other(u)
    if act == "aim":
        if g.aim.get(u, 0) >= DUEL_MAX_AIM:
            return await c.answer("Точнее уже некуда — стреляй", show_alert=True)
        g.aim[u] = g.aim.get(u, 0) + 1
        g.log.append(f"🔭 {g.m(u)} целится… (+{DUEL_AIM}%)")
    elif act == "shot":
        p = duel_chance(g, u)
        g.aim[u] = 0
        if random.randint(1, 100) <= p:
            await c.answer("Попал!")
            return await finish(g, u, en, f"💥 {g.m(u)} попадает! ({p}%)")
        g.log.append("💨 " + random.choice(DUEL_MISS).format(g.m(u)))
    else:
        return await c.answer()
    g.rnd += 1
    g.turn = en
    arm(g)
    await redraw(g)
    await c.answer()


async def on_rr(c: CallbackQuery, g: Game, act, u):
    en = g.other(u)
    if act == "spin":
        if g.must_self:
            return await c.answer("Сначала выстрел в себя", show_alert=True)
        if not g.spins.get(u, 0):
            return await c.answer("Перекрут уже потрачен", show_alert=True)
        g.spins[u] -= 1
        rr_spin(g)
        g.log.append(f"🔄 {g.m(u)} раскручивает барабан")
        arm(g)
        await redraw(g)
        return await c.answer("Барабан раскручен")
    if act == "opp":
        if g.must_self:
            return await c.answer("Сначала выстрел в себя", show_alert=True)
        if rr_pull(g):
            await c.answer("БАХ!")
            return await finish(g, u, en, f"🎯 {g.m(u)} стреляет в {g.m(en)} — 💥 <b>БАХ!</b>")
        g.must_self = True
        g.log.append(f"🎯 {g.m(u)} стреляет в {g.m(en)}: щёлк. Теперь очередь виска…")
        arm(g)
        await redraw(g)
        return await c.answer("Щёлк. Теперь в себя.")
    if act != "self":
        return await c.answer()
    if rr_pull(g):
        await c.answer("БАХ...")
        return await finish(g, en, u, f"🫵 {g.m(u)} стреляет в себя — 💥 <b>БАХ!</b>")
    g.log.append(f"🫵 {g.m(u)} стреляет в себя: щёлк.")
    g.must_self = False
    g.rnd += 1
    g.turn = en
    arm(g)
    await redraw(g)
    await c.answer("Щёлк. Живой.")


@r.message(Cmd("профиль", "проф", "стата", "profile", "me"))
async def profile(m: Message, args: list):
    rep = m.reply_to_message
    u = rep.from_user if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created else m.from_user
    await db.touch(u)
    p = await db.get(u.id)
    status = "\n⚔️ <i>сейчас в игре</i>" if u.id in BUSY else ""
    await say(m,
              f"👤 <b>{me(u)}</b>\n{rank(p['rating'])}{status}\n{DIV}\n"
              f"⭐ Рейтинг: <b>{p['rating']}</b>\n"
              f"💰 Монеты: <b>{fmt(p['coins'])}</b>\n"
              f"🔥 Серия: {p['streak']} · лучшая {p['best_streak']}\n{DIV}\n"
              f"🎯 Дуэли: {p['wins']}–{p['losses']} · {winrate(p['wins'], p['losses'])}\n"
              f"🔫 Рулетка: {p['rr_wins']}–{p['rr_losses']} · {winrate(p['rr_wins'], p['rr_losses'])}\n"
              f"🎲 Кубик: {p['dice_wins']}–{p['dice_losses']} · {winrate(p['dice_wins'], p['dice_losses'])}\n"
              f"📊 Ставки: +{fmt(p['won'])} / −{fmt(p['lost'])}",
              markup=kb([close_btn(m.from_user.id)]))


async def top_text(col):
    rows = await db.top(col)
    title = "⭐ <b>ТОП ПО РЕЙТИНГУ</b>" if col == "rating" else "💰 <b>ТОП ПО МОНЕТАМ</b>"
    med = ["🥇", "🥈", "🥉"]
    lines = [title, DIV]
    for i, x in enumerate(rows):
        pos = med[i] if i < 3 else f"<code>{i + 1:>2}</code>"
        lines.append(f"{pos} {html.escape(x['name'] or '?')} — <b>{fmt(x['v'])}</b>")
    if not rows:
        lines.append("<i>пока пусто</i>")
    return "\n".join(lines)


def top_kb(col, owner):
    return kb([Btn(text=("● " if col == "rating" else "") + "⭐ Рейтинг", callback_data=f"top:rating:{owner}"),
               Btn(text=("● " if col == "coins" else "") + "💰 Монеты", callback_data=f"top:coins:{owner}")],
              [close_btn(owner)])


@r.message(Cmd("топ", "top", "рейтинг"))
async def top(m: Message, args: list):
    col = "coins" if args and args[0].lower() in ("богачей", "денег", "монет", "деньги", "coins") else "rating"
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
        return await err(m, f"бонус уже забран. Следующий через {left(wait)}.")
    amt = random.randint(250, 500)
    await db.add(p["id"], amt)
    await db.set(p["id"], last_daily=time.time())
    await say(m, f"🎁 {me(m.from_user)} забирает ежедневный бонус · <b>+{amt}</b> 💰")


@r.message(Cmd("работа", "работать", "work"))
async def work(m: Message, args: list):
    p = await db.get(m.from_user.id)
    wait = WORK_CD - (time.time() - p["last_work"])
    if wait > 0:
        return await err(m, f"ты ещё не отдохнул. Приходи через {left(wait)}.")
    job, lo, hi = random.choice(JOBS)
    amt = random.randint(lo, hi)
    await db.add(p["id"], amt)
    await db.set(p["id"], last_work=time.time())
    await say(m, f"🛠 {me(m.from_user)} {job} · <b>+{amt}</b> 💰")


HELP = {
    "main": f"""🎰 <b>ИГРОВОЙ КЛУБ</b>
{DIV}
Три игры один на один, рейтинг и монеты на ставки.
Купить ничего нельзя — всё решают удача и голова.

🎯 <code>дуэль</code> · 🔫 <code>рулетка</code> · 🎲 <code>кубик</code>
👤 <code>профиль</code> · 🏆 <code>топ</code>
🎁 <code>бонус</code> · 🛠 <code>работа</code>

Выбери раздел ниже 👇""",
    "duel": f"""🎯 <b>ДУЭЛЬ</b>
{DIV}
<code>дуэль 100</code> — ответом на сообщение
<code>дуэль @ник 100</code> — по нику
<code>дуэль 100</code> без ответа — открытый вызов
<code>дуэль</code> без суммы — только на рейтинг

Стреляете по очереди. Шанс попасть — <b>{DUEL_CHANCE}%</b>, и он не растёт.
🔭 <b>Прицелиться</b> — +{DUEL_AIM}% к следующему выстрелу (до {DUEL_MAX_AIM} раз), но ход уходит сопернику.
Самый первый выстрел — навскидку, <b>{DUEL_FIRST_SHOT}%</b>: так очерёдность не даёт преимущества.""",
    "rr": f"""🔫 <b>РУССКАЯ РУЛЕТКА</b>
{DIV}
<code>рулетка 100</code> — так же, как дуэль

В барабане {RR_CHAMBERS} гнёзд и один патрон. Каждый щелчок приближает его.
За ход выбери:
🎯 <b>В соперника</b> — если щёлк, следующим нажатием стреляешь в себя
🫵 <b>В себя</b> — один выстрел, потом револьвер у соперника
🔄 <b>Крутануть</b> — перемешать барабан (по {RR_SPINS} разу на игру), потом всё равно стрелять

Барабан на экране: ○ — уже щёлкнуло, ● — ещё неизвестно.""",
    "dice": f"""🎲 <b>КУБИК</b>
{DIV}
<code>кубик 100</code> — так же, как дуэль

Бот бросает кубик за каждого по очереди, у кого больше — тот забирает банк.
Ничья — кубики удаляются и бросаются заново.

{DICE_FAIR}""",
    "eco": f"""💰 <b>МОНЕТЫ И РЕЙТИНГ</b>
{DIV}
🎁 <code>бонус</code> — 250–500 💰 раз в сутки
🛠 <code>работа</code> — 30–200 💰 раз в час
Победитель забирает весь банк и ⭐ рейтинг (ELO).
Каждые 3 победы подряд — бонус до {STREAK_BONUS_CAP} 💰.
Одна пара влияет на рейтинг до {PAIR_LIMIT} раз в сутки.
Не сходил за {TURN_TIMEOUT} сек — поражение.
После поражения — {LOSS_CD} сек отдыха.

Суммы: <code>500</code>, <code>2к</code>, <code>всё</code>""",
}


def help_kb(sec, owner):
    def b(key, text):
        return Btn(text=("● " if sec == key else "") + text, callback_data=f"h:{key}:{owner}")
    return kb([b("duel", "🎯 Дуэль"), b("rr", "🔫 Рулетка"), b("dice", "🎲 Кубик")],
              [b("eco", "💰 Монеты"), b("main", "🏠 Меню")],
              [close_btn(owner)])


@r.message(Cmd("помощь", "help", "start", "команды", "меню", "игра"))
async def help_cmd(m: Message, args: list):
    await say(m, HELP["main"], markup=help_kb("main", m.from_user.id))


@r.callback_query(F.data.startswith("h:"))
async def help_cb(c: CallbackQuery):
    _, sec, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(HELP.get(sec, HELP["main"]), reply_markup=help_kb(sec, owner))
    await c.answer()


async def cancel_all(text):
    n = 0
    for g in list(GAMES_LIVE.values()):
        async with g.lock:
            if g.state == "fight":
                await db.add(g.a, g.stake)
                await db.add(g.b, g.stake)
                await db.escrow_del(g.id)
            if g.state != "done":
                await close_simple(g, text)
                n += 1
    return n


async def shutdown():
    with suppress(Exception):
        await cancel_all("🛑 Бот выключен, игра отменена, ставки возвращены.")
    with suppress(Exception):
        await db.escrow_refund_all()
    for t in list(_tasks):
        t.cancel()
    with suppress(Exception):
        await db.c.close()
    if bot:
        with suppress(Exception):
            await bot.session.close()


async def main():
    global bot
    logging.basicConfig(level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s")
    if not TOKEN or not ALLOWED_GROUP:
        raise SystemExit("Заполни token и allowed_group в .env")
    await db.open()
    await db.escrow_refund_all()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    dp = Dispatcher()
    dp.message.outer_middleware(Gate())
    dp.callback_query.outer_middleware(Gate())
    dp.include_router(r)
    try:
        cmds = [
            BotCommand(command="duel", description="🎯 Дуэль (ответом, можно со ставкой)"),
            BotCommand(command="roulette", description="🔫 Русская рулетка"),
            BotCommand(command="dice", description="🎲 Кубик"),
            BotCommand(command="profile", description="👤 Профиль"),
            BotCommand(command="top", description="🏆 Топ"),
            BotCommand(command="bonus", description="🎁 Ежедневный бонус"),
            BotCommand(command="work", description="🛠 Работа"),
            BotCommand(command="help", description="📖 Меню и правила"),
        ]
        for scope in (BotCommandScopeAllGroupChats(), BotCommandScopeChat(chat_id=ALLOWED_GROUP)):
            try:
                await bot.set_my_commands(cmds, scope=scope)
            except Exception as e:
                logging.error("Не удалось выставить меню команд (%s): %s", scope.type, e)
        with suppress(Exception):
            flags = {k: False for k, f in ChatAdministratorRights.model_fields.items() if f.is_required()}
            flags["can_delete_messages"] = True
            await bot.set_my_default_administrator_rights(ChatAdministratorRights(**flags))
        await refresh_lock()
        await bot.delete_webhook(drop_pending_updates=True)
        print("Бот запущен. Ctrl+C — остановить.")
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    print("Бот остановлен.")
