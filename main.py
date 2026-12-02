import asyncio
import glob
import html
import itertools
import json
import logging
import os
import random
import re
import secrets
import shutil
import sqlite3
import time
import unicodedata
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from aiogram import BaseMiddleware, Bot, Dispatcher, F, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Filter
from aiogram.types import (BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats,
                           CallbackQuery, ChatAdministratorRights, ChatMemberUpdated,
                           InlineKeyboardButton as Btn, InlineKeyboardMarkup, Message, ReplyParameters)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
OLD_GLOBAL_DIR = os.path.join(BASE_DIR, "global")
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
                "hide_link": False, "anon": False, "frozen": 0, "stats": new_stats(), "history": [],
                "legacy": None, "created": now}
    if kind == "gu":
        return {"v": 2, "gid": ids[0], "id": ids[1], "rating": START_RATING, "stats": new_stats(),
                "created": now}
    return {"v": 2, "id": ids[0], "title": "", "history": [], "created": now}


def _sc(x):
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        return max(0, round(x / 10))
    return x


def _scd(x):
    if not isinstance(x, (int, float)) or isinstance(x, bool) or x == 0:
        return x
    v = round(x / 10)
    return v if v else (1 if x > 0 else -1)


def upgrade_v2(data):
    d = dict(data)
    if "rating" in d:
        d["rating"] = _sc(d["rating"])
    leg = d.get("legacy")
    if isinstance(leg, dict) and "rating" in leg:
        d["legacy"] = {**leg, "rating": _sc(leg["rating"])}
    if isinstance(d.get("history"), list):
        hist = []
        for e in d["history"]:
            if isinstance(e, dict) and isinstance(e.get("p"), list):
                e = dict(e)
                e["p"] = [[p[0], _scd(p[1]), _scd(p[2]), *p[3:]] if isinstance(p, list) and len(p) >= 3 else p
                          for p in e["p"]]
            hist.append(e)
        d["history"] = hist
    return d


def rt(d):
    v = d.get("rating")
    return _sc(int(v)) if v is not None else START_RATING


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
    ver = data.get("v") if isinstance(data.get("v"), int) else 1
    if ver < 2:
        data = upgrade_v2(data)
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
        elif k == "unames":
            if isinstance(v, list):
                base[k] = [str(x) for x in v if x]
        elif k == "history":
            if isinstance(v, list):
                base[k] = [e for e in v if isinstance(e, dict) and "p" in e and "t" in e]
        elif k == "legacy":
            base[k] = v if isinstance(v, dict) else None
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
                              "games": games_of(obj["stats"]),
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
            old = isinstance(raw, dict) and (raw.get("v") if isinstance(raw.get("v"), int) else 1) < 2
            if obj["frozen"] > 0:
                obj["coins"] += obj["frozen"]
                obj["frozen"] = 0
                old = True
            if old:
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


def move_old_global():
    if not os.path.isdir(OLD_GLOBAL_DIR):
        return
    for sub in ("users", "groups"):
        src, dst = os.path.join(OLD_GLOBAL_DIR, sub), os.path.join(GLOBAL_DIR, sub)
        if not os.path.isdir(src):
            continue
        os.makedirs(dst, exist_ok=True)
        for fn in os.listdir(src):
            t = os.path.join(dst, fn)
            if not os.path.exists(t):
                shutil.move(os.path.join(src, fn), t)
        with suppress(OSError):
            os.rmdir(src)
    with suppress(OSError):
        os.rmdir(OLD_GLOBAL_DIR)


