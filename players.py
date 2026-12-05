import asyncio
import json
import os
from aiogram.types import Message
from config import ADMIN_IDS, DIV, USERS_DIR
from core import Cmd, is_private, say
from ctx import r
from util import is_junk_id

SKIP = ("won", "lost")


def scan():
    tot = uniq = played = bonus = work = ban = 0
    for fn in os.listdir(USERS_DIR):
        if not (fn.startswith("user_") and fn.endswith(".json")):
            continue
        try:
            with open(os.path.join(USERS_DIR, fn), encoding="utf-8") as f:
                u = json.load(f)
        except (OSError, ValueError):
            continue
        if is_junk_id(u.get("id") or 0):
            continue
        tot += 1
        p = sum(int(v or 0) for k, v in (u.get("stats") or {}).items() if k not in SKIP) > 0
        b, w = bool(u.get("last_daily")), bool(u.get("last_work"))
        played += p
        bonus += b
        work += w
        uniq += p or b or w
        ban += bool(u.get("ban"))
    return tot, uniq, played, bonus, work, ban


@r.message(Cmd("players", "игроки"))
async def players(m: Message, args: list):
    # только админ бота в ЛС; в списке команд не показывается
    if not m.from_user or m.from_user.id not in ADMIN_IDS or not is_private(m.chat):
        return
    tot, uniq, played, bonus, work, ban = await asyncio.to_thread(scan)
    await say(m, f"👥 <b>ИГРОКИ</b>\n{DIV}\n"
                 f"<blockquote>Уникальных активных: <b>{uniq}</b>\n"
                 f"├ сыграли хотя бы раз: <b>{played}</b>\n"
                 f"├ забирали бонус: <b>{bonus}</b>\n"
                 f"└ ходили на работу: <b>{work}</b></blockquote>\n"
                 f"Всего в базе: <b>{tot}</b> · в бане бота: <b>{ban}</b>")
