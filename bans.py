import asyncio
import re
import time
from datetime import datetime
from aiogram.types import Message
import ctx
from config import ADMIN_IDS, DIV, MSK
from core import Cmd, ban_lines, err, is_private, say, split_cmd
from evlog import U, evt
from menus import can_manage
from pick import lookup_arg
from storage import store
from util import clean_name, esc
from ctx import r

SEC = {"м": 60, "мин": 60, "минут": 60, "минута": 60, "минуты": 60, "m": 60, "min": 60,
       "ч": 3600, "час": 3600, "часа": 3600, "часов": 3600, "h": 3600,
       "д": 86400, "дн": 86400, "день": 86400, "дня": 86400, "дней": 86400, "d": 86400,
       "мес": 2592000, "мес.": 2592000, "месяц": 2592000, "месяца": 2592000, "месяцев": 2592000, "мо": 2592000, "mo": 2592000}
USAGE = ("формат:\n<code>.ban @ник 10д 5ч</code> (или id, или ответом на сообщение)\n"
         "Причина — со следующей строки. Без срока — навсегда.\n"
         "Единицы: м — минуты, ч — часы, д — дни, мес — месяцы (1 мес = 30 дней).")
ID = re.compile(r"^\d{5,}$")
DUR = re.compile(r"^(\d+)([a-zа-яё.]*)$", re.I)


def parse(tokens, rep_id, need_id):
    """-> (target, seconds, ошибка)"""
    target, secs, timed = rep_id, 0, False
    for tok in tokens:
        if ID.match(tok):
            target = int(tok)
        elif need_id:
            return None, 0, "для снятия федерального бана нужен только id"
        elif (mt := DUR.match(tok)) and mt.group(2):
            unit = "мес" if mt.group(2) in ("М", "M") else mt.group(2).lower()
            if unit not in SEC:
                return None, 0, f"не понял срок «{esc(tok)}»"
            secs += int(mt.group(1)) * SEC[unit]
            timed = True
        elif tok.startswith("@") or "t.me/" in tok:
            hit = lookup_arg(tok)
            if not hit:
                return None, 0, "не знаю такого ника — укажи id"
            target = hit
        else:
            return None, 0, f"не понял «{esc(tok)}» (причину пиши со следующей строки)"
    return target, (secs if timed else 0), None


def when(rec):
    if not rec.get("until"):
        return "Навсегда"
    return "До " + datetime.fromtimestamp(rec["until"], MSK).strftime("%d.%m.%Y %H:%M") + " МСК"


def who(uid):
    name = (store.gidx.get(uid) or {}).get("name")
    return f"<code>{uid}</code>" + (f" · {esc(clean_name(name))}" if name and name != "?" else "")


async def wipe(uid, rec):
    from social import user_chats_sync
    gids = await asyncio.to_thread(user_chats_sync, uid)
    keys = [("u", uid), *[("gu", g, uid) for g in gids]]
    async with store.tx(*keys) as t:
        P = t.w(("u", uid))
        P.update(ban=rec, coins=0, rating=0, streak=0, best_streak=0, hat="", hats=[], medal=None, slot="")
        for g in gids:
            t.w(("gu", g, uid)).update(rating=0, streak=0, best_streak=0)


@r.message(Cmd("ban", "бан", "fban", "фбан", "-ban", "-бан", "-fban", "-фбан", args=True, long=True))
async def ban_cmd(m: Message, args: list):
    w, _ = split_cmd(m.text)
    unban, glob = w.startswith("-"), w.lstrip("-") in ("fban", "фбан")
    me_id, priv = m.from_user.id, is_private(m.chat)
    if glob:
        if me_id not in ADMIN_IDS or (unban and not priv):
            return
    else:
        if priv or not await can_manage(me_id, m.chat.id):
            return
    first, _, why = (m.text or "").partition("\n")
    rep = m.reply_to_message
    rep_id = None
    if rep and rep.from_user and not priv and not rep.forum_topic_created:
        if rep.from_user.is_bot:
            return await err(m, "ботов банить нельзя.")
        rep_id = rep.from_user.id
    target, secs, bad = parse(first.split()[1:], rep_id, glob and unban)
    if bad:
        return await err(m, bad)
    if not target:
        return await err(m, USAGE)
    if target in ADMIN_IDS or target == ctx.BOT_ID or target == me_id:
        return await err(m, "этого игрока банить нельзя.")
    now = time.time()
    rec = {"until": 0.0 if glob or not secs else now + secs, "why": why.strip()[:300], "by": me_id, "t": now}
    cid = m.chat.id
    if glob and not unban:
        await wipe(target, rec)
    elif glob:
        async with store.tx(("u", target)) as t:
            if not t.r(("u", target))["ban"]:
                return await err(m, "этот игрок не в бане бота.")
            t.w(("u", target))["ban"] = {}
    else:
        async with store.tx(("g", cid)) as t:
            bans = t.r(("g", cid))["bans"]
            if unban and str(target) not in bans:
                return await err(m, "этот игрок не в бане этого чата.")
            bans = t.w(("g", cid))["bans"]
            if unban:
                bans.pop(str(target), None)
            else:
                bans[str(target)] = rec
    evt("ban", u=U(m.from_user), target=target, scope="бот" if glob else "чат", action="снят" if unban else "выдан",
        until=rec["until"], why=rec["why"])
    scope = "в боте" if glob else "в этом чате"
    if unban:
        return await say(m, f"✅ <b>Бан снят {scope}</b>\n{DIV}\n{who(target)}"
                         + ("\n<i>Рейтинг, пули и шляпы не возвращаются.</i>" if glob else ""))
    lines = [f"📛 <b>Бан {scope}</b>", DIV, who(target), f"⏳ {when(rec)}"]
    if rec["why"]:
        lines.append(f"📝 Причина: {esc(rec['why'])}")
    if glob:
        lines.append("<i>Рейтинг и пули обнулены, шляпы удалены.</i>")
    await say(m, "\n".join(lines))
