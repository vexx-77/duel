import asyncio
import html
import itertools
import json
import logging
import os
import random
import re
import secrets
import time
import unicodedata
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv

import nick
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.filters import Filter
from aiogram.types import (BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats,
                           CallbackQuery, ChatAdministratorRights, ChatMemberUpdated,
                           InlineKeyboardButton as Btn, InlineKeyboardMarkup, Message, ReplyParameters)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
GLOBAL_DIR = os.path.join(DATA_DIR, "global")
USERS_DIR = os.path.join(GLOBAL_DIR, "users")
GROUPS_DIR = os.path.join(GLOBAL_DIR, "groups")
for _d in (DATA_DIR, USERS_DIR, GROUPS_DIR):
    os.makedirs(_d, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))

TOKEN = (os.getenv("token") or "").strip()


def _del_time():
    v = str(os.getenv("del_time") or "").strip()
    if not v.lstrip("-").isdigit():
        return 60
    return max(0, min(86400, int(v)))


DEL_TIME = _del_time()


def cap(sec):
    return min(sec, DEL_TIME) if DEL_TIME else 0


START_COINS = 500
START_RATING = 100
INFO_TTL = DEL_TIME
ERR_TTL = cap(8)
CANCEL_TTL = cap(15)
RESULT_TTL = DEL_TIME
CHALLENGE_TIMEOUT = 300
TURN_TIMEOUT = 180
LOSS_CD = 10
DICE_ANIM = 4
DAILY_CD = 24 * 3600
WORK_CD = 10800
FLEE_CONFIRM = 5
PICK_TTL = 60
PICK_MAX = 8
TX_FREE_DAY = 500
TX_FEE = 5
TX_CD = 300
TX_CONFIRM = 150
TX_CONFIRM2 = 5000
TX_TTL = 90
WORK_CURVE = ((3, 1.0), (6, 2.3), (9, 3.5), (12, 5.0))
ELO_K = 3.2
LOSS_RATIO = 0.6
FLOOD_DELAY = 1.0
STREAK_BONUS_CAP = 300
UNAME_CHECK = 6 * 3600
NAME_MAX = 20
TOP_SIZE = 10
PAGE_SIZE = 10
GROUP_HISTORY_MAX = 100
PERSONAL_HISTORY_MAX = 1000
WATCH_EVERY = 20
PENDING_TTL = 300
INPUT_TTL = 90
KEEP_LAST = 7
BAD_IDS = {777000, 1087968824, 136817688, 1271266957}

DUEL_FIRST_SHOT = 5
DUEL_CHANCE = 10
DUEL_AIM = 5
DUEL_MAX_AIM = 2
DUEL_LONG_AT = 20
DUEL_DRAW_AT = 100

RR_CHAMBERS = 6
RR_SPINS = 1

BOT_NAME = "Стрельбище дикого телеграма"
BOT_NAME_OFF = "🛑 | Стрельбище дикого телеграма"

MSK = timezone(timedelta(hours=3))
DIV = "━━━━━ ✦ ━━━━━"
ANON = "Анонимный стрелок."
GROUPS = ("group", "supergroup")

RANKS = [(150, "👑 Легенда"), (130, "💎 Мастер"), (115, "🔥 Ветеран"),
         (100, "🎯 Стрелок"), (0, "🌱 Новичок")]

JOBS = [
    ("разгрузка фуры с арбузами", 60, 130), ("ремонт роутера для соседа", 50, 120),
    ("смена за барной стойкой", 70, 140), ("выгул шести собак разом", 40, 110),
    ("помощь с переездом", 60, 150), ("раздача листовок у метро", 30, 90),
    ("сборка шкафа без инструкции", 80, 160), ("продажа старого велосипеда", 50, 200),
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
    "duel": ("🎯", "ДУЭЛЬ", "Дуэль"),
    "rr": ("🔫", "РУССКАЯ РУЛЕТКА", "Русская рулетка"),
    "dice": ("🎲", "КУБИК", "Кубик"),
}
STAT_KEYS = ("duel_w", "duel_l", "rr_w", "rr_l", "dice_w", "dice_l", "won", "lost")
STAT_COLS = {"duel": ("duel_w", "duel_l"), "rr": ("rr_w", "rr_l"), "dice": ("dice_w", "dice_l")}
DICE_FAIR = "🛡 Кубик бросает сам Telegram — бот не может подкрутить результат."
NOT_YOURS = "Это не твоя кнопка"

bot = None
BOT_USERNAME = ""
BOT_ID = 0
BOT_NAME = "Бот"
r = Router()

_KEEP = {"️", "︎", "⃣", "‍"}


def clean_name(s):
    s = unicodedata.normalize("NFC", s or "")
    out, mark = [], False
    for ch in s:
        if ch in _KEEP:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me"):
            if not mark:
                out.append(ch)
            mark = True
            continue
        mark = False
        if cat in ("Cc", "Cf", "Co", "Cs"):
            continue
        out.append(ch)
    s = re.sub(r"\s+", " ", "".join(out)).strip() or "Без имени"
    return s if len(s) <= NAME_MAX else s[:NAME_MAX - 1] + "…"


def esc(s):
    return html.escape(s or "?")


def fmt(n):
    return f"{n:,}".replace(",", " ")


def signed(n):
    return f"+{n}" if n > 0 else (f"−{abs(n)}" if n < 0 else "0")


def dur(s):
    if s % 60 == 0:
        m = s // 60
        if m % 10 == 1 and m % 100 != 11:
            w = "минуту"
        elif 2 <= m % 10 <= 4 and not 12 <= m % 100 <= 14:
            w = "минуты"
        else:
            w = "минут"
        return f"{m} {w}"
    return f"{s} сек"


def left(s):
    s = int(s)
    h, m = s // 3600, (s % 3600) // 60
    return f"{h} ч {m} мин" if h else f"{max(1, m)} мин"


def winrate(w, l):
    return f"{round(w / (w + l) * 100)}%" if w + l else "—"


def rank(rating):
    return next(t for lim, t in RANKS if rating >= lim)


def fmt_dt(ts):
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m.%Y %H:%M")


def age_text(ts):
    sec = max(0, int(time.time() - ts))
    d, h, mi = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    if d < 1:
        return f"{h}ч., {mi}мин." if h else f"{mi}мин."
    if d < 14:
        return f"{d}дн., {h}ч."
    if d < 30:
        return f"{d}дн."
    y, rest = d // 365, d % 365
    mo, dd = rest // 30, rest % 30
    parts = [f"{y}г." if y else "", f"{mo}мес." if mo else "", f"{dd}дн." if dd else ""]
    return ", ".join(p for p in parts if p)


def work_mult(elapsed):
    h = elapsed / 3600
    pts = WORK_CURVE
    if h <= pts[0][0]:
        return 1.0
    if h >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if h <= x1:
            return y0 + (y1 - y0) * (h - x0) / (x1 - x0)


def new_stats():
    return {k: 0 for k in STAT_KEYS}


def default(kind, ids):
    now = time.time()
    if kind == "u":
        return {"v": 2, "id": ids[0], "name": "?", "uname": "", "unames": [], "coins": START_COINS,
                "rating": START_RATING, "streak": 0, "best_streak": 0, "last_daily": 0.0, "last_work": 0.0,
                "hide_link": False, "anon": False, "frozen": 0, "fee_recv": False, "x_day": "", "x_sum": 0, "x_to": {}, "stats": new_stats(), "history": [],
                "created": now}
    if kind == "gu":
        return {"v": 2, "gid": ids[0], "id": ids[1], "rating": START_RATING, "stats": new_stats(),
                "created": now}
    return {"v": 2, "id": ids[0], "title": "", "history": [], "created": now}


def games_of(stats):
    return sum(stats[k] for k in ("duel_w", "duel_l", "rr_w", "rr_l", "dice_w", "dice_l"))


def is_junk_id(uid):
    return uid <= 0 or uid in BAD_IDS


def is_junk(obj):
    return is_junk_id(obj["id"]) or (obj["uname"].endswith("bot") and not games_of(obj["stats"])
                                     and not obj["last_daily"] and not obj["last_work"])


def normalize(kind, data, ids):
    if not isinstance(data, dict):
        raise ValueError("not a dict")
    base = default(kind, ids)
    for k, dv in base.items():
        if k not in data:
            continue
        v = data[k]
        if isinstance(dv, bool):
            base[k] = bool(v)
        elif isinstance(dv, int):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                base[k] = int(v)
        elif isinstance(dv, float):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                base[k] = float(v)
        elif isinstance(dv, str):
            if isinstance(v, str):
                base[k] = v
        elif k == "stats":
            if isinstance(v, dict):
                base[k] = {s: int(v.get(s) or 0) for s in STAT_KEYS}
        elif k == "x_to":
            if isinstance(v, dict):
                base[k] = {str(a): float(b) for a, b in v.items() if isinstance(b, (int, float))}
        elif k == "unames":
            if isinstance(v, list):
                base[k] = [str(x) for x in v if x]
        elif k == "history":
            if isinstance(v, list):
                base[k] = [e for e in v if isinstance(e, dict) and "p" in e and "t" in e]
    base["v"] = 2
    for k in ("coins", "frozen", "rating", "streak", "best_streak"):
        if k in base:
            base[k] = max(0, base[k])
    if kind == "u":
        base["id"] = ids[0]
    elif kind == "gu":
        base["gid"], base["id"] = ids
    else:
        base["id"] = ids[0]
    return base


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), "ok"
    except FileNotFoundError:
        return None, "missing"
    except ValueError:
        return None, "corrupt"


def write_atomic(path, obj):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.remove(tmp)
        raise


def load_entity(path, kind, ids):
    data, state = read_json(path)
    if state == "ok":
        try:
            return normalize(kind, data, ids), False
        except (ValueError, TypeError):
            state = "corrupt"
    if state == "corrupt":
        dst = f"{path}.corrupt-{int(time.time())}"
        with suppress(OSError):
            os.replace(path, dst)
        logging.error("Повреждён файл %s, перенесён в %s и создан заново", path, dst)
    return default(kind, ids), True


def p_user(uid):
    return os.path.join(USERS_DIR, f"user_{uid}.json")


def p_group(gid):
    return os.path.join(GROUPS_DIR, f"group_{gid}.json")


def p_gu(gid, uid):
    return os.path.join(DATA_DIR, f"group_{gid}", f"user_{uid}.json")


def cleanup_tmp():
    for root in (DATA_DIR, GLOBAL_DIR):
        for dp, _, files in os.walk(root):
            for fn in files:
                if fn.startswith(".") and fn.endswith(".tmp"):
                    with suppress(OSError):
                        os.remove(os.path.join(dp, fn))


class Tx:
    def __init__(self, store, keys):
        self.s = store
        self.keys = sorted(set(keys), key=repr)
        self.dirty = set()
        self.held = []

    async def __aenter__(self):
        try:
            for k in self.keys:
                lk = self.s.lock(k)
                await lk.acquire()
                self.held.append(lk)
            for k in self.keys:
                await self.s.load(k)
                if k in self.s.fresh:
                    self.dirty.add(k)
                    self.s.fresh.discard(k)
        except BaseException:
            self.release()
            raise
        return self

    def release(self):
        for lk in self.held:
            lk.release()
        self.held = []

    async def __aexit__(self, et, ev, tb):
        try:
            if et is None:
                for k in sorted(self.dirty, key=repr):
                    await self.s.save(k)
            else:
                for k in self.keys:
                    self.s.cache.pop(k, None)
        except BaseException:
            for k in self.keys:
                self.s.cache.pop(k, None)
            raise
        finally:
            self.release()
        return False

    def r(self, key):
        return self.s.cache[key]

    def w(self, key):
        self.dirty.add(key)
        return self.s.cache[key]


