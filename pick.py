import nick
import re
import secrets
import time
from aiogram import F
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
import ctx
from config import DIV, NOT_YOURS, PICK_MAX, PICK_TTL
from util import esc, is_junk_id
from storage import store
from core import err, is_private, kb, parse_amount, say, unschedule
from ctx import r


PICKS: dict[str, dict] = {}
PICK_HANDLERS: dict = {}


_LINK = re.compile(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/@?([A-Za-z0-9_]{4,32})/?(?:\?.*)?$", re.I)
_SUB = re.compile(r"^(?:https?://)?([A-Za-z0-9_]{4,32})\.t\.me/?$", re.I)


def lookup_arg(a):
    un = None
    if a.startswith("@"):
        un = a[1:]
    elif (mt := _LINK.match(a) or _SUB.match(a)):
        un = mt.group(1)
    if un is not None:
        return store.by_username(un.lower()) or 0
    if not is_amount(a):
        return store.by_username(a.lower())
    return None


def is_amount(tok):
    t = tok.lower()
    return t in ("все", "всё", "all", "вабанк", "ва-банк") or parse_amount(t, 0) is not None


async def resolve_user(m: Message, kind, args, words, exclude_self=True, strict=False):
    query = " ".join(words)
    pool = list((await store.group_ratings(m.chat.id)).keys()) if not is_private(m.chat) else list(store.gidx)
    cands = []
    for uid in pool:
        row = store.gidx.get(uid)
        if not row or is_junk_id(uid) or uid == ctx.BOT_ID or (exclude_self and uid == m.from_user.id):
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
    handler = PICK_HANDLERS.get(kind)
    if handler:
        return await handler(m, args, forced)
