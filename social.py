import asyncio
import os
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
from config import DATA_DIR, DIV, NOT_YOURS, STAT_COLS, TOP_SIZE
from util import ACH, day_flame, hat_tag, age_text, clean_name, esc, fmt, fmt_dt, is_junk_id, rank, signed, winrate
from storage import store
from core import Cmd, _del, ban_of, ban_plate, bg, link_name, say_np, close_btn, ensure, err, is_private, kb, me, mention, public_name, say, unschedule
from pick import PICK_HANDLERS, lookup_arg, resolve_user
from games import BUSY
from ctx import r


def pair_line(label, local, glob, private):
    return f"{label}: {glob if private else local}"


def wl(stats, w, l):
    return f"{stats[w]}–{stats[l]} ({winrate(stats[w], stats[l])})"


SPARK = "▁▂▃▄▅▆▇█"


def form_line(pg, uid, n=20, chat=None, rating=None):
    deltas = []
    col = 1 if chat else 2
    for e in [e for e in pg["history"] if not chat or e.get("c") == chat][-n:]:
        row = next((x for x in e.get("p", []) if x[0] == uid), None)
        if row is not None:
            deltas.append(row[col])
    if len(deltas) < 3:
        return None
    series, cur = [], pg["rating"] if rating is None else rating
    for d in reversed(deltas):
        series.append(cur)
        cur -= d
    series.reverse()
    lo, hi = min(series), max(series)
    bars = "".join(SPARK[3] if hi == lo else SPARK[round((v - lo) / (hi - lo) * 7)] for v in series)
    now = pg["rating"] if rating is None else rating
    return f"📈 Рейтинг: <code>{bars}</code>\n({signed(now - cur)} за последние {len(deltas)} игр)"


@r.message(Cmd("профиль", "проф", "стата", "profile", "me", args=True))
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
            if (hit := lookup_arg(a)) is not None:
                tid = hit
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
    other = uid != m.from_user.id
    label_p = label
    if other:
        label = link_name(pg)
        label_p = link_name(pg, True)
    pc = pg if private else await store.read(("gu", m.chat.id, uid))
    sg, sc = pg["stats"], pc["stats"]
    status = " · ⚔️ в игре" if uid in BUSY else ""
    frozen = f" · ❄️ {fmt(pg['frozen'])}" if pg["frozen"] else ""
    main_block = [pair_line("⭐ Рейтинг", f"<b>{pc['rating']}</b>", f"<b>{pg['rating']}</b>", private),
                  f"💰 Пули: <b>{fmt(pg['coins'])}</b>{frozen}",
                  f"🔥 Серия побед: <b>{pc['streak']}</b> (рекорд {pc['best_streak']})"]
    stat_block = [pair_line(label, wl(sc, w, l), wl(sg, w, l), private)
                  for label, (w, l) in (("🎯 Дуэли", STAT_COLS["duel"]), ("🔫 Рулетка", STAT_COLS["rr"]),
                                        ("🎲 Кубик", STAT_COLS["dice"]), ("✊ КНБ", STAT_COLS["rps"]))]
    stat_block.append(pair_line("📊 Ставки", f"+{fmt(sc['won'])} / −{fmt(sc['lost'])}",
                                f"+{fmt(sg['won'])} / −{fmt(sg['lost'])}", private))
    gb, cb = await ban_of(uid, None if private else m.chat.id)
    plate = ban_plate(gb, cb)
    lines = [*plate, f"👤 {hat_tag(pg)}<b>{label}</b>{status}", f"<b>{rank(pc['rating'])}</b>{' · ' + day_flame(pc) if day_flame(pc) else ''}", DIV,
             "<blockquote>" + "\n".join(main_block) + "</blockquote>",
             "<blockquote>" + "\n".join(stat_block) + "</blockquote>",
             f"📅 В боте с <b>{fmt_dt(pg['created'])}</b> МСК ({age_text(pg['created'])})"]
    if pg["ach"]:
        lines.insert(-1, "🏅 " + " ".join(ACH[a][0] for a in pg["ach"] if a in ACH))
    form = form_line(pg, uid) if private else form_line(pg, uid, chat=m.chat.id, rating=pc['rating'])
    if form:
        lines.insert(-1, form)
    if not private:
        lines.append("<i>Статистика и рейтинг — по этому чату. Общая — в личке.</i>")
    rows = [[close_btn(m.from_user.id)]]
    if uid == m.from_user.id:
        rows.insert(0, [Btn(text="🎩 Шляпы", callback_data=f"ht:m:0:{uid}")])
    text = "\n".join(lines)
    await say_np(m, text, text.replace(label, label_p, 1) if other else text, markup=kb(*rows))


