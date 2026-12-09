import random
import secrets
import time
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
from datetime import datetime
import ctx
import events
from config import PAGE_SIZE, PERSONAL_XH_MAX, DAILY_CD, DIV, INFO_TTL, JOBS, MSK, NOT_YOURS, TX_CD, TX_CONFIRM, TX_CONFIRM2, TX_FEE, TX_FREE_DAY, TX_TTL, WORK_CD
from util import clean_name, clean_note, esc, hat_tag, pct, dur, fmt, is_junk_id, left, work_mult
from storage import store
from core import Cmd, split_cmd, ban_of, ban_plate, close_btn, link_name, say_np, ensure, err, is_private, kb, me, mention, parse_amount, say, schedule, unschedule
from quests import qp
from evlog import C, U, evt
from pick import PICK_HANDLERS, lookup_arg, is_amount, resolve_user
from ctx import bot, r


@r.message(Cmd("бонус", "bonus", "daily", "ежедневка"))
async def daily(m: Message, args: list):
    uid = m.from_user.id
    mu = await events.mult_user(m.chat, uid)
    amt = round(random.randint(250, 500) * mu)
    done = []
    async with store.tx(("u", uid)) as t:
        wait = DAILY_CD - (time.time() - t.r(("u", uid))["last_daily"])
        if wait <= 0:
            p = t.w(("u", uid))
            p["coins"] += amt
            p["last_daily"] = time.time()
            done = qp(p, [("bonus", None, 1)], mu)
    if wait > 0:
        return await err(m, f"до следующего бонуса — {left(wait)}.")
    evt("bonus", u=U(m.from_user), chat=C(m.chat), amt=amt)
    await say(m, f"🎁 {me(m.from_user)} · ежедневный бонус · <b>+{amt}</b> 💰" + quest_lines(done))


def quest_lines(done):
    return "".join(f"\n🎯 «{t}» · +{fmt(rw)} 💰" for t, rw in done)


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


def note_block(note):
    return f"\n<blockquote>Комментарий: «{note}»</blockquote>" if note else ""


def xfer_cd(S, tid):
    return TX_CD - (time.time() - S["x_to"].get(str(tid), 0))


def xfer_text(p, S, stage=0):
    fee, get, pay = xfer_plan(S, p["amt"], p["recv"])
    box = f"Кому: {mention(p['to'], p['toname'])}\nПолучит: <b>{fmt(get)}</b> 💰"
    if fee:
        who = "получателя" if p["recv"] else "тебя"
        box += f"\nКомиссия {pct(TX_FEE)}% сверх {fmt(TX_FREE_DAY)} в сутки: <b>{fmt(fee)}</b> (с {who})"
    box += f"\nС тебя спишется: <b>{fmt(pay)}</b> 💰"
    lines = [f"💸 <b>ПЕРЕВОД</b>\n{DIV}", f"<blockquote>{box}</blockquote>"]
    if p.get("note"):
        lines.append(f"<blockquote>Комментарий: «{p['note']}»</blockquote>")
    if stage:
        lines.append("⚠️ <b>Крупный перевод.</b> Нажми ещё раз, чтобы отправить.")
    return "\n".join(lines)


def xfer_kb(token, p, final):
    return kb([Btn(text="✅ Отправить" if final else "✅ Подтвердить", callback_data=f"tx:{token}:ok")],
              [Btn(text="💳 Комиссия: на получателе" if p["recv"] else "💳 Комиссия: на мне",
                   callback_data=f"tx:{token}:fee")],
              [Btn(text="✖️ Отмена", callback_data=f"tx:{token}:no")])


def short_text(pay, coins):
    return f"не хватает пуль — нужно {fmt(pay)} 💰, у тебя {fmt(coins)} (не хватает {fmt(pay - coins)})"


