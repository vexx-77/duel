import asyncio
import os
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn
from contextlib import suppress
from config import DATA_DIR, DIV, NOT_YOURS
from core import kb
from ctx import r
from evlog import U, evt
from notify import KINDS
from storage import store

PER_PAGE = 8


def my_groups(uid):
    out = []
    for dn in os.listdir(DATA_DIR):
        if dn.startswith("group_") and os.path.isfile(os.path.join(DATA_DIR, dn, f"user_{uid}.json")):
            with suppress(ValueError):
                out.append(int(dn[6:]))
    return out


async def groups_of(uid, row):
    gids = await asyncio.to_thread(my_groups, uid)
    items = []
    for gid in gids:
        g = await store.read(("g", gid))
        if g.get("gone"):
            continue
        items.append((gid, (g.get("title") or f"Чат {gid}")[:40]))
    items.sort(key=lambda x: (-len(row["nf"].get(str(x[0]), [])), x[1].lower()))
    return items


def mark(on):
    return "✅" if on else "❌"


async def show(c, text, markup):
    try:
        await c.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            raise


@r.callback_query(F.data.startswith("nf:"))
async def nf_cb(c: CallbackQuery):
    p = c.data.split(":")
    owner, back, act = int(p[1]), bool(int(p[2])), p[3]
    uid = c.from_user.id
    if uid != owner:
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "s":
        import menus
        row = await store.read(("u", uid))
        await show(c, menus.settings_text(row), menus.settings_kb(row, owner, back))
        return await c.answer()
    pre = f"nf:{owner}:{int(back)}"
    if act in ("t", "a"):
        gid = int(p[4])
        async with store.tx(("u", uid)) as t:
            row = t.w(("u", uid))
            cur = list(row["nf"].get(str(gid), []))
            if act == "t":
                cur = [k for k in cur if k != p[5]] if p[5] in cur else [*cur, p[5]]
            else:
                cur = [k for k, _ in KINDS] if p[5] == "1" else []
            cur = [k for k, _ in KINDS if k in cur]
            if cur:
                row["nf"][str(gid)] = cur
            else:
                row["nf"].pop(str(gid), None)
        evt("setting", u=U(c.from_user), what="уведомления " + str(gid), value=",".join(cur))
        p = [p[0], p[1], p[2], "g", p[4]]
        act = "g"
    row = await store.read(("u", uid))
    if act == "g":
        gid = int(p[4])
        g = await store.read(("g", gid))
        cur = row["nf"].get(str(gid), [])
        title = (g.get("title") or f"Чат {gid}")
        from util import esc
        text = (f"🔔 <b>УВЕДОМЛЕНИЯ</b>\n{DIV}\n<b>{esc(title)}</b>\n<blockquote>" +
                "\n".join(f"{mark(k in cur)} {n}" for k, n in KINDS) +
                "</blockquote>\n<i>Отметка приходит прямо в сообщении о событии, без списка имён.</i>")
        rows = [[Btn(text=f"{mark(k in cur)} {n}", callback_data=f"{pre}:t:{gid}:{k}")] for k, n in KINDS]
        rows.append([Btn(text="✅ Все", callback_data=f"{pre}:a:{gid}:1"),
                     Btn(text="❌ Выключить все", callback_data=f"{pre}:a:{gid}:0")])
        rows.append([Btn(text="‹ К чатам", callback_data=f"{pre}:l:0")])
        await show(c, text, kb(*rows))
        return await c.answer("Сохранено" if p[3] == "g" and c.data.split(":")[3] in ("t", "a") else None)
    page = int(p[4]) if len(p) > 4 else 0
    items = await groups_of(uid, row)
    pages = max(1, -(-len(items) // PER_PAGE))
    page = min(max(page, 0), pages - 1)
    chunk = items[page * PER_PAGE:(page + 1) * PER_PAGE]
    text = (f"🔔 <b>УВЕДОМЛЕНИЯ О СОБЫТИЯХ</b>\n{DIV}\n"
            "Бот отметит тебя скрытно в сообщении о выбранном событии. По умолчанию всё выключено.\n"
            "Выбери чат:" if items else
            f"🔔 <b>УВЕДОМЛЕНИЯ О СОБЫТИЯХ</b>\n{DIV}\nПока нет чатов, где ты играл со мной.")
    rows = [[Btn(text=f"{'🔔 ' if row['nf'].get(str(gid)) else ''}{title}", callback_data=f"{pre}:g:{gid}")]
            for gid, title in chunk]
    if pages > 1:
        rows.append([Btn(text="‹", callback_data=f"{pre}:l:{page - 1}"),
                     Btn(text=f"{page + 1}/{pages}", callback_data=f"{pre}:l:{page}"),
                     Btn(text="›", callback_data=f"{pre}:l:{page + 1}")])
    rows.append([Btn(text="‹ Назад", callback_data=f"{pre}:s")])
    await show(c, text, kb(*rows))
    await c.answer()
