from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
from config import DIV, NOT_YOURS, STAT_COLS, TOP_SIZE
from util import age_text, clean_name, esc, fmt, fmt_dt, is_junk_id, rank, signed, winrate
from storage import store
from core import Cmd, _del, bg, close_btn, ensure, err, is_private, kb, me, mention, public_name, say, unschedule
from pick import PICK_HANDLERS, lookup_arg, resolve_user
from games import BUSY
from ctx import r


def pair_line(label, local, glob, private):
    if private or local == glob:
        return f"{label}: {glob}"
    return f"{label}: {local} · 🌍 {glob}"


def wl(stats, w, l):
    return f"{stats[w]}–{stats[l]} ({winrate(stats[w], stats[l])})"


SPARK = "▁▂▃▄▅▆▇█"


def form_line(pg, uid, n=20):
    deltas = []
    for e in pg["history"][-n:]:
        row = next((x for x in e.get("p", []) if x[0] == uid), None)
        if row is not None:
            deltas.append(row[2])
    if len(deltas) < 3:
        return None
    series, cur = [], pg["rating"]
    for d in reversed(deltas):
        series.append(cur)
        cur -= d
    series.reverse()
    lo, hi = min(series), max(series)
    bars = "".join(SPARK[3] if hi == lo else SPARK[round((v - lo) / (hi - lo) * 7)] for v in series)
    return f"📈 Рейтинг: <code>{bars}</code>\n({signed(pg['rating'] - cur)} за последние {len(deltas)} игр)"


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
    label = label if uid == m.from_user.id else f"{esc(clean_name(pg['name']))}"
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
    lines = [f"{'🎩' if pg['hat'] else '👤'} <b>{label}</b>{status}", f"<b>{rank(pc['rating'])}</b>", DIV,
             "<blockquote>" + "\n".join(main_block) + "</blockquote>",
             "<blockquote>" + "\n".join(stat_block) + "</blockquote>",
             f"📅 В боте с <b>{fmt_dt(pg['created'])}</b> МСК ({age_text(pg['created'])})"]
    form = form_line(pg, uid)
    if form:
        lines.insert(-1, form)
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


@r.message(Cmd("топ", "top", "рейтинг", args=True))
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


PICK_HANDLERS["prof"] = profile