async def do_transfer(sid, tid, amt, recv, chat=None, note=""):
    keys = [("u", sid), ("u", tid)] + ([("g", chat)] if chat and chat < 0 else [])
    async with store.tx(*keys) as t:
        S = t.r(("u", sid))
        fee, get, pay = xfer_plan(S, amt, recv)
        if S["coins"] < pay:
            return None, short_text(pay, S["coins"])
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
        R = t.w(("u", tid))
        R["coins"] += get
        entry = {"t": now, "f": sid, "to": tid, "a": amt, "fee": fee, "g": get, "c": chat or 0, **({"n": note} if note else {})}
        for X in (S, R):
            X["xh"].append(entry)
            del X["xh"][:-PERSONAL_XH_MAX]
        if chat and chat < 0:
            t.w(("g", chat))["xh"].append(entry)
    evt("transfer", u=U(sid), to=U(tid), chat=C(chat) if chat else None, amt=amt, fee=fee, get=get, pay=pay)
    return (fee, get, pay), None


@r.message(Cmd("передать", "скинуть", "отправить", "перевести", "перевод", "give", "pay", args=True, note=True))
async def give_cmd(m: Message, args: list, forced=None):
    note = ""
    if m.text and "\n" in m.text:  # со второй строки — комментарий к переводу
        first, _, tail = m.text.partition("\n")
        args = split_cmd(first)[1]
        note = clean_note(tail) or ""
    sid = m.from_user.id
    tid = tname = None
    rep_ = m.reply_to_message
    if rep_ and rep_.from_user and not is_private(m.chat) and not rep_.forum_topic_created:
        if rep_.from_user.id == ctx.BOT_ID or rep_.from_user.is_bot:
            return await err(m, "боты пули не принимают.")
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
        if (hit := lookup_arg(a)) is not None:
            uid = hit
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
    gb, cb = await ban_of(tid, m.chat.id if not is_private(m.chat) else None)
    if gb or cb:
        return await err(m, "этому игроку перевести нельзя.\n" + "\n".join(ban_plate(gb, cb)))
    if is_junk_id(tid):
        return await err(m, "этому получателю перевести нельзя.")
    if (pay := xfer_plan(p, amt, recv)[2]) > p["coins"]:
        if recv or amt > p["coins"]:
            return await err(m, short_text(pay, p["coins"]))
        need = 0 if amt <= TX_CONFIRM else (2 if amt >= TX_CONFIRM2 else 1)
        token = secrets.token_urlsafe(6)
        TRANSFERS[token] = {"from": sid, "to": tid, "toname": tname, "amt": amt, "need": need, "stage": 0,
                            "recv": True, "all": False, "note": note, "chat": m.chat.id, "exp": time.time() + TX_TTL}
        return await err(m, short_text(pay, p["coins"]) + "\nМожно вычесть комиссию из суммы перевода.",
                         markup=kb([Btn(text="💳 Перевести, вычтя комиссию из суммы", callback_data=f"tx:{token}:rc")],
                                   [Btn(text="✖️ Отмена", callback_data=f"tx:{token}:no")]))
    if (w := xfer_cd(p, tid)) > 0:
        return await err(m, f"этому игроку можно переводить раз в {dur(TX_CD)} — ещё {int(w) + 1} сек.")
    if amt <= TX_CONFIRM:
        res, e = await do_transfer(sid, tid, amt, recv, m.chat.id, note)
        if e:
            return await err(m, e)
        fee, get, pay = res
        extra = f" · комиссия {fmt(fee)}" if fee else ""
        return await say(m, f"💸 {me(m.from_user)} → {mention(tid, tname)} · <b>{fmt(get)}</b> 💰{extra}" + note_block(note))
    for k in [k for k, v in TRANSFERS.items() if v["exp"] < time.time()]:
        TRANSFERS.pop(k, None)
    token = secrets.token_urlsafe(6)
    need = 2 if amt >= TX_CONFIRM2 else 1
    pr = {"from": sid, "to": tid, "toname": tname, "amt": amt, "need": need, "stage": 0, "recv": recv,
          "all": all_in, "note": note, "chat": m.chat.id, "exp": time.time() + TX_TTL}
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
    if act == "rc":
        pr["recv"] = True
        pr["exp"] = time.time() + TX_TTL
        if pr["need"]:
            with suppress(TelegramBadRequest):
                await c.message.edit_text(xfer_text(pr, S, 0), reply_markup=xfer_kb(token, pr, False))
            return await c.answer("Комиссия на получателе")
    elif act == "fee":
        pr["recv"] = not pr["recv"]
        pr["exp"] = time.time() + TX_TTL
        if pr["all"]:
            pr["amt"] = xfer_all(S, S["coins"], pr["recv"])
        with suppress(TelegramBadRequest):
            await c.message.edit_text(xfer_text(pr, S, pr["stage"]), reply_markup=xfer_kb(token, pr, pr["stage"] > 0))
        return await c.answer("Комиссия на получателе" if pr["recv"] else "Комиссия на тебе")
    if act != "rc":
        pr["stage"] += 1
    if pr["stage"] < pr["need"]:
        pr["exp"] = time.time() + TX_TTL
        with suppress(TelegramBadRequest):
            await c.message.edit_text(xfer_text(pr, S, 1), reply_markup=xfer_kb(token, pr, True))
        return await c.answer("Подтверди ещё раз")
    TRANSFERS.pop(token, None)
    res, e = await do_transfer(pr["from"], pr["to"], pr["amt"], pr["recv"], pr.get("chat"), pr.get("note", ""))
    if e:
        with suppress(TelegramBadRequest):
            await c.message.edit_text(f"⚠️ {mention(pr['from'], c.from_user.full_name)}, {e}")
        return await c.answer("Не получилось", show_alert=True)
    fee, get, pay = res
    extra = f" · комиссия {fmt(fee)}" if fee else ""
    with suppress(TelegramBadRequest):
        await c.message.edit_text(f"💸 {me(c.from_user)} → {mention(pr['to'], pr['toname'])} · "
                                  f"<b>{fmt(get)}</b> 💰{extra}" + note_block(pr.get("note", "")))
    schedule(c.message.chat.id, c.message.message_id, INFO_TTL)
    await c.answer("Готово!")



