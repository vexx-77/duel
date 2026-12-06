import random
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
import ctx
from config import DIV, SLOT_PRICE
from lucky_cfg import COUPON_CAP
from events import discount
from util import coupon_pct, clean_name, esc, fmt, hat_tag, is_junk_id, season_name, season_now
from storage import store
from core import Cmd, close_btn, ensure, nav_row, err, is_private, kb, say
from pick import lookup_arg
from evlog import U, evt
from ctx import bot, r

HATS = [("🧢", 300), ("🎀", 400), ("👒", 500), ("🎩", 600), ("🎧", 700), ("🕶", 800), ("🎓", 1000),
        ("🥽", 1200), ("🧣", 1400), ("🤡", 1600), ("🤠", 1800), ("🥷", 2100), ("🪖", 2400), ("🎃", 2800),
        ("🐸", 3200), ("🔥", 4000), ("🍀", 4600), ("🦊", 5200), ("👽", 6000), ("💀", 7000), ("🌈", 8000),
        ("🦄", 9500), ("⭐", 10000), ("🧿", 11000), ("🛸", 12500), ("💎", 16000), ("🪐", 19000),
        ("🦅", 22000), ("⚡", 26000), ("👑", 30000), ("🌠", 38000), ("🏆", 48000), ("🌌", 60000)]
SPECIAL = ["🐉"]
PRICE = dict(HATS)


def hp(row, base):
    """Цена шляпы для игрока: лучшая из скидки события и личного купона с колеса."""
    p = discount(base)
    if (c := coupon_pct(row)):
        p = min(p, max(1, base - min(round(base * c / 100), COUPON_CAP)))
    return p


def find(e):
    e = (e or "").replace("️", "")
    for x in [h for h, _ in HATS] + SPECIAL:
        if x.replace("️", "") == e:
            return x
    return None


def owned(row):
    return set(row["hats"])


def head(row):
    worn = hat_tag(row) or "нет"
    return f"🎩 <b>ШЛЯПЫ</b>\n{DIV}\nСейчас: {worn} · 💰 <b>{fmt(row['coins'])}</b>"


PER = 12


def all_items(row):
    return [h for h, _ in HATS] + [s for s in SPECIAL if s in owned(row)]


