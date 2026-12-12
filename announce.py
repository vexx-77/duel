import asyncio
import logging
import os
import re
from contextlib import suppress
from aiogram.types import Message
from config import ADMIN_IDS, GROUPS_DIR
from core import Cmd, is_private
from evlog import U, evt
from storage import store
from ctx import bot, r

MAX = 3900  # лимит Telegram 4096 с запасом на заголовок


def group_ids():
    out = []
    for fn in os.listdir(GROUPS_DIR):
        if fn.startswith("group_") and fn.endswith(".json"):
            with suppress(ValueError):
                out.append(int(fn[6:-5]))
    return out


@r.message(Cmd("объявить", "обьявить", "объявление", "обьявление", "announce", args=True, long=True))
async def announce_cmd(m: Message, args: list):
    # только админ бота и только в личке; в списках команд не показывается
    if not m.from_user or m.from_user.id not in ADMIN_IDS or not is_private(m.chat):
        return
    body = re.sub(r"^\s*[/!.]?\S+\s*", "", m.html_text or "", count=1).strip()
    if not body:
        return await bot.send_message(m.chat.id, "Напиши текст: <code>!объявить текст</code> — форматирование сохранится.")
    text = f"⚡ <b>Объявление!</b>\n{body}"
    if len(text) > MAX:
        return await bot.send_message(m.chat.id, f"Слишком длинно: {len(text)} из {MAX} символов.")
    ok = bad = 0
    gids = await asyncio.to_thread(group_ids)
    sent = []
    for gid in gids:
        if (await store.read(("g", gid)))["gone"]:
            continue
        try:
            await bot.send_message(gid, text)
            ok += 1
        except Exception as e:
            bad += 1
            logging.error("Объявление: не отправил в %s: %s", gid, e)
        await asyncio.sleep(0.1)
    evt("announce", u=U(m.from_user), ok=ok, bad=bad, text=body[:200])
    await bot.send_message(m.chat.id, f"📣 Объявление отправлено в чатов: {ok}" + (f", не удалось: {bad}" if bad else ""))