@r.message(Cmd("работа", "работать", "work"))
async def work(m: Message, args: list):
    uid = m.from_user.id
    job, lo, hi = random.choice(JOBS)
    amt = random.randint(lo, hi)
    mu = await events.mult_user(m.chat, uid)
    mult = 1.0
    done = []
    async with store.tx(("u", uid)) as t:
        last = t.r(("u", uid))["last_work"]
        wait = WORK_CD - (time.time() - last)
        if wait <= 0:
            if last:
                mult = work_mult(time.time() - last)
            amt = round(amt * mult * mu)
            p = t.w(("u", uid))
            p["coins"] += amt
            p["last_work"] = time.time()
            done = qp(p, [("work", None, 1)], mu)
    if wait > 0:
        return await err(m, f"до следующей работы — {left(wait)}.")
    evt("work", u=U(m.from_user), chat=C(m.chat), amt=amt, mult=mult, job=job)
    bonus = f" · ×{mult:.1f}".replace(".", ",") if mult >= 1.05 else ""
    await say(m, f"🛠 {me(m.from_user)} · {job} · <b>+{amt}</b> 💰{bonus}" + quest_lines(done))


PICK_HANDLERS["give"] = give_cmd


@r.message(Cmd("баланс", "деньги", "монеты", "пули", "кошелёк", "кошелек", "счёт", "счет", "бабки", "bal", "balance", "money", args=True))
async def balance_cmd(m: Message, args: list, forced=None):
    private = is_private(m.chat)
    rep = m.reply_to_message
    uid = m.from_user.id
    if forced:
        uid = forced[0]
    else:
        if not private and rep and rep.from_user and not rep.from_user.is_bot and not is_junk_id(rep.from_user.id) \
                and not rep.forum_topic_created:
            await ensure(rep.from_user, m.chat)
            uid = rep.from_user.id
        qwords = []
        for a in args:
            if (hit := lookup_arg(a)) is not None:
                if not hit:
                    return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
                uid, qwords = hit, []
                break
            qwords.append(a)
        if qwords and not (rep and rep.from_user):
            got = await resolve_user(m, "bal", args, qwords, exclude_self=False)
            if not got:
                return
            uid = got[0]
    row = await store.read(("u", uid))
    frozen = f"\n❄️ В ставках: <b>{fmt(row['frozen'])}</b>" if row["frozen"] else ""
    tail = f"\nБаланс: <b>{fmt(row['coins'])}</b> 💰{frozen}"
    if uid == m.from_user.id:
        return await say(m, f"💰 {hat_tag(row)}{me(m.from_user)}{tail}")
    await say_np(m, f"💰 {hat_tag(row)}{link_name(row)}{tail}", f"💰 {hat_tag(row)}{link_name(row, True)}{tail}")