class Store:
    def __init__(self):
        self.cache = {}
        self.locks = {}
        self.fresh = set()
        self.gidx = {}
        self.uidx = {}
        self.grp = {}
        self.grp_ready = set()
        self.grp_build = {}

    def lock(self, key):
        lk = self.locks.get(key)
        if lk is None:
            lk = self.locks[key] = asyncio.Lock()
        return lk

    def path(self, key):
        k = key[0]
        if k == "u":
            return p_user(key[1])
        if k == "gu":
            return p_gu(key[1], key[2])
        return p_group(key[1])

    async def load(self, key):
        obj = self.cache.get(key)
        if obj is not None:
            return obj
        obj, fresh = await asyncio.to_thread(load_entity, self.path(key), key[0], key[1:])
        self.cache[key] = obj
        if fresh:
            self.fresh.add(key)
        return obj

    async def save(self, key):
        obj = self.cache[key]
        await asyncio.to_thread(write_atomic, self.path(key), obj)
        self.index(key, obj)

    def tx(self, *keys):
        return Tx(self, keys)

    async def read(self, key):
        async with self.lock(key):
            return await self.load(key)

    def index(self, key, obj):
        if key[0] == "u":
            uid = obj["id"]
            old = self.gidx.get(uid)
            if old:
                for un in old["names"]:
                    if self.uidx.get(un) == uid:
                        del self.uidx[un]
            names = [x for x in [obj["uname"], *obj["unames"]] if x]
            self.gidx[uid] = {"rating": obj["rating"], "coins": obj["coins"], "names": names,
                              "games": games_of(obj["stats"]), "name": obj["name"],
                              "eco": bool(obj["last_daily"] or obj["last_work"])}
            for un in names:
                self.uidx[un] = uid
        elif key[0] == "gu":
            gr = self.grp.get(key[1])
            if gr is not None:
                gr[key[2]] = (obj["rating"], games_of(obj["stats"]))

    def scan_sync(self):
        cleanup_tmp()
        out, junk = [], set()
        for fn in os.listdir(USERS_DIR):
            if not (fn.startswith("user_") and fn.endswith(".json")):
                continue
            try:
                uid = int(fn[5:-5])
            except ValueError:
                continue
            path = os.path.join(USERS_DIR, fn)
            raw, _ = read_json(path)
            obj, fresh = load_entity(path, "u", (uid,))
            if fresh:
                continue
            if is_junk(obj):
                junk.add(uid)
                with suppress(OSError):
                    os.remove(path)
                continue
            if obj["frozen"] > 0:
                obj["coins"] += obj["frozen"]
                obj["frozen"] = 0
                write_atomic(path, obj)
            out.append(obj)
        for dn in os.listdir(DATA_DIR):
            d = os.path.join(DATA_DIR, dn)
            if not (dn.startswith("group_") and os.path.isdir(d)):
                continue
            for fn in os.listdir(d):
                if fn.startswith("user_") and fn.endswith(".json"):
                    try:
                        uid = int(fn[5:-5])
                    except ValueError:
                        continue
                    if is_junk_id(uid) or uid in junk:
                        with suppress(OSError):
                            os.remove(os.path.join(d, fn))
        return out, len(junk)

    async def startup(self):
        out, _ = await asyncio.to_thread(self.scan_sync)
        for obj in out:
            self.index(("u", obj["id"]), obj)

    async def group_ratings(self, gid):
        if gid not in self.grp_ready:
            lk = self.grp_build.setdefault(gid, asyncio.Lock())
            async with lk:
                if gid not in self.grp_ready:
                    gr = self.grp.setdefault(gid, {})
                    d = os.path.join(DATA_DIR, f"group_{gid}")
                    names = await asyncio.to_thread(lambda: os.listdir(d) if os.path.isdir(d) else [])
                    for fn in names:
                        if fn.startswith("user_") and fn.endswith(".json"):
                            with suppress(ValueError):
                                uid = int(fn[5:-5])
                                if not is_junk_id(uid):
                                    o = await self.read(("gu", gid, uid))
                                    gr[uid] = (o["rating"], games_of(o["stats"]))
                    self.grp_ready.add(gid)
        return self.grp[gid]

    def by_username(self, un):
        return self.uidx.get(un.lower())


store = Store()


_tasks = set()


def bg(coro):
    t = asyncio.create_task(coro)
    _tasks.add(t)
    t.add_done_callback(_tasks.discard)
    return t


async def _del(chat, mid, delay=0):
    if delay:
        await asyncio.sleep(delay)
    with suppress(Exception):
        await bot.delete_message(chat, mid)


TRACK = {}
META = {}


def forget(chat, mid, cancel=True):
    m = META.pop((chat, mid), None)
    lst = TRACK.get(chat)
    if lst and mid in lst:
        lst.remove(mid)
    if m and cancel and m["task"]:
        m["task"].cancel()
    return m


async def _timed_del(chat, mid, delay):
    await asyncio.sleep(delay)
    m = forget(chat, mid, cancel=False)
    for x in [mid, *(m["extras"] if m else [])]:
        with suppress(Exception):
            await bot.delete_message(chat, x)


def rebalance(chat):
    for mid in TRACK.get(chat, [])[:-KEEP_LAST]:
        m = META.get((chat, mid))
        if m and m["delay"] and m["task"] is None:
            m["task"] = bg(_timed_del(chat, mid, m["delay"]))


def track(chat, mid):
    if not DEL_TIME or not mid or chat > 0 or (chat, mid) in META:
        return
    META[(chat, mid)] = {"delay": None, "extras": [], "task": None}
    TRACK.setdefault(chat, []).append(mid)
    rebalance(chat)


def unschedule(chat, mid):
    m = forget(chat, mid)
    return m["extras"] if m else []


def schedule(chat, mid, delay, extras=None):
    if not DEL_TIME or not mid or chat > 0:
        return
    track(chat, mid)
    m = META[(chat, mid)]
    if m["task"]:
        m["task"].cancel()
        m["task"] = None
    m["delay"] = delay or None
    if extras is not None:
        m["extras"] = list(extras)
    rebalance(chat)


def bump(chat, mid):
    m = META.get((chat, mid))
    if m and m["task"] and m["delay"]:
        m["task"].cancel()
        m["task"] = bg(_timed_del(chat, mid, m["delay"]))


def mention(uid, name):
    if uid == BOT_ID:
        return f"🤖 <b>{esc(name)}</b>"
    return f'<a href="tg://user?id={uid}">{esc(name)}</a>'


def me(u):
    return mention(u.id, clean_name(u.full_name))


def public_name(row):
    if row.get("anon"):
        return f"<i>{ANON}</i>"
    name = esc(row.get("name"))
    if row.get("hide_link"):
        return name
    url = f"https://t.me/{row['uname']}" if row.get("uname") else f"tg://user?id={row['id']}"
    return f'<a href="{url}">{name}</a>'


def is_private(chat):
    return chat.type == "private"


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


async def say(m: Message, text, ttl=None, markup=None):
    s = await bot.send_message(m.chat.id, text, reply_markup=markup, message_thread_id=th(m))
    if not is_private(m.chat):
        d = INFO_TTL if ttl is None else ttl
        if d:
            schedule(s.chat.id, s.message_id, d, [m.message_id])
    return s


async def err(m, text, markup=None):
    prefix = "⚠️ " if is_private(m.chat) else f"⚠️ {me(m.from_user)}, "
    return await say(m, prefix + text, ttl=ERR_TTL, markup=markup)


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
        n = 1
        if len(parts) > 1 and f"{w} {parts[1].lower()}" in self.names:
            w = f"{w} {parts[1].lower()}"
            n = 2
        if w not in self.names:
            return False
        now = time.monotonic()
        if now - _last_cmd.get(m.from_user.id, 0) < FLOOD_DELAY:
            return False
        _last_cmd[m.from_user.id] = now
        return {"args": parts[n:]}


def is_cmd(text):
    if not text:
        return False
    parts = text.split()
    w = parts[0].lower()
    if w[0] in "/!.":
        w = w[1:]
    w = w.split("@")[0]
    return w in ALL_CMDS or (len(parts) > 1 and f"{w} {parts[1].lower()}" in ALL_CMDS)


LOCK: dict[int, bool] = {}
_lock_warned: dict[int, float] = {}
LOCK_TEXT = (f"🔒 <b>Игра на паузе</b>\n{DIV}\n"
             "Мне нужны права админа с галочкой <b>«Удаление сообщений»</b> — "
             "без неё я не смогу держать чат в чистоте.")


def has_delete_right(member) -> bool:
    return member.status == "administrator" and bool(getattr(member, "can_delete_messages", False))


async def locked(chat_id):
    if chat_id not in LOCK:
        try:
            LOCK[chat_id] = not has_delete_right(await bot.get_chat_member(chat_id, bot.id))
        except Exception as e:
            logging.error("Не смог проверить права в чате %s: %s", chat_id, e)
            return True
    return LOCK[chat_id]


_known = {}
_uname_checked: dict[int, float] = {}


async def ensure(u, chat=None):
    cid = chat.id if chat is not None and chat.type in GROUPS else None
    sig = (u.full_name, u.username, chat.title if cid else None)
    key = (u.id, cid)
    now = time.time()
    c = _known.get(key)
    if c and c[0] == sig and now - c[1] < 600:
        return
    keys = [("u", u.id)]
    if cid:
        keys += [("gu", cid, u.id), ("g", cid)]
    async with store.tx(*keys) as t:
        g = t.r(("u", u.id))
        upd = {}
        name = clean_name(u.full_name)
        if g["name"] != name:
            upd["name"] = name
        cur = (u.username or "").lower()
        if cur != g["uname"] and not (cur and cur in g["unames"]):
            upd["uname"] = cur
            upd["unames"] = [cur] if cur else []
            _uname_checked.pop(u.id, None)
        if cid:
            grp = t.r(("g", cid))
            if chat.title and grp["title"] != chat.title:
                t.w(("g", cid))["title"] = chat.title
        if upd:
            t.w(("u", u.id)).update(upd)
    _known[key] = (sig, now)


async def check_usernames(uid):
    _uname_checked[uid] = time.time()
    try:
        ch = await bot.get_chat(uid)
    except Exception:
        return
    active = [x.lower() for x in (getattr(ch, "active_usernames", None) or [])]
    if ch.username and ch.username.lower() not in active:
        active.insert(0, ch.username.lower())
    async with store.tx(("u", uid)) as t:
        g = t.r(("u", uid))
        upd = {}
        if g["unames"] != active:
            upd["unames"] = active
        if g["uname"] not in active and (active or g["uname"]):
            upd["uname"] = active[0] if active else ""
        if upd:
            t.w(("u", uid)).update(upd)