def migrate_sync():
    paths = sorted(glob.glob(os.path.join(DATA_DIR, "*.db")))
    if not paths:
        return None
    bdir = os.path.join(DATA_DIR, "backup_sqlite_" + time.strftime("%Y%m%d-%H%M%S"))
    os.makedirs(bdir, exist_ok=True)

    def ro(p):
        con = sqlite3.connect(Path(p).resolve().as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        return con

    for p in paths:
        src = ro(p)
        dst = sqlite3.connect(os.path.join(bdir, os.path.basename(p)))
        src.backup(dst)
        dst.close()
        src.close()

    def rows(p):
        con = ro(p)
        try:
            return [dict(x) for x in con.execute("SELECT * FROM users")]
        except sqlite3.OperationalError:
            return []
        finally:
            con.close()

    colmap = {"duel_w": "wins", "duel_l": "losses", "rr_w": "rr_wins", "rr_l": "rr_losses",
              "dice_w": "dice_wins", "dice_l": "dice_losses", "won": "won", "lost": "lost"}

    def stats_of(d):
        return {k: int(d.get(c) or 0) for k, c in colmap.items()}

    def to_user(d):
        un = (d.get("uname") or d.get("username") or "").lower()
        names = [x for x in str(d.get("unames") or "").split(",") if x] or ([un] if un else [])
        u = default("u", (int(d["id"]),))
        u.update(name=clean_name(d.get("name") or "?"), uname=un, unames=names,
                 coins=int(d.get("coins") or 0), rating=rt(d),
                 streak=int(d.get("streak") or 0), best_streak=int(d.get("best_streak") or 0),
                 last_daily=float(d.get("last_daily") or 0), last_work=float(d.get("last_work") or 0),
                 hide_link=bool(d.get("hide_link")), anon=bool(d.get("anon")), stats=stats_of(d))
        return u

    users, gusers, claimed = {}, {}, 0
    gl = os.path.join(DATA_DIR, "global.db")
    if gl in paths:
        for d in rows(gl):
            users[int(d["id"])] = to_user(d)
    legacy = os.path.join(DATA_DIR, "game.db")
    if legacy in paths:
        for d in rows(legacy):
            uid = int(d["id"])
            if uid in users:
                continue
            u = to_user(d)
            u["legacy"] = {"rating": u["rating"], "stats": dict(u["stats"])}
            users[uid] = u
            claimed += 1
    for p in paths:
        m = re.fullmatch(r"chat_(-?\d+)\.db", os.path.basename(p))
        if not m:
            continue
        gid = int(m.group(1))
        for d in rows(p):
            uid = int(d["id"])
            gu = default("gu", (gid, uid))
            gu.update(rating=rt(d), stats=stats_of(d))
            gusers[(gid, uid)] = gu
            if uid in users:
                users[uid]["legacy"] = None
            else:
                users[uid] = default("u", (uid,))
    for uid, u in users.items():
        write_atomic(p_user(uid), u)
    for (gid, uid), gu in gusers.items():
        write_atomic(p_gu(gid, uid), gu)
    for gid in {g for g, _ in gusers}:
        if not os.path.exists(p_group(gid)):
            write_atomic(p_group(gid), default("g", (gid,)))
    coins_src = sum(u["coins"] for u in users.values())
    coins_dst = 0
    for uid, u in users.items():
        obj, fresh = load_entity(p_user(uid), "u", (uid,))
        if fresh or obj["coins"] != u["coins"] or obj["rating"] != u["rating"] or obj["stats"] != u["stats"]:
            raise RuntimeError(f"Проверка миграции не пройдена для пользователя {uid}")
        coins_dst += obj["coins"]
    for (gid, uid), gu in gusers.items():
        obj, fresh = load_entity(p_gu(gid, uid), "gu", (gid, uid))
        if fresh or obj["rating"] != gu["rating"] or obj["stats"] != gu["stats"]:
            raise RuntimeError(f"Проверка миграции не пройдена для {uid} в группе {gid}")
    if coins_src != coins_dst:
        raise RuntimeError("Проверка миграции не пройдена: сумма монет не совпала")
    for p in paths:
        os.replace(p, p + ".migrated")
    return len(users), len({g for g, _ in gusers}), claimed, bdir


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
            gu_new = ("gu", cid, u.id) in t.dirty
            grp = t.r(("g", cid))
            if chat.title and grp["title"] != chat.title:
                t.w(("g", cid))["title"] = chat.title
            leg = g.get("legacy")
            if gu_new and leg:
                gu = t.w(("gu", cid, u.id))
                gu["rating"] = int(leg.get("rating") or START_RATING)
                gu["stats"] = {k: int((leg.get("stats") or {}).get(k) or 0) for k in STAT_KEYS}
                upd["legacy"] = None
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
    said: dict = field(default_factory=dict)
    tell: asyncio.Lock = field(default_factory=asyncio.Lock)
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



BOT_SAY = {
    "p_spin_full": ["Перекрут на ровном месте? Ну-ну, суеверие.", "Все шесть гнёзд целы, а ты всё равно крутишь. Любопытно.",
                    "Зачем крутить, когда ничего ещё не потеряно? Нервы?", "Барабан и так полный. Но это твоё право.",
                    "Перекрут без повода — стиль уверенного игрока. Или нет."],
    "p_spin_late": ["Столько щелчков позади, а ты сбрасываешь прогресс. Смело.", "Перекрут после череды щелчков — расчёт или паника?",
                    "Вот это нервы: удача была на твоей стороне, а ты всё обнуляешь.", "Я бы так не рискнул, но интересно."],
    "b_full": ["Шесть гнёзд, шанс невелик. Рискну.", "Спокойно, пока всё 1 к 6.", "Барабан полный, нервы в порядке.",
               "Начнём с чистого барабана."],
    "sure_spin": ["Могу выиграть одним выстрелом в тебя, но так скучно. Лучше перекручу — пусть будет интереснее.",
                  "Одно гнездо и выстрел почти в руках. Только зачем так быстро? Перекручиваю.",
                  "Победа лежит на ладони, но я люблю драму. Барабан, раскрутись!",
                  "Исход очевиден, а значит, неинтересен. Перекручиваю.",
                  "Мог бы закончить прямо сейчас. Но давай продлим удовольствие."],
    "sure_nospin": ["Ну тут всё очевидно. Прости.", "Перекруты кончились, гнездо одно. Математика, ничего личного.",
                    "Без вариантов: стреляю в тебя.", "Один патрон, одно гнездо — ничего не поделать.",
                    "Всё предрешено. Целюсь."],
    "doom_spin": ["Одно гнездо и оно моё? Нет уж, перекручиваю!", "Судьба смотрит на меня. Спасибо, перекрут.",
                  "Здесь мне делать нечего. Крутим барабан заново!", "Это гнездо мне не нравится. Перекрутим."],
    "doom_self": ["Перекрутов нет, патрон мой. Ну, была не была…", "Кажется, это конец. Красиво было.",
                  "Ох. Тут всего одно гнездо, и оно мне не друг.", "Судьба решила. Держи кулачки… то есть держи револьвер."],
    "b_opp_click": ["Щёлк. Ты в рубашке родился.", "Не повезло тебе. В смысле, повезло. Запутался.",
                    "Щёлк. Теперь мой висок, да…", "Пусто. Надо же."],
    "b_self_ok": ["Фух. Мимо. Твой ход.", "Сердце не бьётся, но всё равно приятно.", "Пронесло. Повторять не хочется.",
                  "Ещё живой. Твоя очередь."],
    "p_self_ok": ["Нервы стальные. Или просто повезло.", "Щёлк, и ты с нами. Приятно.", "Пронесло — но барабан короче."],
    "p_aim": ["Прицеливаешься? Я тоже умею.", "Руки не дрожат? Проверим.", "Тщательно целишься. Мне нравится.",
              "Хороший подход: целиться надо."],
    "p_aim_max": ["Дальше целиться некуда. Стреляй уже.", "Точность на максимуме. Чего ждёшь?",
                  "Больше прицела не будет. Давай."],
    "b_aim": ["Секунду… ловлю в прицел.", "Затаил дыхание.", "Чуть левее… вот так.", "Не спеши, не спеши…"],
    "b_noaim": ["Без прицела, на глазок!", "Интуиция подсказывает стрелять.", "Некогда целиться, стреляю!",
                "На удачу."],
    "b_miss": ["Мимо… ветер подул, честное слово.", "Пуля слегка свернула. Бывает.", "Промах. Это вообще-то был прицельный.",
               "Эх, чуть-чуть не хватило."],
    "p_miss": ["Это даже не рядом.", "Дыши ровнее.", "Мимо. Бывает у лучших.", "Пуля улетела в молоко."],
    "d_six": ["Шестёрка. Красота.", "Максимум. Попробуй побить.", "Шесть! Кубик сегодня на моей стороне.",
              "Выше уже некуда."],
    "d_one": ["Единица. Я ничего не говорил.", "Кубик меня предал.", "Один… ну, зато скромно.",
              "Бывает. Теперь вся надежда на тебя."],
    "dp_six": ["Ого, шесть! Придётся постараться.", "Максимум на кубике — уважаю.", "Шестёрка — сильный ход."],
    "dp_one": ["Единица… сочувствую.", "Ой. Бывает и такое.", "Один — это больно. Но шанс ещё есть."],
    "d_tie": ["Равенство? Давай ещё раз, мне интересно.", "Одинаково выпало. Бросаем снова.",
              "Ничья — самое скучное, что есть. Переигрываем."],
    "win_duel": ["Меткий выстрел, ничего личного.", "Лёгкая тренировка. Приходи ещё.", "Точно в цель. Реванш?"],
    "lose_duel": ["Ты метко стреляешь. Признаю поражение.", "Хорошо ходишь. Реванш?", "Попал. Уважаю."],
    "win_rr": ["Барабан сегодня был за меня.", "Тренировка закончена. Хочешь реванш — скажи.", "Повезло. Но это тоже навык."],
    "lose_rr": ["Ну всё, это было красиво.", "Подстроено… шучу, это просто рандом.", "Барабан не обманешь. Реванш?"],
    "win_dice": ["Кубики сегодня за меня.", "Ничего, повезёт в следующий раз.", "Сегодня кость легла в мою пользу."],
    "lose_dice": ["Тут пас, твоя взяла.", "Кубик решил за тебя. Хороший бросок.", "Победа твоя, заслуженно."],
    "flee": ["Сдаёшься? Ладно, я не злопамятный.", "Бывает. Запускай новую.", "Отступление — тоже стратегия."],
    "timeout": ["Время вышло, а ход так и не сделан.", "Я ждал-ждал… засчитываю поражение.",
                "Таймер сильнее нас всех."],
    "wait": ["Я подожду, у меня время есть.", "Не торопись, я никуда не ухожу.", "Думай спокойно… но не слишком долго."],
}

OFFER = [
    "{m}, пока никто не откликнулся. Может, сыграем с тобой вдвоём?",
    "{m}, желающих нет, зато есть я. Составить компанию?",
    "{m}, вызов остался без ответа. Могу занять место соперника.",
    "{m}, тишина в чате. Давай я побуду твоим противником?",
    "{m}, четыре минуты ожидания — это много. Сыграю с тобой, если хочешь.",
]
OFFER_AT = 240


def pick(g, key, p=0.4):
    if random.random() > p:
        return None
    pool = BOT_SAY[key]
    used = g.said.setdefault(key, [])
    fresh = [x for x in pool if x not in used]
    if not fresh:
        last = used[-1] if used else None
        used.clear()
        fresh = [x for x in pool if x != last] or pool
    ph = random.choice(fresh)
    used.append(ph)
    return ph


async def _tell(g: Game, ph):
    async with g.tell:
        if not g.msg:
            return
        try:
            s = await bot.send_message(g.chat, f"🤖 «{ph}»", message_thread_id=g.thread, disable_notification=True,
                                       reply_parameters=ReplyParameters(message_id=g.msg,
                                                                        allow_sending_without_reply=True))
        except Exception as e:
            logging.error("Не удалось отправить реплику бота: %s", e)
            return
        schedule(s.chat.id, s.message_id, INFO_TTL)


def bsay(g, key, p=0.4):
    if g.solo:
        ph = pick(g, key, p)
        if ph:
            bg(_tell(g, ph))

GAMES_LIVE: dict[int, Game] = {}
BUSY: dict[int, int] = {}
LAST_LOSS: dict[int, float] = {}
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
    try:
        await bot.edit_message_text(game_text(g), chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))
    except TelegramBadRequest as e:
        if is_gone(e) and g.state != "done":
            bg(void_game(g))
    except Exception as e:
        logging.error("Не удалось обновить игру: %s", e)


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
    if g.solo and texts is NUDGE_1 and (ph := pick(g, "wait", 1)):
        text += f"\n🤖 «{ph}»"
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
    if why.startswith("🏳") and l == g.a:
        ph = pick(g, "flee", 1)
    elif why.startswith("⌛") and l == g.a:
        ph = pick(g, "timeout", 1)
    else:
        ph = pick(g, ("win_" if w == BOT_ID else "lose_") + g.kind, 0.8)
    if ph:
        bg(_tell(g, ph))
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


