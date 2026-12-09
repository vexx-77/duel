import asyncio
import logging
import time
from datetime import datetime
from aiogram import BaseMiddleware
from aiogram.filters import Filter
from aiogram.types import (CallbackQuery, ChatMemberUpdated, InlineKeyboardButton as Btn, InlineKeyboardMarkup, Message)
from contextlib import suppress
import ctx
import events
from evlog import C, U, evt
from config import ADMIN_IDS, ANON, MSK, DEL_TIME, DIV, ERR_TTL, FLOOD_DELAY, GROUPS, INFO_TTL, KEEP_LAST, STALE_TTL, UNAME_CHECK
from util import clean_name, esc, hat_tag, is_junk_id
from storage import store
from ctx import bot, r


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
    if m and m.get("stale"):
        m["stale"].cancel()
    return m


async def _timed_del(chat, mid, delay):
    await asyncio.sleep(delay)
    m = forget(chat, mid, cancel=False)
    for x in [mid, *(m["extras"] if m else [])]:
        with suppress(Exception):
            await bot.delete_message(chat, x)


async def _stale(chat, mid):
    await asyncio.sleep(max(STALE_TTL, DEL_TIME))
    m = META.get((chat, mid))
    if m and m["delay"] and m["task"] is None:
        m["task"] = bg(_timed_del(chat, mid, 0))


def restart_stale(chat, mid):
    m = META.get((chat, mid))
    if not m:
        return
    if m.get("stale"):
        m["stale"].cancel()
    m["stale"] = bg(_stale(chat, mid)) if m["delay"] else None


def rebalance(chat):
    for mid in TRACK.get(chat, [])[:-KEEP_LAST]:
        m = META.get((chat, mid))
        if m and m["delay"] and m["task"] is None:
            m["task"] = bg(_timed_del(chat, mid, m["delay"]))


def track(chat, mid):
    if not DEL_TIME or not mid or chat > 0 or (chat, mid) in META:
        return
    META[(chat, mid)] = {"delay": None, "extras": [], "task": None, "stale": None}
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
    restart_stale(chat, mid)


def bump(chat, mid):
    m = META.get((chat, mid))
    if m and m["task"] and m["delay"]:
        m["task"].cancel()
        m["task"] = bg(_timed_del(chat, mid, m["delay"]))
    elif m and m["delay"]:
        restart_stale(chat, mid)


def mention(uid, name):
    if uid == ctx.BOT_ID:
        return f"🤖 <b>{esc(name)}</b>"
    return f'<a href="tg://user?id={uid}">{esc(name)}</a>'


def me(u):
    return mention(u.id, clean_name(u.full_name))


def public_name(row):
    if row.get("anon"):
        return f"<i>{ANON}</i>"
    name = hat_tag(row) + esc(row.get("name"))
    if row.get("hide_link"):
        return name
    url = f"https://t.me/{row['uname']}" if row.get("uname") else f"tg://user?id={row['id']}"
    return f'{hat_tag(row)}<a href="{url}">{esc(row.get("name"))}</a>'


def link_name(row, ping=False):
    """Ник-ссылка на профиль. ping=False — только t.me по юзернейму (не пингует), иначе и tg://user."""
    name = esc(clean_name(row.get("name") or "?"))
    if row.get("hide_link"):
        return name
    un = row.get("uname") or (row.get("names") or [""])[0]
    if un:
        return f'<a href="https://t.me/{un}">{name}</a>'
    return f'<a href="tg://user?id={row["id"]}">{name}</a>' if ping and row.get("id") else name


async def say_np(m: Message, plain, linked, markup=None, ttl=None):
    """Отправить без ссылок-упоминаний (чтобы не пинговать), затем отредактировать со ссылками."""
    s = await say(m, plain, markup=markup, ttl=ttl)
    if linked != plain:
        with suppress(Exception):
            await bot.edit_message_text(linked, chat_id=s.chat.id, message_id=s.message_id, reply_markup=markup)
    return s


def is_private(chat):
    return chat.type == "private"


def th(m: Message):
    return m.message_thread_id if m.is_topic_message else None


def kb(*rows):
    return InlineKeyboardMarkup(inline_keyboard=[list(x) for x in rows if x])


def nav_row(owner, private):
    """Нижняя строка экрана: в личке «‹ Назад» в главное меню, в группе «Меню» и «Закрыть»."""
    if private:
        return [Btn(text="‹ Назад", callback_data=f"h:pm:{owner}")]
    return [Btn(text="🏠 Меню", callback_data=f"h:main:{owner}"), close_btn(owner)]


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
ARGS_OK = set()
LONG_OK = set()


NOTE_OK: set = set()  # команды, у которых со второй строки идёт комментарий (игры)


