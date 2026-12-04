import asyncio
import os
import tempfile
import zipfile
from contextlib import suppress
from datetime import datetime
from aiogram.types import FSInputFile, Message
from config import ADMIN_IDS, DATA_DIR, LOG_DIR, MSK
from core import Cmd, is_private
from evlog import U, evt
from ctx import bot, r

LIMIT = 45 * 1024 * 1024


def make_zip(dst):
    n = 0
    base = os.path.dirname(os.path.abspath(DATA_DIR))
    with zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(DATA_DIR):
            dirs[:] = [d for d in dirs if os.path.abspath(os.path.join(root, d)) != os.path.abspath(LOG_DIR)]
            for fn in files:
                if fn.endswith(".tmp"):
                    continue
                p = os.path.join(root, fn)
                with suppress(OSError):
                    z.write(p, os.path.relpath(p, base))
                    n += 1
    return n


@r.message(Cmd("backup_data", "бекап", "бэкап", "backup"))
async def backup(m: Message, args: list):
    # только админ бота (admin_id из окружения); владелец/админ группы не считается
    if not m.from_user or m.from_user.id not in ADMIN_IDS or not is_private(m.chat):
        return
    await bot.send_message(m.chat.id, "🗄 Собираю архив папки data…")
    stamp = datetime.now(MSK).strftime("%Y-%m-%d_%H-%M")
    with tempfile.TemporaryDirectory() as tmp:
        zp = os.path.join(tmp, f"data_{stamp}.zip")
        count = await asyncio.to_thread(make_zip, zp)
        size = os.path.getsize(zp)
        parts = [zp]
        if size > LIMIT:
            parts = []
            with open(zp, "rb") as f:
                i = 1
                while chunk := f.read(LIMIT):
                    pp = f"{zp}.{i:03d}"
                    with open(pp, "wb") as o:
                        o.write(chunk)
                    parts.append(pp)
                    i += 1
            os.remove(zp)
        for i, p in enumerate(parts, 1):
            cap = f"🗄 data · файлов: {count}" + (f" · часть {i}/{len(parts)}" if len(parts) > 1 else "")
            await bot.send_document(m.chat.id, FSInputFile(p), caption=cap)
        if len(parts) > 1:
            await bot.send_message(m.chat.id, "Архив больше лимита Telegram и разрезан на части: склей их "
                                              "(<code>cat data_*.zip.* > data.zip</code>) и распакуй.")
    evt("backup", u=U(m.from_user), files=count, size=size)