async def end_draw(g: Game):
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
                if s.dice.value in (1, 6):
                    bsay(g, ("d_" if u == BOT_ID else "dp_") + ("six" if s.dice.value == 6 else "one"), 0.6)
                await redraw(g)
            if vals[g.a] != vals[g.b]:
                break
            g.log.append("🤝 Ничья — перебрасываем")
            bsay(g, "d_tie", 0.6)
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
            if g.aim.get(BOT_ID, 0) == 0:
                bsay(g, "b_noaim", 0.35)
            return await on_duel(c, g, "shot", BOT_ID)
        if g.kind == "rr":
            left, can_spin = rr_left(g), g.spins.get(BOT_ID, 0) > 0
            if g.must_self:
                if left == 1:
                    bsay(g, "doom_spin" if can_spin else "doom_self", 1)
                    return await on_rr(c, g, "spin" if can_spin else "self", BOT_ID)
                return await on_rr(c, g, "self", BOT_ID)
            if left == 1:
                bsay(g, "sure_spin" if can_spin else "sure_nospin", 1)
                return await on_rr(c, g, "spin" if can_spin else "opp", BOT_ID)
            if g.pulls == 0:
                bsay(g, "b_full", 0.4)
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


async def challenge(m: Message, args: list, kind: str):
    words = {"соло", "solo", "бот", "bot"}
    if BOT_USERNAME:
        words.add("@" + BOT_USERNAME.lower())
    solo = any(a.lower() in words for a in args)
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
    cmd = {"duel": "дуэль", "rr": "рулетка", "dice": "кубик"}[kind]
    for a in args:
        if a.startswith("@"):
            uid = store.by_username(a[1:])
            if not uid:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            tid, tname = uid, (await store.read(("u", uid)))["name"]
        else:
            v = parse_amount(a, p["coins"])
            if v is None:
                return await err(m, f"формат: <code>{cmd} 100</code> ответом на сообщение "
                                    f"или <code>{cmd} @ник 100</code>")
            stake = v
    if tid == u.id:
        return await err(m, "сам с собой не получится.")
    res = await make_game(m.chat.id, th(m), u, kind, tid, tname, stake, m.message_id)
    if res == BUSY_MARK:
        return await busy_prompt(m, kind, tid, tname, stake)
    if res:
        return await err(m, res)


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
                await c.answer("Сдача принята")
                return await finish(g, g.other(u), u, f"🏳 {g.m(u)} сдаётся.")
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
        bsay(g, "b_aim" if u == BOT_ID else ("p_aim_max" if g.aim[u] >= DUEL_MAX_AIM else "p_aim"), 0.4)
    elif act == "shot":
        p = duel_chance(g, u)
        g.aim[u] = 0
        if random.randint(1, 100) <= p:
            await c.answer("Есть попадание!")
            return await finish(g, u, en, f"💥 {g.m(u)} попадает! ({p}%)")
        g.log.append("💨 " + random.choice(DUEL_MISS).format(g.m(u)))
        bsay(g, "b_miss" if u == BOT_ID else "p_miss", 0.4)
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
        if u != BOT_ID:
            bsay(g, "p_spin_full" if g.pulls == 0 else "p_spin_late", 0.7 if g.pulls == 0 else 0.5) \
                if g.pulls == 0 or g.pulls >= 2 else None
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
        if u == BOT_ID:
            bsay(g, "b_opp_click", 0.4)
        arm(g)
        await redraw(g)
        return await c.answer("Щёлк. Теперь в себя.")
    if act != "self":
        return await c.answer()
    if rr_pull(g):
        await c.answer("БАХ...")
        return await finish(g, en, u, f"🫵 {g.m(u)} стреляет в себя — 💥 <b>БАХ!</b>")
    g.log.append(f"🫵 {g.m(u)} стреляет в себя: щёлк.")
    bsay(g, "b_self_ok" if u == BOT_ID else "p_self_ok", 0.4)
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
async def profile(m: Message, args: list):
    private = is_private(m.chat)
    rep = m.reply_to_message
    u = rep.from_user if (not private and rep and rep.from_user and not rep.from_user.is_bot
                          and not is_junk_id(rep.from_user.id) and not rep.forum_topic_created) else m.from_user
    uid, label = u.id, me(u)
    for a in args:
        if a.startswith("@"):
            tid = store.by_username(a[1:])
            if not tid:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            uid = tid
            label = mention(tid, (await store.read(("u", tid)))["name"])
            break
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
            f"🕶 Анонимность: {onoff(row['anon'])}\n\n"
            f"<i>Анонимность заменяет ник на «{ANON}» без ссылки.</i>")


def settings_kb(row, owner):
    return kb([Btn(text=("🔗 Убрать ссылку" if not row["hide_link"] else "🔗 Вернуть ссылку"),
                   callback_data=f"s:link:{owner}")],
              [Btn(text=("🕶 Скрыть ник" if not row["anon"] else "🕶 Показать ник"),
                   callback_data=f"s:anon:{owner}")],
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
        row = dict(t.r(("u", uid)))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(settings_text(row), reply_markup=settings_kb(row, owner))
    await c.answer("Сохранено" if what in ("link", "anon") else None)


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
🛠 <code>работа</code> — раз в час</blockquote>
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
🛠 <code>работа</code> — 30–200 💰 раз в час</blockquote>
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
    await asyncio.to_thread(move_old_global)
    try:
        res = await asyncio.to_thread(migrate_sync)
    except Exception as e:
        raise SystemExit(f"Миграция из SQLite не удалась: {e}\nИсходные базы не тронуты, копии лежат в data/backup_sqlite_*")
    if res:
        print(f"Данные из SQLite перенесены в JSON: пользователей {res[0]}, групп {res[1]}. Бэкап: {res[3]}")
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