class Gate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        msg = event.message if isinstance(event, CallbackQuery) else event
        if not msg or msg.chat.type == "channel":
            return
        u = event.from_user
        if not u or u.is_bot or is_junk_id(u.id) or getattr(msg, "sender_chat", None):
            return
        chat = msg.chat
        if chat.type in GROUPS and await locked(chat.id):
            if isinstance(event, CallbackQuery):
                with suppress(Exception):
                    await event.answer("🔒 Игра на паузе: нет права удалять сообщения", show_alert=True)
            elif is_cmd(event.text) and time.time() - _lock_warned.get(chat.id, 0) > 60:
                _lock_warned[chat.id] = time.time()
                with suppress(Exception):
                    await bot.send_message(chat.id, LOCK_TEXT, message_thread_id=th(event))
            return
        if isinstance(event, CallbackQuery):
            bump(chat.id, msg.message_id)
        try:
            await ensure(u, chat)
            if time.time() - _uname_checked.get(u.id, 0) > UNAME_CHECK:
                _uname_checked[u.id] = time.time()
                bg(check_usernames(u.id))
            return await handler(event, data)
        except Exception:
            logging.exception("Ошибка обработки события")
            if isinstance(event, CallbackQuery):
                with suppress(Exception):
                    await event.answer("Что-то пошло не так, попробуй ещё раз", show_alert=True)


@r.my_chat_member()
async def on_my_member(e: ChatMemberUpdated):
    if e.chat.type not in GROUPS:
        return
    if e.new_chat_member.status not in ("member", "administrator", "restricted"):
        LOCK.pop(e.chat.id, None)
        return
    was = LOCK.get(e.chat.id, True)
    now = not has_delete_right(e.new_chat_member)
    LOCK[e.chat.id] = now
    joined = e.old_chat_member.status in ("left", "kicked")
    if now and (joined or not was):
        with suppress(Exception):
            await bot.send_message(e.chat.id, LOCK_TEXT)
    elif not now and (was or joined):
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
    cmd: int = 0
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
    nudges: list = field(default_factory=list)
    solo: bool = False
    flee: dict = field(default_factory=dict)
    shown: str = ""
    bonus: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def other(self, u):
        return self.b if u == self.a else self.a

    def name(self, u):
        return self.an if u == self.a else self.bn

    def m(self, u):
        return mention(u, self.name(u))

    def title(self):
        e, t, _ = GAMES[self.kind]
        return f"{e} <b>{t}</b>"



OFFER = [
    "{m}, пока никто не откликнулся. Может, сыграем с тобой вдвоём?",
    "{m}, желающих нет, зато есть я. Составить компанию?",
    "{m}, вызов остался без ответа. Могу занять место соперника.",
    "{m}, тишина в чате. Давай я побуду твоим противником?",
    "{m}, четыре минуты ожидания — это много. Сыграю с тобой, если хочешь.",
]
OFFER_AT = 240


GAMES_LIVE: dict[int, Game] = {}
BUSY: dict[int, int] = {}
LAST_LOSS: dict[int, float] = {}
SEQ = itertools.count(1)


def duel_chance(g: Game, u):
    base = DUEL_FIRST_SHOT if g.rnd == 0 else DUEL_CHANCE
    return min(100, base + DUEL_AIM * g.aim.get(u, 0) + g.bonus.get(u, 0))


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
    if g.solo:
        rating = None
    else:
        rating = g.ra if u == g.a else g.rb
    extra = ""
    if g.kind == "rr" and g.state == "fight" and g.spins.get(u, 0):
        extra = " · 🔄"
    if g.kind == "dice" and u in g.dice:
        extra = f" · 🎲 <b>{g.dice[u]}</b>"
    star = f" · ⭐{rating}" if rating is not None else ""
    return f"{color} {g.m(u)}{star}{extra}"


def head_line(g: Game):
    if g.solo:
        return f"{g.title()} · 🤖 тренировка"
    if not g.stake:
        return f"{g.title()} · ⭐ на рейтинг"
    bank = g.stake * 2 if g.state != "wait" else g.stake
    return f"{g.title()} · 💰 <b>{fmt(bank)}</b>"


def game_text(g: Game):
    if g.state == "wait":
        tgt = mention(g.b, g.bn) if g.b else "<i>любой желающий</i>"
        st = f"💰 Ставка: <b>{fmt(g.stake)}</b>" if g.stake else "⭐ Ставка: только рейтинг"
        fair = f"\n{DICE_FAIR}" if g.kind == "dice" else ""
        return (f"{g.title()}\n{DIV}\n"
                f"{esc(g.an)} бросает вызов\n"
                f"<blockquote>Соперник: {tgt}\n{st}{fair}</blockquote>\n"
                f"⏱ На ответ <b>{dur(CHALLENGE_TIMEOUT)}</b>")
    if g.state == "done":
        parts = [head_line(g), DIV, *g.result]
        if g.log:
            parts.append("<blockquote expandable>" + "\n".join(g.log[-30:]) + "</blockquote>")
        return "\n".join(parts)
    parts = [head_line(g), DIV, player_line(g, g.a, "🔴"), player_line(g, g.b, "🔵"), DIV]
    if g.kind == "dice":
        parts += ["🎲 <b>Кубики летят…</b>", DICE_FAIR]
        if g.log:
            parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
        return "\n".join(parts)
    if g.kind == "duel":
        parts += [f"👉 <b>Ход: {g.m(g.turn)}</b>", f"🎯 Шанс попадания: <b>{duel_chance(g, g.turn)}%</b>"]
        if g.bonus.get(g.turn):
            parts.append(f"📈 Дуэль затянулась: <b>+{g.bonus[g.turn]}%</b> к шансу")
    else:
        parts.append(f"🛢 {rr_drum(g)}")
        if g.must_self:
            parts.append(f"👉 <b>{g.m(g.turn)}: выстрел в себя</b>")
        else:
            parts.append(f"👉 <b>Револьвер у {g.m(g.turn)}</b>")
        parts.append(f"🎰 Патрон в одном из <b>{rr_left(g)}</b> гнёзд")
    if g.log:
        parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
    parts.append(f"⏱ <b>{dur(TURN_TIMEOUT)}</b> на ход")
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
                  *([[Btn(text="🤝 Объявить ничью", callback_data=f"g:draw:{g.id}")]] if g.rnd >= DUEL_DRAW_AT else []),
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    if g.kind == "dice":
        return None
    spin_row = [Btn(text="🔄 Крутануть барабан", callback_data=f"g:spin:{g.id}")] \
        if g.spins.get(g.turn, 0) else []
    if g.must_self:
        return kb([Btn(text="🫵 Выстрелить в себя", callback_data=f"g:self:{g.id}")],
                  spin_row,
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    return kb([Btn(text="🎯 В соперника", callback_data=f"g:opp:{g.id}"),
               Btn(text="🫵 В себя", callback_data=f"g:self:{g.id}")],
              spin_row,
              [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])


def is_gone(e):
    s = str(e).lower()
    return "message to edit not found" in s or "message_id_invalid" in s or "message not found" in s


async def redraw(g: Game):
    for _ in range(4):
        text = game_text(g)
        try:
            await bot.edit_message_text(text, chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))
            g.shown = text
            return
        except TelegramRetryAfter as e:
            await asyncio.sleep(min(e.retry_after, 10) + 0.2)
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                g.shown = text
            elif is_gone(e) and g.state != "done":
                bg(void_game(g))
            else:
                logging.error("Не удалось обновить игру: %s", e)
            return
        except (TelegramNetworkError, asyncio.TimeoutError):
            await asyncio.sleep(1)
        except Exception as e:
            logging.error("Не удалось обновить игру: %s", e)
            return


def clear_nudges(g: Game):
    for mid in g.nudges:
        bg(_del(g.chat, mid, 0))
    g.nudges = []


def release(g: Game):
    clear_nudges(g)
    GAMES_LIVE.pop(g.id, None)
    for u in (g.a, g.b):
        if u and BUSY.get(u) == g.id:
            BUSY.pop(u, None)


def drop_dice(g: Game, delay=0):
    for mid in g.dice_msgs:
        bg(_del(g.chat, mid, delay))
    g.dice_msgs = []


async def freeze(uid, n):
    if n <= 0:
        return True
    async with store.tx(("u", uid)) as t:
        if t.r(("u", uid))["coins"] < n:
            return False
        u = t.w(("u", uid))
        u["coins"] -= n
        u["frozen"] += n
    return True


async def unfreeze(uids, n):
    if n <= 0 or not uids:
        return
    async with store.tx(*[("u", x) for x in uids]) as t:
        for x in uids:
            u = t.w(("u", x))
            u["coins"] += n
            u["frozen"] = max(0, u["frozen"] - n)


async def close_simple(g: Game, text, ttl=None, gone=False):
    ttl = CANCEL_TTL if ttl is None else ttl
    holders = [g.a] if g.state == "wait" or not g.b else [g.a, g.b]
    g.state = "done"
    g.ver += 1
    release(g)
    drop_dice(g)
    await unfreeze(holders, g.stake)
    if gone:
        return
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(f"{g.title()}\n{DIV}\n{text}", chat_id=g.chat, message_id=g.msg)
    schedule(g.chat, g.msg, ttl, [g.cmd])


def arm(g: Game):
    g.ver += 1
    clear_nudges(g)
    bg(_timeout(g, g.ver, CHALLENGE_TIMEOUT if g.state == "wait" else TURN_TIMEOUT))
    if g.state == "wait" and not g.b:
        bg(_offer(g, g.ver))
    if g.state == "fight" and g.kind != "dice":
        if g.solo and g.turn == BOT_ID:
            bg(bot_turn(g, g.ver))
        else:
            bg(_alert(g, g.ver, TURN_TIMEOUT - 60, NUDGE_1, (45, NUDGE_2)))


NUDGE_1 = [
    "⏳ {m}, у тебя идёт игра — на ход осталась <b>минута</b>.",
    "👀 {m}, соперник ждёт твоего хода. Осталась <b>минута</b>!",
    "🕰 {m}, напоминание: игра в разгаре, на ход осталась <b>минута</b>.",
    "🎯 {m}, твой выход! До технического поражения <b>минута</b>.",
]
NUDGE_2 = [
    "🚨 {m}, время поджимает: <b>15 секунд</b> — и засчитается поражение!",
    "⏰ {m}, до технического поражения <b>15 секунд</b>. Жми кнопку!",
    "🔥 {m}, последний шанс: <b>15 секунд</b> на ход!",
]


async def nudge(g: Game, texts, ver):
    if g.ver != ver or g.state != "fight":
        return
    text = random.choice(texts).format(m=g.m(g.turn))
    try:
        s = await bot.send_message(g.chat, text,
                                   message_thread_id=g.thread,
                                   reply_parameters=ReplyParameters(message_id=g.msg,
                                                                    allow_sending_without_reply=True))
    except Exception as e:
        logging.error("Не удалось отправить напоминание: %s", e)
        return
    if g.ver == ver and g.state == "fight" and g.id in GAMES_LIVE:
        g.nudges.append(s.message_id)
    else:
        bg(_del(g.chat, s.message_id, 0))


async def _offer(g: Game, ver):
    await asyncio.sleep(OFFER_AT)
    if g.ver != ver or g.id not in GAMES_LIVE or g.state != "wait" or g.b:
        return
    try:
        s = await bot.send_message(
            g.chat, random.choice(OFFER).format(m=mention(g.a, g.an)) +
            "\n<i>Тренировка: без ставки, рейтинга и статистики.</i>",
            message_thread_id=g.thread, reply_markup=kb([Btn(text="🤖 Сыграть с ботом", callback_data=f"g:bot:{g.id}")]),
            reply_parameters=ReplyParameters(message_id=g.msg, allow_sending_without_reply=True))
    except Exception as e:
        logging.error("Не удалось предложить игру с ботом: %s", e)
        return
    if g.ver == ver and g.state == "wait" and g.id in GAMES_LIVE:
        g.nudges.append(s.message_id)
    else:
        bg(_del(g.chat, s.message_id, 0))