def args_fit(text, w, rest):
    if not rest:
        return True
    if w in NOTE_OK:
        text = (text or "").split("\n", 1)[0]
    return w in ARGS_OK and (w in LONG_OK or (len(rest) <= 3 and "\n" not in (text or "")))


def split_cmd(text):
    parts = (text or "").split()
    if not parts:
        return None, []
    if "\n" in text and parts[0].lower().lstrip("/!.").partition("@")[0] in NOTE_OK:
        parts = text.split("\n", 1)[0].split()  # комментарий со второй строки в команду не входит
    w = parts[0].lower()
    if w[0] in "/!.":
        w = w[1:]
    w, _, to = w.partition("@")
    if to and to.lower() != (ctx.BOT_USERNAME or "").lower():
        return None, []  # после @ должен быть юзернейм этого бота, иначе команда чужая
    n = 1
    if len(parts) > 1 and f"{w} {parts[1].lower()}" in ALL_CMDS:
        w = f"{w} {parts[1].lower()}"
        n = 2
    return w, parts[n:]


class Cmd(Filter):
    def __init__(self, *names, args=False, args_for=(), long=False, note=False):
        self.names = set(names)
        if note:
            NOTE_OK.update(names)
        self.main = names[0]
        if long:
            LONG_OK.update(names)
        ALL_CMDS.update(names)
        ARGS_OK.update(names if args else args_for)

    async def __call__(self, m: Message):
        if not m.text or not m.from_user:
            return False
        w, rest = split_cmd(m.text)
        if w not in self.names or not args_fit(m.text, w, rest):
            return False
        now = time.monotonic()
        if now - _last_cmd.get(m.from_user.id, 0) < FLOOD_DELAY:
            return False
        _last_cmd[m.from_user.id] = now
        evt("cmd", u=U(m.from_user), chat=C(m.chat), text=m.text[:200])
        return {"args": rest}


def is_cmd(text):
    w, rest = split_cmd(text)
    return w in ALL_CMDS and args_fit(text, w, rest)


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


def ban_live(rec):
    if isinstance(rec, dict) and rec and (not rec.get("until") or rec["until"] > time.time()):
        return rec
    return None


async def ban_of(uid, chat_id=None):
    """(бан в боте, бан в этом чате) — только действующие."""
    gb = ban_live((await store.read(("u", uid))).get("ban"))
    cb = None
    if chat_id:
        cb = ban_live((await store.read(("g", chat_id))).get("bans", {}).get(str(uid)))
    return gb, cb


def ban_lines(rec, scope):
    head = "[ 📛 Забанен в боте. ]" if scope == "g" else "[ 📛 Забанен в этом чате. ]"
    out = [f"<b>{head}</b>"]
    out.append("<b>⏳ До: " + datetime.fromtimestamp(rec["until"], MSK).strftime("%d.%m.%Y %H:%M") + " МСК</b>"
               if rec.get("until") else "<b>⏳ Навсегда</b>")
    if rec.get("why"):
        out.append(f"<b>📝 Причина:</b> {esc(rec['why'])}")
    return out


def ban_plate(gb, cb):
    return (ban_lines(gb, "g") if gb else []) + (ban_lines(cb, "c") if cb else [])


class Gate(BaseMiddleware):
    async def __call__(self, handler, event, data):
        msg = event.message if isinstance(event, CallbackQuery) else event
        if not msg or msg.chat.type == "channel":
            return
        if not isinstance(event, CallbackQuery) and getattr(event, "pinned_message", None):
            bg(events.on_pinned(event))  # служебное «закрепил» приходит от самого бота — ниже оно отсеялось бы
            return
        u = event.from_user
        if not u or u.is_bot or is_junk_id(u.id) or getattr(msg, "sender_chat", None):
            return
        chat = msg.chat
        if u.id not in ADMIN_IDS:
            gb, cb = await ban_of(u.id, chat.id if chat.type in GROUPS else None)
            if gb or cb:
                return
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
            evt("cb", u=U(u), chat=C(chat), data=event.data)
        try:
            await ensure(u, chat)
            if chat.type in GROUPS:
                events.touch(chat.id)
                events.seen(chat.id, u.id)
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
    evt("chat_member", u=U(e.from_user), chat=C(e.chat), status=e.new_chat_member.status)
    inside = e.new_chat_member.status in ("member", "administrator", "restricted")
    async with store.tx(("g", e.chat.id)) as t:
        if t.r(("g", e.chat.id))["gone"] == inside:
            t.w(("g", e.chat.id)).update(gone=not inside, gone_t=0.0 if inside else time.time())
        if e.chat.title and t.r(("g", e.chat.id))["title"] != e.chat.title:
            t.w(("g", e.chat.id))["title"] = e.chat.title
    if not inside:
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