PICK_HANDLERS["bal"] = balance_cmd


LINK = [True]


def xh_name(uid):
    row = store.gidx.get(uid) or {}
    name = esc(clean_name(row.get("name") or "?"))
    if not LINK[0] or not row:
        return name
    names = row.get("names") or []
    url = f"https://t.me/{names[0]}" if names else f"tg://user?id={uid}"
    return f'<a href="{url}">{name}</a>'


def xh_line(e, viewer, group):
    when = datetime.fromtimestamp(e["t"], MSK).strftime("%d.%m %H:%M")
    pay = e["g"] + e["fee"]
    fee = (f" · комиссия {fmt(e['fee'])}" if e["fee"] else "") + (f" · «{e['n']}»" if e.get("n") else "")
    if group:
        return f"{when} · {xh_name(e['f'])} → {xh_name(e['to'])} · <b>{fmt(e['g'])}</b> 💰{fee}"
    if e["f"] == viewer:
        return f"{when} · › {xh_name(e['to'])} · <b>−{fmt(pay)}</b> 💰{fee}"
    return f"{when} · ‹ {xh_name(e['f'])} · <b>+{fmt(e['g'])}</b> 💰" + (f" · «{e['n']}»" if e.get("n") else "")


async def xh_text(scope, uid, chat_id, page, link=True):
    LINK[0] = link
    row = await store.read(("u", uid) if scope == "u" else ("g", chat_id))
    items = row["xh"][::-1]
    pages = max(1, -(-len(items) // PAGE_SIZE))
    page = min(max(1, page), pages)
    chunk = items[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    head = "💸 <b>ИСТОРИЯ ПЕРЕВОДОВ</b>" + (" · все чаты" if scope == "u" else " · этот чат")
    extra = ""
    if scope == "u":
        day = datetime.now(MSK).date()
        today = [e for e in items if datetime.fromtimestamp(e["t"], MSK).date() == day]
        sent = sum(e["g"] + e["fee"] for e in today if e["f"] == uid)
        got = sum(e["g"] for e in today if e["to"] == uid)
        extra = f"\nСегодня переведено: <b>{fmt(sent)}</b> 💰 · получено: <b>{fmt(got)}</b> 💰"
    body = "\n".join(xh_line(e, uid, scope == "g") for e in chunk) if chunk else "<i>переводов пока нет</i>"
    return f"{head}\n{DIV}\n{body}\n{DIV}\nСтраница {page} из {pages} · переводов: {len(items)}{extra}", page, pages


def xh_kb(scope, page, pages, owner, private=True):
    rows = [[Btn(text="‹", callback_data=f"xh:{scope}:{max(1, page - 1)}:{owner}"),
             Btn(text=f"{page}/{pages}", callback_data=f"xh:{scope}:{page}:{owner}"),
             Btn(text="›", callback_data=f"xh:{scope}:{min(pages, page + 1)}:{owner}")]]
    if not private:
        rows.append([Btn(text=("● " if scope == "g" else "") + "👥 Этот чат", callback_data=f"xh:g:1:{owner}"),
                     Btn(text=("● " if scope == "u" else "") + "🧑 Мои", callback_data=f"xh:u:1:{owner}")])
    return kb(*rows, [close_btn(owner)])


@r.message(Cmd("история переводов", "переводы", "мои переводы", "txlog", "transfers"))
async def xh_cmd(m: Message, args: list):
    scope = "u" if is_private(m.chat) else "g"
    kbd = None
    text, page, pages = await xh_text(scope, m.from_user.id, m.chat.id, 1, link=False)
    kbd = xh_kb(scope, page, pages, m.from_user.id, is_private(m.chat))
    s = await say(m, text, markup=kbd)
    linked, _, _ = await xh_text(scope, m.from_user.id, m.chat.id, 1, link=True)
    if linked != text:
        with suppress(TelegramBadRequest):
            await s.edit_text(linked, reply_markup=kbd)


@r.callback_query(F.data.startswith("xh:"))
async def xh_cb(c: CallbackQuery):
    _, scope, page, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    text, page, pages = await xh_text(scope, int(owner), c.message.chat.id, int(page))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=xh_kb(scope, page, pages, int(owner), is_private(c.message.chat)))
    await c.answer()