async def _alert(g: Game, ver, delay, texts, nxt=None):
    await asyncio.sleep(delay)
    if g.ver != ver or g.id not in GAMES_LIVE or g.state != "fight":
        return
    await nudge(g, texts, ver)
    if nxt and g.ver == ver:
        bg(_alert(g, ver, *nxt))


async def _timeout(g: Game, ver, sec):
    await asyncio.sleep(sec)
    async with g.lock:
        if g.ver != ver or g.id not in GAMES_LIVE:
            return
        if g.state == "wait":
            await close_simple(g, "⌛ Никто не принял вызов.")
        elif g.state == "fight" and g.kind != "dice":
            u = g.turn
            await finish(g, g.other(u), u, f"⌛ {g.m(u)} не успевает сходить — техническое поражение.")


def elo(wr, lr):
    return max(1, round(ELO_K * (1 - 1 / (1 + 10 ** ((lr - wr) / 40)))))


def add_hist(lst, entry, limit):
    if any(e.get("id") == entry["id"] for e in lst[-5:]):
        return
    lst.append(entry)
    if len(lst) > limit:
        del lst[:-limit]


def delta_text(dc, dg, sign):
    s = f"{sign}{dc} ⭐"
    return s if dc == dg else f"{s} · 🌍 {sign}{dg}"