def user_chats_sync(uid):
    out = []
    for dn in os.listdir(DATA_DIR):
        if dn.startswith("group_") and dn[6:].lstrip("-").isdigit() and \
                os.path.exists(os.path.join(DATA_DIR, dn, f"user_{uid}.json")):
            out.append(int(dn[6:]))
    return out


async def user_chats(uid):
    res = []
    for gid in await asyncio.to_thread(user_chats_sync, uid):
        g = await store.read(("g", gid))
        if not g["gone"]:
            res.append((gid, g["title"] or f"Чат {gid}"))
    return sorted(res, key=lambda x: x[1].lower())


async def top_text(chat_id, col, uid, title=""):
    gr = await store.group_ratings(chat_id)
    if col == "rating":
        rows = [(i, v[0]) for i, v in gr.items() if v[1]]
    else:
        rows = [(i, store.gidx[i]["coins"]) for i, v in gr.items()
                if i in store.gidx and (v[1] or store.gidx[i]["eco"])]
    rows.sort(key=lambda x: (-x[1], x[0]))
    where = "🏆 ТОП ЧАТА" + (f" · {esc(title)}" if title else "")
    what = "по рейтингу ⭐" if col == "rating" else "по пулям 💰"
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


def top_kb(col, owner, cid, many=False):
    rows = [[Btn(text=("● " if col == "rating" else "") + "⭐ Рейтинг", callback_data=f"top:rating:{owner}:{cid}"),
             Btn(text=("● " if col == "coins" else "") + "💰 Пули", callback_data=f"top:coins:{owner}:{cid}")]]
    if many:
        rows.append([Btn(text="◀️ К чатам", callback_data=f"top:{col}:{owner}:0")])
    rows.append([close_btn(owner)])
    return kb(*rows)


async def chat_list(col, owner, chats):
    rows = [[Btn(text=t[:32], callback_data=f"top:{col}:{owner}:{gid}")] for gid, t in chats]
    return "🏆 <b>ТОП</b>\nВыбери чат:", kb(*rows, [close_btn(owner)])


async def top_view(col, uid, cid, chats):
    title = next((t for g, t in chats if g == cid), "")
    return await top_text(cid, col, uid, title), top_kb(col, uid, cid, len(chats) > 1)


@r.message(Cmd("топ", "top", "рейтинг", args=True))
async def top(m: Message, args: list):
    col = "coins" if args and args[0].lower() in ("богачей", "денег", "монет", "пуль", "пули", "деньги", "coins") else "rating"
    uid = m.from_user.id
    if not is_private(m.chat):
        return await say(m, await top_text(m.chat.id, col, uid), markup=top_kb(col, uid, m.chat.id))
    chats = await user_chats(uid)
    if not chats:
        return await say(m, "🏆 Ты пока не играл ни в одном чате — топ появится после первой игры в группе.")
    if len(chats) == 1:
        text, mk = await top_view(col, uid, chats[0][0], chats)
        return await say(m, text, markup=mk)
    text, mk = await chat_list(col, uid, chats)
    await say(m, text, markup=mk)


@r.callback_query(F.data.startswith("top:"))
async def top_cb(c: CallbackQuery):
    _, col, owner, cid = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    if is_private(c.message.chat):
        chats = await user_chats(int(owner))
        if int(cid) == 0:
            text, mk = await chat_list(col, owner, chats)
        else:
            text, mk = await top_view(col, int(owner), int(cid), chats)
    else:
        text, mk = await top_text(c.message.chat.id, col, int(owner)), top_kb(col, owner, c.message.chat.id)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=mk)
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


PICK_HANDLERS["prof"] = profile