def pages_of(row):
    return max(1, -(-len(all_items(row)) // PER))


def page_of(row, e):
    items = all_items(row)
    return items.index(e) // PER if e in items else 0


def menu_text(row, page=0):
    n = pages_of(row)
    return (head(row) + f"\n<i>Шляпы по возрастанию цены · страница {min(page, n - 1) + 1}/{n}. "
            "Выбери шляпу, чтобы примерить её в профиле.</i>")


def menu_kb(row, page=0, private=False):
    have = owned(row)
    n = pages_of(row)
    page = min(max(0, page), n - 1)
    items = all_items(row)[page * PER:(page + 1) * PER]
    btns = []
    for e in items:
        price = "" if e in have or e not in PRICE else f" {fmt(hp(row, PRICE[e]))}"
        label = f"[{e}]" if row["hat"] == e else (f"🔘 {e}" if e in have else f"{e}{price}")
        btns.append(Btn(text=label, callback_data=f"ht:v:{e}:{row['id']}"))
    rows = [btns[i:i + 3] for i in range(0, len(btns), 3)]
    if n > 1:
        rows.append([Btn(text="‹", callback_data=f"ht:m:{(page - 1) % n}:{row['id']}"),
                     Btn(text=f"{page + 1}/{n}", callback_data=f"ht:m:{page}:{row['id']}"),
                     Btn(text="›", callback_data=f"ht:m:{(page + 1) % n}:{row['id']}")])
    m = row.get("medal")
    if m and m["s"] == season_now() and row["slot"] != m["s"]:
        rows.append([Btn(text=f"{m['e']} Слот медали на сезон — {fmt(discount(SLOT_PRICE))} 💰", callback_data=f"ht:s:0:{row['id']}")])
    rows.append([Btn(text="🎡 Колесо", callback_data=f"wh:m:{row['id']}"), Btn(text="📦 Кейсы", callback_data=f"cs:m:{row['id']}")])
    if row["hat"]:
        rows.append([Btn(text="🚫 Снять шляпу", callback_data=f"ht:w:-:{row['id']}")])
    rows.append(nav_row(row["id"], private))
    return kb(*rows)


def view_text(row, e):
    prev = f"👤 {hat_tag({**row, 'hat': e})}{clean_name(row['name'])}"
    price = "" if e in owned(row) or e not in PRICE else f"\nЦена: <b>{fmt(hp(row, PRICE[e]))}</b> 💰"
    own = "\n🔘 <b>Шляпа у тебя есть</b>" + (" · <b>[надета]</b>" if row["hat"] == e else "") if e in owned(row) else ""
    note = "\n<i>Награда за стрик 365 дней.</i>" if e in SPECIAL else ""
    return f"{head(row)}\n{DIV}\nПредпросмотр:\n<blockquote>{prev}</blockquote>{price}{own}{note}"


def view_kb(row, e, private=False):
    if e in owned(row):
        a = Btn(text="🚫 Снять" if row["hat"] == e else "🎩 Надеть", callback_data=f"ht:w:{'-' if row['hat'] == e else e}:{row['id']}")
    else:
        a = Btn(text=f"Купить за {fmt(hp(row, PRICE[e]))} 💰", callback_data=f"ht:b:{e}:{row['id']}")
    return kb([a], [Btn(text="‹ Назад", callback_data=f"ht:m:{page_of(row, e)}:{row['id']}")], *([] if private else [[close_btn(row["id"])]]))


@r.message(Cmd("купить шляпу", "купить шляпы", "купить шапку", "купить шапки", "шляпа", "шляпы", "шапка", "шапки", "hats", "hat", args=True))
async def hat_cmd(m: Message, args: list):
    uid = m.from_user.id
    if is_junk_id(uid):
        return
    row = await store.read(("u", uid))
    e = find(args[0]) if args else None
    text, mk = (view_text(row, e), view_kb(row, e, is_private(m.chat))) if e else (menu_text(row), menu_kb(row, 0, is_private(m.chat)))
    await say(m, text, markup=mk)


@r.callback_query(F.data.startswith("ht:"))
async def hat_cb(c: CallbackQuery):
    _, act, arg, owner = c.data.split(":")
    uid = c.from_user.id
    if uid != int(owner):
        return await c.answer("Это не твоя кнопка", show_alert=True)
    note = None
    async with store.tx(("u", uid)) as t:
        P = t.r(("u", uid))
        if act == "b" and arg in PRICE and arg not in P["hats"]:
            price = hp(P, PRICE[arg])
            if P["coins"] < price:
                note = f"Нужно {fmt(price)} 💰"
            else:
                p = t.w(("u", uid))
                p["coins"] -= price
                p["hats"].append(arg)
                p["hat"] = arg
                if price < discount(PRICE[arg]):
                    p["coupon"] = {}
                note = "Куплено и надето!"
                evt("hat", u=U(c.from_user), state=f"куплена {arg} за {price}")
        elif act == "w" and (arg == "-" or arg in P["hats"]):
            t.w(("u", uid))["hat"] = "" if arg == "-" else arg
            note = "Готово"
        elif act == "s":
            m = P["medal"]
            price = discount(SLOT_PRICE)
            if not m or m["s"] != season_now() or P["slot"] == m["s"]:
                note = "Слот не нужен"
            elif P["coins"] < price:
                note = f"Нужно {fmt(price)} 💰"
            else:
                p = t.w(("u", uid))
                p["coins"] -= price
                p["slot"] = m["s"]
                note = "Медаль надета до конца сезона"
        row = dict(t.r(("u", uid)))
    e = arg if arg in PRICE or arg in SPECIAL else None
    pg = int(arg) if act == "m" and arg.isdigit() else page_of(row, row["hat"] or None)
    text, mk = (view_text(row, e), view_kb(row, e, is_private(c.message.chat))) if e and act in ("v", "b", "w") and arg != "-" else (menu_text(row, pg), menu_kb(row, pg, is_private(c.message.chat)))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=mk)
    await c.answer(note, show_alert=bool(note and note.startswith("Нужно")))


def target_of(m, args):
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not is_private(m.chat):
        return rep.from_user.id, args
    rest, tid = [], None
    for a in args:
        h = lookup_arg(a)
        if h and tid is None:
            tid = h
        else:
            rest.append(a)
    return (tid, rest) if tid else (None, args)


@r.message(Cmd("подарить шляпу", "подарить шапку", args=True))
async def hat_gift(m: Message, args: list):
    tid, rest = target_of(m, args)
    hat = find(rest[0]) if rest else None
    if not tid or not hat or hat not in PRICE:
        return await err(m, "формат: <code>подарить шляпу 👑</code> ответом на сообщение игрока или с @ником.")
    if tid == m.from_user.id or is_junk_id(tid):
        return await err(m, "так подарить нельзя.")
    price = discount(PRICE[hat])
    res, tname = None, ""
    async with store.tx(("u", m.from_user.id), ("u", tid)) as t:
        P, T = t.r(("u", m.from_user.id)), t.r(("u", tid))
        if hat in T["hats"]:
            res = "у этого игрока такая шляпа уже есть."
        elif P["coins"] < price:
            res = f"не хватает пуль — нужно {fmt(price)} 💰, у тебя {fmt(P['coins'])} 💰"
        else:
            t.w(("u", m.from_user.id))["coins"] -= price
            t.w(("u", tid))["hats"].append(hat)
            tname = T["name"]
    if res:
        return await err(m, res)
    await say(m, f"🎁 Подарок для <b>{esc(tname)}</b>: шляпа {hat} ({fmt(price)} 💰). Надеть — <code>купить шляпу</code>.")