async def finish_solo(g: Game, w, l, why):
    g.state = "done"
    g.ver += 1
    g.log.append(why)
    g.result = [f"🏆 <b>Победа:</b> {g.m(w)}", f"💀 <b>Поражение:</b> {g.m(l)}",
                "<i>Тренировка: рейтинг и статистика не меняются</i>"]
    release(g)
    drop_dice(g, 2)
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def finish(g: Game, w, l, why):
    if g.solo:
        return await finish_solo(g, w, l, why)
    g.state = "done"
    g.ver += 1
    g.log.append(why)
    LAST_LOSS[l] = time.time()
    wcol, lcol = STAT_COLS[g.kind]
    pot = g.stake * 2
    keys = [("u", w), ("u", l), ("gu", g.chat, w), ("gu", g.chat, l), ("g", g.chat)]
    async with store.tx(*keys) as t:
        Wg, Lg = t.w(("u", w)), t.w(("u", l))
        Wc, Lc = t.w(("gu", g.chat, w)), t.w(("gu", g.chat, l))
        gain_g, gain_c = elo(Wg["rating"], Lg["rating"]), elo(Wc["rating"], Lc["rating"])
        loss_g = min(Lg["rating"], max(1, round(gain_g * LOSS_RATIO)))
        loss_c = min(Lc["rating"], max(1, round(gain_c * LOSS_RATIO)))
        Wg["rating"] += gain_g
        Lg["rating"] -= loss_g
        Wc["rating"] += gain_c
        Lc["rating"] -= loss_c
        st = Wg["streak"] + 1
        Wg["streak"] = st
        Wg["best_streak"] = max(Wg["best_streak"], st)
        Lg["streak"] = 0
        bonus = min(STREAK_BONUS_CAP, 50 * st) if st % 3 == 0 else 0
        for x in (Wg, Lg):
            x["frozen"] = max(0, x["frozen"] - g.stake)
        Wg["coins"] += pot + bonus
        for s_ in (Wg["stats"], Wc["stats"]):
            s_[wcol] += 1
            s_["won"] += g.stake
        for s_ in (Lg["stats"], Lc["stats"]):
            s_[lcol] += 1
            s_["lost"] += g.stake
        entry = {"id": secrets.token_hex(6), "t": time.time(), "k": g.kind, "c": g.chat, "w": w,
                 "a": g.a, "b": g.b, "s": g.stake,
                 "p": [[w, gain_c, gain_g, g.stake + bonus], [l, -loss_c, -loss_g, -g.stake]]}
        add_hist(Wg["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(Lg["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(t.w(("g", g.chat))["history"], entry, GROUP_HISTORY_MAX)
    money = f" · +{fmt(pot)} 💰" if pot else ""
    g.result = [f"🏆 <b>Победа:</b> {g.m(w)}", f"     {delta_text(gain_c, gain_g, '+')}{money}",
                f"💀 <b>Поражение:</b> {g.m(l)}",
                f"     {delta_text(loss_c, loss_g, '−')} · отдых {LOSS_CD} сек"]
    if bonus:
        g.result.append(f"🔥 Серия из {st} побед · +{fmt(bonus)} 💰")
    release(g)
    drop_dice(g, 2)
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def draw_now(g: Game, u):
    await end_draw(g, False)
    g.result = ["🤝 <b>Ничья</b>", f"{g.m(u)} объявляет ничью" + ("" if g.solo else " — ставки возвращены.")]
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def end_draw(g: Game, notify=True):
    if g.solo:
        g.state = "done"
        g.ver += 1
        release(g)
        drop_dice(g)
        return
    g.state = "done"
    g.ver += 1
    entry = {"id": secrets.token_hex(6), "t": time.time(), "k": g.kind, "c": g.chat, "w": 0,
             "a": g.a, "b": g.b, "s": g.stake, "p": [[g.a, 0, 0, 0], [g.b, 0, 0, 0]]}
    async with store.tx(("u", g.a), ("u", g.b), ("g", g.chat)) as t:
        for x in (g.a, g.b):
            u = t.w(("u", x))
            u["coins"] += g.stake
            u["frozen"] = max(0, u["frozen"] - g.stake)
            add_hist(u["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(t.w(("g", g.chat))["history"], entry, GROUP_HISTORY_MAX)
    release(g)
    drop_dice(g)
    if not notify:
        return
    with suppress(Exception):
        s = await bot.send_message(g.chat, f"{g.title()}\n{DIV}\n🤝 <b>Ничья</b>: сообщение с игрой удалено, "
                                           "ставки возвращены.", message_thread_id=g.thread)
        schedule(s.chat.id, s.message_id, CANCEL_TTL, [g.cmd])


async def void_game(g: Game):
    async with g.lock:
        if g.state == "done" or g.id not in GAMES_LIVE:
            return
        if g.state == "wait":
            await close_simple(g, "", gone=True)
        else:
            await end_draw(g)


async def watcher():
    while True:
        await asyncio.sleep(WATCH_EVERY)
        for g in list(GAMES_LIVE.values()):
            if g.state not in ("wait", "fight") or not g.msg:
                continue
            try:
                if g.state == "fight" and g.kind != "dice" and game_text(g) != g.shown:
                    async with g.lock:
                        await redraw(g)
                else:
                    await bot.edit_message_reply_markup(chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))
            except TelegramBadRequest as e:
                if is_gone(e):
                    bg(void_game(g))
            except Exception:
                pass
            await asyncio.sleep(0.3)


def loss_wait(uid):
    return LOSS_CD - (time.time() - LAST_LOSS.get(uid, 0))


async def dice_flow(g: Game):
    try:
        while True:
            vals, msgs = {}, []
            for u in (g.a, g.b):
                if g.state != "fight":
                    return
                s = await bot.send_dice(g.chat, emoji="🎲", message_thread_id=g.thread,
                                    reply_parameters=ReplyParameters(message_id=g.msg,
                                                                     allow_sending_without_reply=True))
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
        logging.error("Кубик сломался: %s", e)
        async with g.lock:
            if g.state == "fight":
                await close_simple(g, "⚠️ Telegram не дал бросить кубик. Игра отменена, ставки возвращены.")


def add_to_group_kb():
    if not BOT_USERNAME:
        return None
    return kb([Btn(text="➕ Добавить в группу", url=f"https://t.me/{BOT_USERNAME}?startgroup=true")])


BUSY_MARK = "__busy__"


class FakeCb:
    async def answer(self, *a, **k):
        pass


async def bot_turn(g: Game, ver):
    await asyncio.sleep(random.uniform(1.5, 3))
    async with g.lock:
        if g.ver != ver or g.state != "fight" or g.turn != BOT_ID:
            return
        c = FakeCb()
        if g.kind == "duel":
            if g.aim.get(BOT_ID, 0) < DUEL_MAX_AIM and random.random() < 0.4:
                return await on_duel(c, g, "aim", BOT_ID)
            return await on_duel(c, g, "shot", BOT_ID)
        if g.kind == "rr":
            left, can_spin = rr_left(g), g.spins.get(BOT_ID, 0) > 0
            if g.must_self:
                if left == 1:
                    return await on_rr(c, g, "spin" if can_spin else "self", BOT_ID)
                return await on_rr(c, g, "self", BOT_ID)
            if left == 1:
                return await on_rr(c, g, "spin" if can_spin else "opp", BOT_ID)
            if can_spin and random.random() < 0.25:
                return await on_rr(c, g, "spin", BOT_ID)
            return await on_rr(c, g, "opp", BOT_ID)


def solo_init(g: Game):
    g.turn = random.choice([g.a, g.b])
    if g.kind == "rr":
        rr_spin(g)
        g.spins = {g.a: RR_SPINS, g.b: RR_SPINS}
        g.log.append(f"🛢 Один патрон, {RR_CHAMBERS} гнёзд. Барабан раскручен.")
        g.log.append(f"🪙 Жребий: револьвер у {g.m(g.turn)}")
    elif g.kind == "dice":
        g.log.append("🎲 Бросаем по очереди, у кого больше — тот и победил")
    else:
        g.log.append(f"🪙 Жребий: первым стреляет {g.m(g.turn)}")


async def join_bot(c: CallbackQuery, g: Game, user):
    if user.id != g.a:
        return await c.answer(NOT_YOURS, show_alert=True)
    await unfreeze([g.a], g.stake)
    g.stake = 0
    g.b, g.bn, g.solo, g.state = BOT_ID, BOT_NAME, True, "fight"
    g.ra = g.rb = 0
    g.log = []
    solo_init(g)
    await c.answer("Играем!")
    if g.kind == "dice":
        g.ver += 1
        clear_nudges(g)
        await redraw(g)
        bg(dice_flow(g))
    else:
        arm(g)
        await redraw(g)


async def make_solo(chat_id, thread, user, kind, cmd_msg):
    if user.id in BUSY:
        return BUSY_MARK
    g = Game(id=next(SEQ), kind=kind, chat=chat_id, a=user.id, an=clean_name(user.full_name), b=BOT_ID,
             bn=BOT_NAME, stake=0, thread=thread, cmd=cmd_msg, solo=True, state="fight")
    solo_init(g)
    GAMES_LIVE[g.id] = g
    BUSY[user.id] = g.id
    try:
        s = await bot.send_message(chat_id, game_text(g), reply_markup=game_kb(g), message_thread_id=thread)
    except Exception as e:
        logging.error("Не удалось отправить игру: %s", e)
        release(g)
        return "не получилось начать игру, попробуй ещё раз."
    g.msg = s.message_id
    track(chat_id, g.msg)
    if kind == "dice":
        bg(dice_flow(g))
    else:
        arm(g)
    return None


async def make_game(chat_id, thread, user, kind, tid, tname, stake, cmd_msg):
    if tid == BOT_ID:
        return await make_solo(chat_id, thread, user, kind, cmd_msg)
    if user.id in BUSY:
        return BUSY_MARK
    BUSY[user.id] = -1
    try:
        if tid:
            if tid in BUSY:
                BUSY.pop(user.id, None)
                return "соперник сейчас в другой игре."
            t = await store.read(("u", tid))
            if t["coins"] < stake:
                BUSY.pop(user.id, None)
                return f"у {mention(tid, tname)} только {fmt(t['coins'])} 💰"
        if not await freeze(user.id, stake):
            BUSY.pop(user.id, None)
            p = await store.read(("u", user.id))
            return f"не хватает монет — у тебя {fmt(p['coins'])} 💰"
    except BaseException:
        BUSY.pop(user.id, None)
        raise
    g = Game(id=next(SEQ), kind=kind, chat=chat_id, a=user.id, an=clean_name(user.full_name), b=tid, bn=tname,
             stake=stake, thread=thread, cmd=cmd_msg)
    GAMES_LIVE[g.id] = g
    BUSY[user.id] = g.id
    try:
        s = await bot.send_message(chat_id, game_text(g), reply_markup=game_kb(g), message_thread_id=thread)
    except Exception as e:
        logging.error("Не удалось отправить вызов: %s", e)
        release(g)
        await unfreeze([user.id], stake)
        return "не получилось отправить вызов, попробуй ещё раз."
    g.msg = s.message_id
    track(chat_id, g.msg)
    arm(g)
    return None


PENDING: dict[str, dict] = {}


async def busy_prompt(m: Message, kind, tid, tname, stake):
    now = time.time()
    for k in [k for k, v in PENDING.items() if v["exp"] < now]:
        PENDING.pop(k, None)
    g = GAMES_LIVE.get(BUSY.get(m.from_user.id))
    token = secrets.token_urlsafe(6)
    PENDING[token] = {"uid": m.from_user.id, "chat": m.chat.id, "thread": th(m), "kind": kind, "tid": tid,
                      "tname": tname, "stake": stake, "cmd": m.message_id, "exp": now + PENDING_TTL}
    if g and g.state == "fight":
        text, label = "ты сейчас в игре. Можно сдаться и сразу предложить новую.", "🏳 Сдаться в текущей игре"
    else:
        text, label = "у тебя уже есть открытый вызов. Можно отменить его и сразу предложить новую игру.", \
            "✖️ Отменить текущую игру"
    await say(m, f"⚠️ {me(m.from_user)}, {text}", markup=kb([Btn(text=label, callback_data=f"n:{token}")]))


async def challenge(m: Message, args: list, kind: str, forced=None):
    solo_words = {"соло", "solo", "бот", "bot"}
    if BOT_USERNAME:
        solo_words.add("@" + BOT_USERNAME.lower())
    solo = any(a.lower() in solo_words for a in args)
    rp = m.reply_to_message
    if rp and rp.from_user and rp.from_user.id == BOT_ID:
        solo = True
    if is_private(m.chat) and not solo:
        return await say(m, f"🎮 <b>Игры с людьми работают только в группах</b>\n{DIV}\n"
                            "Добавь меня в чат с друзьями — или сыграй со мной: "
                            f"<code>{ {'duel': 'дуэль', 'rr': 'рулетка', 'dice': 'кубик'}[kind] } соло</code>",
                         markup=add_to_group_kb())
    u = m.from_user
    if solo:
        res = await make_game(m.chat.id, th(m), u, kind, BOT_ID, BOT_NAME, 0, m.message_id)
        if res == BUSY_MARK:
            return await busy_prompt(m, kind, BOT_ID, BOT_NAME, 0)
        if res:
            return await err(m, res)
        return
    if u.id not in BUSY and (w := loss_wait(u.id)) > 0:
        return await err(m, f"после поражения короткая пауза — ещё {int(w) + 1} сек.")
    tid = tname = None
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created:
        await ensure(rep.from_user, m.chat)
        tid, tname = rep.from_user.id, clean_name(rep.from_user.full_name)
    p = await store.read(("u", u.id))
    stake = 0
    qwords = []
    if forced:
        tid, tname = forced
    for a in args:
        if a.startswith("@"):
            uid = store.by_username(a[1:])
            if not uid:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            tid, tname = uid, (await store.read(("u", uid)))["name"]
        elif is_amount(a) and not stake:
            stake = parse_amount(a, p["coins"])
        else:
            qwords.append(a)
    if qwords and not tid:
        got = await resolve_user(m, kind, args, qwords)
        if not got:
            return
        tid, tname = got
    if tid == u.id:
        return await err(m, "сам с собой не получится.")
    res = await make_game(m.chat.id, th(m), u, kind, tid, tname, stake, m.message_id)
    if res == BUSY_MARK:
        return await busy_prompt(m, kind, tid, tname, stake)
    if res:
        return await err(m, res)


PICKS: dict[str, dict] = {}


def is_amount(tok):
    t = tok.lower()
    return t in ("все", "всё", "all", "вабанк", "ва-банк") or parse_amount(t, 0) is not None


async def resolve_user(m: Message, kind, args, words, exclude_self=True, strict=False):
    query = " ".join(words)
    pool = list((await store.group_ratings(m.chat.id)).keys()) if not is_private(m.chat) else list(store.gidx)
    cands = []
    for uid in pool:
        row = store.gidx.get(uid)
        if not row or is_junk_id(uid) or uid == BOT_ID or (exclude_self and uid == m.from_user.id):
            continue
        cands.append((uid, row.get("name") or "", row["names"][0] if row["names"] else ""))
    score, found = nick.search(query, cands)
    if not found:
        await err(m, f"не нашёл игрока «{esc(query)}». Он должен хотя бы раз написать в этом чате.")
        return None
    if len(found) == 1 and (score >= 80 or not strict):
        return found[0][0], found[0][1]
    for k in [k for k, v in PICKS.items() if v["exp"] < time.time()]:
        PICKS.pop(k, None)
    token = secrets.token_urlsafe(6)
    PICKS[token] = {"owner": m.from_user.id, "m": m, "kind": kind, "args": args, "found": found[:PICK_MAX],
                    "exp": time.time() + PICK_TTL}
    rows = []
    for i, (uid, name, un) in enumerate(found[:PICK_MAX]):
        label = f"{name} (@{un})" if un else name
        rows.append([Btn(text=label[:60], callback_data=f"pk:{token}:{i}")])
    rows.append([Btn(text="✖️ Отмена", callback_data=f"pk:{token}:no")])
    head = "Нашлось несколько игроков" if len(found) > 1 else "Ты имеешь в виду этого игрока?"
    await say(m, f"🔎 <b>{head}</b>\n{DIV}\nЗапрос: <b>{esc(query)}</b>\nВыбери, кого нужно 👇",
              ttl=PICK_TTL, markup=kb(*rows))
    return None


@r.callback_query(F.data.startswith("pk:"))
async def pick_cb(c: CallbackQuery):
    _, token, act = c.data.split(":")
    p = PICKS.get(token)
    if not p or p["exp"] < time.time():
        PICKS.pop(token, None)
        with suppress(Exception):
            await c.message.delete()
        return await c.answer("Выбор устарел, отправь команду ещё раз", show_alert=True)
    if c.from_user.id != p["owner"]:
        return await c.answer(NOT_YOURS, show_alert=True)
    PICKS.pop(token, None)
    unschedule(c.message.chat.id, c.message.message_id)
    with suppress(Exception):
        await c.message.delete()
    if act == "no":
        return await c.answer("Отменено")
    uid, name, _ = p["found"][int(act)]
    await c.answer()
    m, kind, args = p["m"], p["kind"], p["args"]
    forced = (uid, name)
    if kind in ("duel", "rr", "dice"):
        return await challenge(m, args, kind, forced)
    if kind == "give":
        return await give_cmd(m, args, forced)
    if kind == "prof":
        return await profile(m, args, forced)



@r.message(Cmd("дуэль", "duel", "дуель", "вызов", "дд"))
async def duel_cmd(m: Message, args: list):
    await challenge(m, args, "duel")


@r.message(Cmd("рулетка", "русская рулетка", "роковая рулетка", "русская", "револьвер", "барабан", "roulette", "rr", "рр"))
async def rr_cmd(m: Message, args: list):
    await challenge(m, args, "rr")


@r.message(Cmd("кубик", "кубики", "кубы", "кости", "dice", "куб", "кк"))
async def dice_cmd(m: Message, args: list):
    await challenge(m, args, "dice")


@r.callback_query(F.data.startswith("n:"))
async def pending_cb(c: CallbackQuery):
    token = c.data.split(":", 1)[1]
    p = PENDING.get(token)
    if not p or p["exp"] < time.time():
        PENDING.pop(token, None)
        return await c.answer("Предложение устарело, отправь команду ещё раз", show_alert=True)
    if c.from_user.id != p["uid"]:
        return await c.answer(NOT_YOURS, show_alert=True)
    PENDING.pop(token, None)
    uid = c.from_user.id
    g = GAMES_LIVE.get(BUSY.get(uid))
    if g:
        async with g.lock:
            if g.state == "wait":
                await close_simple(g, f"✖️ {esc(g.an)} отменяет вызов.")
            elif g.state == "fight":
                await finish(g, g.other(uid), uid, f"🏳 {g.m(uid)} сдаётся.")
    chat, mid = c.message.chat.id, c.message.message_id
    unschedule(chat, mid)
    with suppress(Exception):
        await c.message.delete()
    res = await make_game(p["chat"], p["thread"], c.from_user, p["kind"], p["tid"], p["tname"], p["stake"],
                          p["cmd"])
    if res:
        bg(_del(p["chat"], p["cmd"], 0))
        return await c.answer("Не получилось: " + re.sub(r"<[^>]+>", "", res if res != BUSY_MARK else "ты всё ещё в игре"),
                              show_alert=True)
    await c.answer("Готово!")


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
                now = time.monotonic()
                if now - g.flee.get(u, -99) > FLEE_CONFIRM:
                    g.flee[u] = now
                    return await c.answer("Чтобы сдаться, нажми кнопку ещё раз в течение 5 секунд.", show_alert=True)
                await c.answer("Сдача принята")
                return await finish(g, g.other(u), u, f"🏳 {g.m(u)} сдаётся.")
            if act == "draw":
                if g.kind != "duel" or g.rnd < DUEL_DRAW_AT:
                    return await c.answer()
                await c.answer("Ничья")
                return await draw_now(g, c.from_user.id)
            if c.from_user.id != g.turn:
                return await c.answer("Сейчас ход соперника", show_alert=True)
            if g.kind == "duel":
                return await on_duel(c, g, act, c.from_user.id)
            if g.kind == "rr":
                return await on_rr(c, g, act, c.from_user.id)
        else:
            return await c.answer("Игра уже закончилась")
    await c.answer()


async def on_wait(c: CallbackQuery, g: Game, act, user):
    u = user.id
    if act == "no":
        if u == g.a:
            await c.answer("Вызов отменён")
            return await close_simple(g, f"✖️ {esc(g.an)} отменяет вызов.")
        if u == g.b:
            await c.answer()
            return await close_simple(g, f"🐔 {g.m(g.b)} отказывается от вызова.")
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "bot":
        return await join_bot(c, g, user)
    if act != "acc":
        return await c.answer()
    if u == g.a:
        return await c.answer("Свой вызов принять нельзя", show_alert=True)
    if g.b and u != g.b:
        return await c.answer("Этот вызов не для тебя", show_alert=True)
    if u in BUSY:
        return await c.answer("Ты уже в другой игре", show_alert=True)
    BUSY[u] = g.id
    frozen = False
    try:
        if not await freeze(u, g.stake):
            BUSY.pop(u, None)
            return await c.answer(f"Для игры нужно {fmt(g.stake)} 💰", show_alert=True)
        frozen = True
        g.ra = (await store.read(("gu", g.chat, g.a)))["rating"]
        g.rb = (await store.read(("gu", g.chat, u)))["rating"]
    except BaseException:
        BUSY.pop(u, None)
        if frozen:
            await unfreeze([u], g.stake)
        raise
    g.b, g.bn = u, clean_name(user.full_name)
    g.turn = random.choice([g.a, g.b])
    g.state = "fight"
    if g.kind == "rr":
        rr_spin(g)
        g.spins = {g.a: RR_SPINS, g.b: RR_SPINS}
        g.log.append(f"🛢 Один патрон, {RR_CHAMBERS} гнёзд. Барабан раскручен.")
        g.log.append(f"🪙 Жребий: револьвер у {g.m(g.turn)}")
    elif g.kind == "dice":
        g.log.append("🎲 Бросаем по очереди, у кого больше — тот и победил")
        g.ver += 1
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
            await c.answer("Есть попадание!")
            return await finish(g, u, en, f"💥 {g.m(u)} попадает! ({p}%)")
        g.log.append("💨 " + random.choice(DUEL_MISS).format(g.m(u)))
        if g.rnd >= DUEL_LONG_AT:
            g.bonus[u] = g.bonus.get(u, 0) + 1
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
    await c.answer("Щёлк. Пронесло.")


def pair_line(label, local, glob, private):
    if private or local == glob:
        return f"{label}: {glob}"
    return f"{label}: {local} · 🌍 {glob}"


def wl(stats, w, l):
    return f"{stats[w]}–{stats[l]} ({winrate(stats[w], stats[l])})"


@r.message(Cmd("профиль", "проф", "стата", "profile", "me"))
async def profile(m: Message, args: list, forced=None):
    private = is_private(m.chat)
    rep = m.reply_to_message
    u = rep.from_user if (not private and rep and rep.from_user and not rep.from_user.is_bot
                          and not is_junk_id(rep.from_user.id) and not rep.forum_topic_created) else m.from_user
    uid, label = u.id, me(u)
    qwords = []
    if forced:
        uid, label = forced[0], mention(*forced)
    else:
        for a in args:
            if a.startswith("@"):
                tid = store.by_username(a[1:])
                if not tid:
                    return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
                uid = tid
                label = mention(tid, (await store.read(("u", tid)))["name"])
                qwords = []
                break
            qwords.append(a)
        if qwords and not (rep and rep.from_user):
            got = await resolve_user(m, "prof", args, qwords, exclude_self=False)
            if not got:
                return
            uid, label = got[0], mention(*got)
    if uid == u.id and u.id != m.from_user.id:
        await ensure(u, m.chat)
    pg = await store.read(("u", uid))
    pc = pg if private else await store.read(("gu", m.chat.id, uid))
    sg, sc = pg["stats"], pc["stats"]
    status = " · ⚔️ в игре" if uid in BUSY else ""
    frozen = f" · ❄️ {fmt(pg['frozen'])}" if pg["frozen"] else ""
    main_block = [pair_line("⭐ Рейтинг", f"<b>{pc['rating']}</b>", f"<b>{pg['rating']}</b>", private),
                  f"💰 Монеты: <b>{fmt(pg['coins'])}</b>{frozen}",
                  f"🔥 Серия побед: <b>{pg['streak']}</b> (рекорд {pg['best_streak']})"]
    stat_block = [pair_line(label, wl(sc, w, l), wl(sg, w, l), private)
                  for label, (w, l) in (("🎯 Дуэли", STAT_COLS["duel"]), ("🔫 Рулетка", STAT_COLS["rr"]),
                                        ("🎲 Кубик", STAT_COLS["dice"]))]
    stat_block.append(pair_line("📊 Ставки", f"+{fmt(sc['won'])} / −{fmt(sc['lost'])}",
                                f"+{fmt(sg['won'])} / −{fmt(sg['lost'])}", private))
    lines = [f"👤 <b>{label}</b>{status}", f"<b>{rank(pc['rating'])}</b>", DIV,
             "<blockquote>" + "\n".join(main_block) + "</blockquote>",
             "<blockquote>" + "\n".join(stat_block) + "</blockquote>",
             f"📅 В боте с <b>{fmt_dt(pg['created'])}</b> МСК ({age_text(pg['created'])})"]
    if not private:
        lines.append("<i>🌍 — по всем чатам</i>")
    await say(m, "\n".join(lines), markup=kb([close_btn(m.from_user.id)]))


async def top_text(chat_id, col, uid):
    if chat_id is None:
        rows = [(i, d[col]) for i, d in store.gidx.items()
                if (d["games"] if col == "rating" else d["games"] or d["eco"])]
    else:
        gr = await store.group_ratings(chat_id)
        if col == "rating":
            rows = [(i, v[0]) for i, v in gr.items() if v[1]]
        else:
            rows = [(i, store.gidx[i]["coins"]) for i, v in gr.items()
                    if i in store.gidx and (v[1] or store.gidx[i]["eco"])]
    rows.sort(key=lambda x: (-x[1], x[0]))
    where = "🌍 ГЛОБАЛЬНЫЙ ТОП" if chat_id is None else "🏆 ТОП ЧАТА"
    what = "по рейтингу ⭐" if col == "rating" else "по монетам 💰"
    med = ["🥇", "🥈", "🥉"]
    body = []
    for n, (i, v) in enumerate(rows[:TOP_SIZE]):
        row = await store.read(("u", i))
        pos = med[n] if n < 3 else f"<code>{n + 1:>2}.</code>"
        body.append(f"{pos} {public_name(row)} — <b>{fmt(v)}</b>")
    if not rows:
        body.append("<i>пока пусто — сыграй первую игру</i>")
    place = next((n + 1 for n, (i, _) in enumerate(rows) if i == uid), None)
    foot = f"📍 Ты на <b>{place}</b> месте из {len(rows)}" if place else \
        "📍 Тебя пока нет в этом топе — сыграй хотя бы одну игру"
    return f"<b>{where}</b>\n{what}\n{DIV}\n<blockquote>" + "\n".join(body) + f"</blockquote>\n{foot}"


def top_kb(col, owner):
    return kb([Btn(text=("● " if col == "rating" else "") + "⭐ Рейтинг", callback_data=f"top:rating:{owner}"),
               Btn(text=("● " if col == "coins" else "") + "💰 Монеты", callback_data=f"top:coins:{owner}")],
              [close_btn(owner)])


@r.message(Cmd("топ", "top", "рейтинг"))
async def top(m: Message, args: list):
    col = "coins" if args and args[0].lower() in ("богачей", "денег", "монет", "деньги", "coins") else "rating"
    chat_id = None if is_private(m.chat) else m.chat.id
    await say(m, await top_text(chat_id, col, m.from_user.id), markup=top_kb(col, m.from_user.id))


@r.callback_query(F.data.startswith("top:"))
async def top_cb(c: CallbackQuery):
    _, col, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    chat_id = None if is_private(c.message.chat) else c.message.chat.id
    with suppress(TelegramBadRequest):
        await c.message.edit_text(await top_text(chat_id, col, c.from_user.id), reply_markup=top_kb(col, owner))
    await c.answer()


@r.callback_query(F.data.startswith("x:"))
async def close_cb(c: CallbackQuery):
    if c.from_user.id != int(c.data.split(":")[1]):
        return await c.answer(NOT_YOURS, show_alert=True)
    chat, mid = c.message.chat.id, c.message.message_id
    for x in unschedule(chat, mid):
        bg(_del(chat, x, 0))
    with suppress(TelegramBadRequest):
        await c.message.delete()
    await c.answer()


@r.message(Cmd("бонус", "bonus", "daily", "ежедневка"))
async def daily(m: Message, args: list):
    uid = m.from_user.id
    amt = random.randint(250, 500)
    async with store.tx(("u", uid)) as t:
        wait = DAILY_CD - (time.time() - t.r(("u", uid))["last_daily"])
        if wait <= 0:
            p = t.w(("u", uid))
            p["coins"] += amt
            p["last_daily"] = time.time()
    if wait > 0:
        return await err(m, f"до следующего бонуса — {left(wait)}.")
    await say(m, f"🎁 {me(m.from_user)} · ежедневный бонус · <b>+{amt}</b> 💰")


TRANSFERS: dict[str, dict] = {}


def today_msk():
    return datetime.now(MSK).strftime("%Y%m%d")


def xfer_plan(S, amt, recv_pays):
    sent = S["x_sum"] if S["x_day"] == today_msk() else 0
    excess = max(0, amt - max(0, TX_FREE_DAY - sent))
    fee = max(1, round(excess * TX_FEE / 100)) if excess else 0
    if recv_pays:
        return fee, amt - fee, amt
    return fee, amt, amt + fee


def xfer_all(S, bal, recv_pays):
    sent = S["x_sum"] if S["x_day"] == today_msk() else 0
    free = max(0, TX_FREE_DAY - sent)
    amt = bal if recv_pays or bal <= free else free + int((bal - free) / (1 + TX_FEE / 100))
    while amt > 0 and xfer_plan(S, amt, recv_pays)[2] > bal:
        amt -= 1
    return amt


def xfer_cd(S, tid):
    return TX_CD - (time.time() - S["x_to"].get(str(tid), 0))


def xfer_text(p, S, stage=0):
    fee, get, pay = xfer_plan(S, p["amt"], p["recv"])
    box = f"Кому: {mention(p['to'], p['toname'])}\nПолучит: <b>{fmt(get)}</b> 💰"
    if fee:
        who = "получателя" if p["recv"] else "тебя"
        box += f"\nКомиссия {TX_FEE}% сверх {fmt(TX_FREE_DAY)} в сутки: <b>{fmt(fee)}</b> (с {who})"
    box += f"\nС тебя спишется: <b>{fmt(pay)}</b> 💰"
    lines = [f"💸 <b>ПЕРЕВОД</b>\n{DIV}", f"<blockquote>{box}</blockquote>"]
    if stage:
        lines.append("⚠️ <b>Крупный перевод.</b> Нажми ещё раз, чтобы отправить.")
    return "\n".join(lines)


def xfer_kb(token, p, final):
    return kb([Btn(text="✅ Отправить" if final else "✅ Подтвердить", callback_data=f"tx:{token}:ok")],
              [Btn(text="💳 Комиссия: на получателе" if p["recv"] else "💳 Комиссия: на мне",
                   callback_data=f"tx:{token}:fee")],
              [Btn(text="✖️ Отмена", callback_data=f"tx:{token}:no")])


async def do_transfer(sid, tid, amt, recv):
    async with store.tx(("u", sid), ("u", tid)) as t:
        S = t.r(("u", sid))
        fee, get, pay = xfer_plan(S, amt, recv)
        if S["coins"] < pay:
            return None, f"не хватает монет — нужно {fmt(pay)} 💰, у тебя {fmt(S['coins'])}"
        if (w := xfer_cd(S, tid)) > 0:
            return None, f"этому игроку можно переводить раз в {dur(TX_CD)} — ещё {int(w) + 1} сек."
        now = time.time()
        S = t.w(("u", sid))
        sent = S["x_sum"] if S["x_day"] == today_msk() else 0
        S["coins"] -= pay
        S["x_day"], S["x_sum"] = today_msk(), sent + amt
        to = {k: v for k, v in S["x_to"].items() if now - v < TX_CD}
        to[str(tid)] = now
        S["x_to"] = to
        t.w(("u", tid))["coins"] += get
    return (fee, get, pay), None


@r.message(Cmd("передать", "скинуть", "отправить", "перевести", "перевод", "give", "pay"))
async def give_cmd(m: Message, args: list, forced=None):
    sid = m.from_user.id
    tid = tname = None
    rep_ = m.reply_to_message
    if rep_ and rep_.from_user and not is_private(m.chat) and not rep_.forum_topic_created:
        if rep_.from_user.id == BOT_ID or rep_.from_user.is_bot:
            return await err(m, "боты монеты не принимают.")
        await ensure(rep_.from_user, m.chat)
        tid, tname = rep_.from_user.id, clean_name(rep_.from_user.full_name)
    p = await store.read(("u", sid))
    amt = None
    all_in = False
    recv = p["fee_recv"]
    qwords = []
    if forced:
        tid, tname = forced
    for a in args:
        if a.startswith("@"):
            uid = store.by_username(a[1:])
            if not uid:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            tid, tname = uid, (await store.read(("u", uid)))["name"]
        elif amt is None and is_amount(a):
            amt = parse_amount(a, p["coins"])
            all_in = a.lower() in ("все", "всё", "all", "вабанк", "ва-банк")
        else:
            qwords.append(a)
    if qwords and not tid:
        got = await resolve_user(m, "give", args, qwords, strict=True)
        if not got:
            return
        tid, tname = got
    if all_in and amt:
        amt = xfer_all(p, p["coins"], recv)
    if amt is None or amt <= 0 or not tid:
        return await err(m, "формат: <code>передать 500</code> ответом на сообщение "
                            "или <code>скинуть @ник 500</code>")
    if tid == sid:
        return await err(m, "самому себе переводить нечего.")
    if is_junk_id(tid):
        return await err(m, "этому получателю перевести нельзя.")
    if (pay := xfer_plan(p, amt, recv)[2]) > p["coins"]:
        return await err(m, f"не хватает монет — нужно {fmt(pay)} 💰, у тебя {fmt(p['coins'])}")
    if (w := xfer_cd(p, tid)) > 0:
        return await err(m, f"этому игроку можно переводить раз в {dur(TX_CD)} — ещё {int(w) + 1} сек.")
    if amt <= TX_CONFIRM:
        res, e = await do_transfer(sid, tid, amt, recv)
        if e:
            return await err(m, e)
        fee, get, pay = res
        extra = f" · комиссия {fmt(fee)}" if fee else ""
        return await say(m, f"💸 {me(m.from_user)} → {mention(tid, tname)} · <b>{fmt(get)}</b> 💰{extra}")
    for k in [k for k, v in TRANSFERS.items() if v["exp"] < time.time()]:
        TRANSFERS.pop(k, None)
    token = secrets.token_urlsafe(6)
    need = 2 if amt > TX_CONFIRM2 else 1
    pr = {"from": sid, "to": tid, "toname": tname, "amt": amt, "need": need, "stage": 0, "recv": recv,
          "all": all_in, "exp": time.time() + TX_TTL}
    TRANSFERS[token] = pr
    await say(m, xfer_text(pr, p), markup=xfer_kb(token, pr, False), ttl=TX_TTL)


@r.callback_query(F.data.startswith("tx:"))
async def give_cb(c: CallbackQuery):
    _, token, act = c.data.split(":")
    pr = TRANSFERS.get(token)
    if not pr or pr["exp"] < time.time():
        TRANSFERS.pop(token, None)
        with suppress(Exception):
            await c.message.delete()
        return await c.answer("Перевод устарел, отправь команду ещё раз", show_alert=True)
    if c.from_user.id != pr["from"]:
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "no":
        TRANSFERS.pop(token, None)
        unschedule(c.message.chat.id, c.message.message_id)
        with suppress(Exception):
            await c.message.delete()
        return await c.answer("Отменено")
    S = await store.read(("u", pr["from"]))
    if act == "fee":
        pr["recv"] = not pr["recv"]
        pr["exp"] = time.time() + TX_TTL
        if pr["all"]:
            pr["amt"] = xfer_all(S, S["coins"], pr["recv"])
        with suppress(TelegramBadRequest):
            await c.message.edit_text(xfer_text(pr, S, pr["stage"]), reply_markup=xfer_kb(token, pr, pr["stage"] > 0))
        return await c.answer("Комиссия на получателе" if pr["recv"] else "Комиссия на тебе")
    pr["stage"] += 1
    if pr["stage"] < pr["need"]:
        pr["exp"] = time.time() + TX_TTL
        with suppress(TelegramBadRequest):
            await c.message.edit_text(xfer_text(pr, S, 1), reply_markup=xfer_kb(token, pr, True))
        return await c.answer("Подтверди ещё раз")
    TRANSFERS.pop(token, None)
    res, e = await do_transfer(pr["from"], pr["to"], pr["amt"], pr["recv"])
    if e:
        with suppress(TelegramBadRequest):
            await c.message.edit_text(f"⚠️ {mention(pr['from'], c.from_user.full_name)}, {e}")
        return await c.answer("Не получилось", show_alert=True)
    fee, get, pay = res
    extra = f" · комиссия {fmt(fee)}" if fee else ""
    with suppress(TelegramBadRequest):
        await c.message.edit_text(f"💸 {me(c.from_user)} → {mention(pr['to'], pr['toname'])} · "
                                  f"<b>{fmt(get)}</b> 💰{extra}")
    schedule(c.message.chat.id, c.message.message_id, INFO_TTL)
    await c.answer("Готово!")



@r.message(Cmd("работа", "работать", "work"))
async def work(m: Message, args: list):
    uid = m.from_user.id
    job, lo, hi = random.choice(JOBS)
    amt = random.randint(lo, hi)
    mult = 1.0
    async with store.tx(("u", uid)) as t:
        last = t.r(("u", uid))["last_work"]
        wait = WORK_CD - (time.time() - last)
        if wait <= 0:
            if last:
                mult = work_mult(time.time() - last)
            amt = round(amt * mult)
            p = t.w(("u", uid))
            p["coins"] += amt
            p["last_work"] = time.time()
    if wait > 0:
        return await err(m, f"до следующей работы — {left(wait)}.")
    bonus = f" · ×{mult:.1f}".replace(".", ",") if mult >= 1.05 else ""
    await say(m, f"🛠 {me(m.from_user)} · {job} · <b>+{amt}</b> 💰{bonus}")


def onoff(v):
    return "✅ вкл" if v else "❌ выкл"


def settings_text(row):
    return (f"⚙️ <b>НАСТРОЙКИ</b>\n{DIV}\n"
            f"Так тебя видят в топах и истории:\n{public_name(row)}\n{DIV}\n"
            f"🔗 Ссылка на профиль: {onoff(not row['hide_link'])}\n"
            f"🕶 Анонимность: {onoff(row['anon'])}\n"
            f"💸 Комиссия перевода: {'на получателе' if row['fee_recv'] else 'на мне'}\n\n"
            f"<i>Анонимность заменяет ник на «{ANON}» без ссылки.</i>")


def settings_kb(row, owner):
    return kb([Btn(text=("🔗 Убрать ссылку" if not row["hide_link"] else "🔗 Вернуть ссылку"),
                   callback_data=f"s:link:{owner}")],
              [Btn(text=("🕶 Скрыть ник" if not row["anon"] else "🕶 Показать ник"),
                   callback_data=f"s:anon:{owner}")],
              [Btn(text=("💸 Комиссия: на получателе" if row["fee_recv"] else "💸 Комиссия: на мне"),
                   callback_data=f"s:fee:{owner}")],
              [close_btn(owner)])


async def open_settings(m: Message):
    if not is_private(m.chat):
        markup = kb([Btn(text="⚙️ Открыть в личке", url=f"https://t.me/{BOT_USERNAME}?start=settings")]) \
            if BOT_USERNAME else None
        return await err(m, "настройки открываются в личке со мной.", markup=markup)
    row = await store.read(("u", m.from_user.id))
    await say(m, settings_text(row), markup=settings_kb(row, m.from_user.id))


@r.message(Cmd("настройки", "settings", "приватность"))
async def settings_cmd(m: Message, args: list):
    await open_settings(m)


@r.callback_query(F.data.startswith("s:"))
async def settings_cb(c: CallbackQuery):
    _, what, owner = c.data.split(":")
    uid = c.from_user.id
    if uid != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    async with store.tx(("u", uid)) as t:
        if what == "link":
            p = t.w(("u", uid))
            p["hide_link"] = not p["hide_link"]
        elif what == "anon":
            p = t.w(("u", uid))
            p["anon"] = not p["anon"]
        elif what == "fee":
            p = t.w(("u", uid))
            p["fee_recv"] = not p["fee_recv"]
        row = dict(t.r(("u", uid)))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(settings_text(row), reply_markup=settings_kb(row, owner))
    await c.answer("Сохранено" if what in ("link", "anon", "fee") else None)


AWAIT: dict[tuple, dict] = {}


def hist_entry(e, rows, viewer, scope):
    _, _, title = GAMES.get(e["k"], ("🎮", "", e["k"]))
    emoji = GAMES.get(e["k"], ("🎮",))[0]
    col = 2 if scope == "u" else 1

    def who(i):
        if scope == "u" and i == viewer:
            return "<b>Ты</b>"
        return public_name(rows.get(i) or {"id": i, "name": "?"})

    head = f"{emoji} <b>{title}</b> · {fmt_dt(e['t'])} МСК"
    lines = [head]
    if not e.get("w"):
        lines.append(f"🤝 {who(e['a'])} и {who(e['b'])} · ничья" + (" · ставки возвращены" if e.get("s") else ""))
    else:
        for icon, p in zip(("🏆", "💀"), e["p"]):
            line = f"{icon} {who(p[0])} · ⭐ {signed(p[col])}"
            if e.get("s") or p[3]:
                line += f" · 💰 {signed(p[3])}"
            lines.append(line)
    return "<blockquote>" + "\n".join(lines) + "</blockquote>"


async def hist_items(scope, uid, chat_id):
    if scope == "u":
        row = await store.read(("u", uid))
    else:
        row = await store.read(("g", chat_id))
    return row["history"][::-1]


async def hist_text(scope, uid, chat_id, page, note=""):
    items = await hist_items(scope, uid, chat_id)
    pages = max(1, -(-len(items) // PAGE_SIZE))
    page = min(max(1, page), pages)
    chunk = items[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    rows = {}
    for e in chunk:
        for p in e["p"]:
            if p[0] not in rows:
                rows[p[0]] = await store.read(("u", p[0]))
    head = "📜 <b>ИСТОРИЯ ИГР</b> · все чаты" if scope == "u" else \
        f"📜 <b>ИСТОРИЯ ЧАТА</b> · последние {GROUP_HISTORY_MAX}"
    body = "\n".join(hist_entry(e, rows, uid, scope) for e in chunk) if chunk else "<i>игр пока нет</i>"
    return f"{head}\n{DIV}\n{body}\n{DIV}\nСтраница {page} из {pages} · игр: {len(items)}{note}", page, pages


def hist_kb(scope, page, pages, owner):
    prev = Btn(text="◀️", callback_data=f"hi:{scope}:{max(1, page - 1)}:{owner}")
    nxt = Btn(text="▶️", callback_data=f"hi:{scope}:{min(pages, page + 1)}:{owner}")
    mid = Btn(text=f"🔎 {page}/{pages}", callback_data=f"hi:go:{scope}:{owner}")
    return kb([prev, mid, nxt], [close_btn(owner)])


@r.message(Cmd("история", "history", "hist"))
async def history_cmd(m: Message, args: list):
    scope = "u" if is_private(m.chat) else "g"
    text, page, pages = await hist_text(scope, m.from_user.id, m.chat.id, 1)
    await say(m, text, markup=hist_kb(scope, page, pages, m.from_user.id))


@r.callback_query(F.data.startswith("hi:"))
async def history_cb(c: CallbackQuery):
    parts = c.data.split(":")
    if parts[1] == "go":
        scope, owner = parts[2], int(parts[3])
        if c.from_user.id != owner:
            return await c.answer(NOT_YOURS, show_alert=True)
        AWAIT[(c.message.chat.id, owner)] = {"mid": c.message.message_id, "scope": scope,
                                             "exp": time.time() + INPUT_TTL}
        await c.answer("Жду номер страницы или дату", show_alert=False)
        text = (c.message.html_text or "") + \
            "\n\n✏️ <i>Отправь номер страницы или дату (дд.мм.гг, дд.мм.гггг или дд.мм)</i>"
        with suppress(TelegramBadRequest):
            await c.message.edit_text(text, reply_markup=c.message.reply_markup)
        return
    scope, page, owner = parts[1], int(parts[2]), int(parts[3])
    if c.from_user.id != owner:
        return await c.answer(NOT_YOURS, show_alert=True)
    AWAIT.pop((c.message.chat.id, owner), None)
    text, page, pages = await hist_text(scope, owner, c.message.chat.id, page)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=hist_kb(scope, page, pages, owner))
    await c.answer()


def parse_date(s):
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2}|\d{4}))?", s.strip())
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    today = datetime.now(MSK).date()
    try:
        if y:
            y = int(y) + (2000 if len(y) == 2 else 0)
            return datetime(y, mo, d).date()
        cand = datetime(today.year, mo, d).date()
        return cand if cand <= today else datetime(today.year - 1, mo, d).date()
    except ValueError:
        return None


HELP = {
    "main": f"""🎰 <b>ИГРОВОЙ КЛУБ</b>
{DIV}
⚔️ <b>Как сыграть</b>
<blockquote>Ответь на сообщение игрока:
<code>дуэль 100</code> · <code>рулетка 100</code> · <code>кубик 100</code>
100 — ставка. Без числа играете на рейтинг.</blockquote>
📋 <b>Команды</b>
<blockquote>👤 <code>профиль</code> · 🏆 <code>топ</code> · 📜 <code>история</code>
🎁 <code>бонус</code> — раз в сутки
🛠 <code>работа</code> — раз в 3 часа
💸 <code>передать 500</code> ответом или <code>скинуть @ник 500</code></blockquote>
<i>Правила каждой игры — кнопками ниже 👇</i>""",
    "pm": f"""🎰 <b>ИГРОВОЙ КЛУБ</b>
{DIV}
Играть можно только <b>в группах</b> — добавь меня в чат с друзьями.

📋 <b>Здесь, в личке</b>
<blockquote>👤 <code>профиль</code> — статистика по всем чатам
🌍 <code>топ</code> — глобальный топ
📜 <code>история</code> — твои игры во всех чатах
🎁 <code>бонус</code> · 🛠 <code>работа</code>
⚙️ <code>настройки</code> — как тебя видят в топах</blockquote>""",
    "duel": f"""🎯 <b>ДУЭЛЬ</b>
{DIV}
<blockquote><code>дуэль 100</code> — ответом на сообщение
<code>дуэль @ник 100</code> — по нику
<code>дуэль 100</code> без ответа — открытый вызов
<code>дуэль</code> без суммы — только на рейтинг</blockquote>
📖 <b>Правила</b>
<blockquote>Стреляете по очереди. Шанс попасть — <b>{DUEL_CHANCE}%</b>, и он не растёт.
🔭 <b>Прицелиться</b> — +{DUEL_AIM}% к следующему выстрелу (до {DUEL_MAX_AIM} раз), но ход уходит сопернику.
Первый выстрел — навскидку, <b>{DUEL_FIRST_SHOT}%</b>: так очерёдность не даёт преимущества.</blockquote>
❄️ <i>Ставка замораживается при вызове и возвращается, если игра не состоялась.</i>""",
    "rr": f"""🔫 <b>РУССКАЯ РУЛЕТКА</b>
{DIV}
<blockquote><code>рулетка 100</code> — так же, как дуэль</blockquote>
📖 <b>Правила</b>
<blockquote>В барабане <b>{RR_CHAMBERS}</b> гнёзд и <b>один</b> патрон. Каждый щелчок приближает его.
🎯 <b>В соперника</b> — если щёлк, следующим нажатием стреляешь в себя
🫵 <b>В себя</b> — один выстрел, потом револьвер у соперника
🔄 <b>Крутануть</b> — перемешать барабан (по {RR_SPINS} разу на игру)</blockquote>
<i>○ — уже щёлкнуло, ● — ещё неизвестно.</i>""",
    "dice": f"""🎲 <b>КУБИК</b>
{DIV}
<blockquote><code>кубик 100</code> — так же, как дуэль</blockquote>
📖 <b>Правила</b>
<blockquote>Бот бросает кубик за каждого по очереди — у кого больше, тот забирает банк.
Ничья — кубики удаляются и бросаются заново.</blockquote>
{DICE_FAIR}""",
    "eco": f"""💰 <b>МОНЕТЫ И РЕЙТИНГ</b>
{DIV}
<blockquote>🎁 <code>бонус</code> — 250–500 💰 раз в сутки
🛠 <code>работа</code> — 30–200 💰 раз в 3 часа (чем дольше ждёшь, тем больше, до ×5)</blockquote>
📖 <b>Правила</b>
<blockquote>Монеты общие для всех чатов. Рейтинг свой в каждом чате, плюс общий 🌍.
Победитель забирает банк и ⭐, проигравший теряет меньше.
Каждые 3 победы подряд — бонус до {STREAK_BONUS_CAP} 💰.
Нет хода за <b>{dur(TURN_TIMEOUT)}</b> — поражение. После поражения <b>{LOSS_CD} сек</b> нельзя предлагать игры.
Удалили сообщение с игрой — ничья.</blockquote>
<i>Суммы: 500, 2к, всё. Топ и история в группе — по чату, глобальный топ — в личке.</i>""",
}


def help_kb(sec, owner, private):
    def b(key, text):
        return Btn(text=("● " if sec == key else "") + text, callback_data=f"h:{key}:{owner}")
    home = "pm" if private else "main"
    rows = [[b("duel", "🎯 Дуэль"), b("rr", "🔫 Рулетка"), b("dice", "🎲 Кубик")],
            [b("eco", "💰 Монеты"), b(home, "🏠 Меню")]]
    if private:
        rows.append([Btn(text="⚙️ Настройки", callback_data=f"s:open:{owner}")])
        if BOT_USERNAME:
            rows.append([Btn(text="➕ Добавить в группу", url=f"https://t.me/{BOT_USERNAME}?startgroup=true")])
    rows.append([close_btn(owner)])
    return kb(*rows)


@r.message(Cmd("помощь", "help", "start", "команды", "меню", "игра"))
async def help_cmd(m: Message, args: list):
    private = is_private(m.chat)
    if private and args and args[0] == "settings":
        return await open_settings(m)
    sec = "pm" if private else "main"
    await say(m, HELP[sec], markup=help_kb(sec, m.from_user.id, private))


@r.callback_query(F.data.startswith("h:"))
async def help_cb(c: CallbackQuery):
    _, sec, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    private = is_private(c.message.chat)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(HELP.get(sec, HELP["main"]), reply_markup=help_kb(sec, owner, private))
    await c.answer()


@r.message(F.text)
async def free_text(m: Message):
    key = (m.chat.id, m.from_user.id)
    a = AWAIT.get(key)
    if not a:
        return
    if a["exp"] < time.time():
        AWAIT.pop(key, None)
        return
    if is_cmd(m.text):
        AWAIT.pop(key, None)
        return
    items = await hist_items(a["scope"], m.from_user.id, m.chat.id)
    pages = max(1, -(-len(items) // PAGE_SIZE))
    txt = m.text.strip()
    page, note = None, ""
    if txt.isdigit():
        page = int(txt)
        if not 1 <= page <= pages:
            return await err(m, f"такой страницы нет — всего {pages}.")
    else:
        day = parse_date(txt)
        if not day:
            return await err(m, "не понял. Пример: <code>3</code> или <code>25.11.26</code>")
        idx = next((i for i, e in enumerate(items) if datetime.fromtimestamp(e["t"], MSK).date() == day), None)
        if idx is None:
            return await err(m, f"за {day.strftime('%d.%m.%Y')} игр нет.")
        page = idx // PAGE_SIZE + 1
        note = f"\n📅 {day.strftime('%d.%m.%Y')}"
    AWAIT.pop(key, None)
    text, page, pages = await hist_text(a["scope"], m.from_user.id, m.chat.id, page, note)
    with suppress(Exception):
        await bot.edit_message_text(text, chat_id=m.chat.id, message_id=a["mid"],
                                    reply_markup=hist_kb(a["scope"], page, pages, m.from_user.id))
    if not is_private(m.chat):
        bg(_del(m.chat.id, m.message_id, 0))


async def cancel_all(text):
    for g in list(GAMES_LIVE.values()):
        async with g.lock:
            if g.state != "done":
                await close_simple(g, text)


async def set_name(name, timeout=10):
    try:
        await asyncio.wait_for(bot.set_my_name(name=name), timeout)
    except Exception as e:
        logging.error("Не удалось сменить имя бота: %s", e)


async def shutdown():
    with suppress(Exception):
        await asyncio.wait_for(cancel_all("🛑 Бот выключен, игра отменена, ставки возвращены."), 20)
    if bot:
        await set_name(BOT_NAME_OFF)
    for t in list(_tasks):
        t.cancel()
    if bot:
        with suppress(Exception):
            await bot.session.close()


async def main():
    global bot, BOT_USERNAME, BOT_ID
    logging.basicConfig(level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s")
    if not TOKEN:
        raise SystemExit("Заполни token в .env")
    await store.startup()
    bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    dp = Dispatcher()
    dp.message.outer_middleware(Gate())
    dp.callback_query.outer_middleware(Gate())
    dp.include_router(r)
    try:
        _me = await bot.get_me()
        BOT_USERNAME = _me.username or ""
        BOT_ID = _me.id
        common = [
            BotCommand(command="profile", description="👤 Профиль"),
            BotCommand(command="top", description="🏆 Топ"),
            BotCommand(command="history", description="📜 История игр"),
            BotCommand(command="bonus", description="🎁 Ежедневный бонус"),
            BotCommand(command="work", description="🛠 Работа"),
            BotCommand(command="give", description="💸 Передать монеты"),
            BotCommand(command="help", description="📖 Меню и правила"),
        ]
        group = [
            BotCommand(command="duel", description="🎯 Дуэль (ответом, можно со ставкой)"),
            BotCommand(command="roulette", description="🔫 Русская рулетка"),
            BotCommand(command="dice", description="🎲 Кубик"),
            *common,
        ]
        private = [*common, BotCommand(command="settings", description="⚙️ Настройки топа")]
        for scope, cmds in ((BotCommandScopeAllGroupChats(), group), (BotCommandScopeAllPrivateChats(), private)):
            try:
                await bot.set_my_commands(cmds, scope=scope)
            except Exception as e:
                logging.error("Не удалось выставить меню команд (%s): %s", scope.type, e)
        with suppress(Exception):
            flags = {k: False for k, f in ChatAdministratorRights.model_fields.items() if f.is_required()}
            flags["can_delete_messages"] = True
            await bot.set_my_default_administrator_rights(ChatAdministratorRights(**flags))
        await set_name(BOT_NAME)
        await bot.delete_webhook(drop_pending_updates=True)
        bg(watcher())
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
