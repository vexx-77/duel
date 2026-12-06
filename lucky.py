"""Колесо удачи (раз в день бесплатно, дальше за 500) и кейсы со шляпами.

Результат определяется и выдаётся до анимации, анимация — только показ: она подгоняется так,
чтобы остановиться ровно на выпавшем призе. Длительность, число шагов и начальная скорость случайны.
"""
import asyncio
import logging
import random
import secrets
import time
from contextlib import suppress
from datetime import datetime
from aiogram import F
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from config import DIV, MSK, NOT_YOURS
from core import Cmd, close_btn, kb, nav_row, say, is_private
from evlog import U, evt
from hats import HATS, PRICE
from storage import store
from util import boost_mult, coupon_pct, fmt, hat_tag, is_junk_id, shield_on
from ctx import r

SYS = secrets.SystemRandom()
WHEEL_PRICE = 500
REFUND = 0.9  # за повторную шляпу возвращаем 90% её цены
SPINNING = set()

# (код, эмодзи, название, вес) — порядок = порядок по кругу, вес = шанс в %
SECTORS = [
    ("d10", "🏷", "Скидка 10% на шляпу", 22),
    ("b2", "⚡", "Рейтинг ×2 на 1 час", 14),
    ("none", "❌", "Ничего не выпало", 17),
    ("d25", "🎫", "Скидка 25% на шляпу", 10),
    ("sh", "🛡", "Щит рейтинга на 1 час", 12),
    ("hat", "🎩", "Дешёвая шляпа в подарок", 8),
    ("b15", "🌟", "Рейтинг ×1,5 на 3 часа", 14),
    ("d50", "💥", "Скидка 50% на шляпу", 3),
]
COUPON_DAYS = 3
from lucky_cfg import COUPON_CAP

# номер: (эмодзи, название, цена, (мин. цена шляпы, макс.), шанс пустого кейса)
TIERS = {
    1: ("📦", "Обычный", 500, (300, 2100), 0.35),
    2: ("🎁", "Редкий", 3500, (1200, 12500), 0.0),
    3: ("🔮", "Легендарный", 15000, (6000, 60000), 0.0),
}


def today():
    return datetime.now(MSK).strftime("%Y%m%d")


def left(ts):
    s = max(0, int(ts - time.time()))
    if s >= 86400:
        return f"{s // 86400} д {s % 86400 // 3600} ч"
    if s >= 3600:
        return f"{s // 3600} ч {s % 3600 // 60} мин"
    return f"{max(1, s // 60)} мин"


def effects(row):
    out = []
    m = boost_mult(row)
    if m > 1:
        out.append(f"⚡ Рейтинг ×{str(m).replace('.', ',').rstrip('0').rstrip(',')} — ещё {left(row['boost']['until'])}")
    if shield_on(row):
        out.append(f"🛡 Щит рейтинга — ещё {left(row['shield'])}")
    if coupon_pct(row):
        out.append(f"🏷 Купон −{coupon_pct(row)}% на шляпу — ещё {left(row['coupon']['until'])}")
    return out


def effects_text(row):
    e = effects(row)
    return ("\n<b>Сейчас действует:</b>\n" + "\n".join(e)) if e else ""


def hat_pool(tier):
    lo, hi = TIERS[tier][3]
    return [(h, p) for h, p in HATS if lo <= p <= hi]


def pick_hat(tier):
    pool = hat_pool(tier)
    return SYS.choices([h for h, _ in pool], weights=[1 / p for _, p in pool])[0]


# ---------- анимация ----------

def delays(k, lo, hi):
    """k пауз, которые растут (барабан замедляется); суммарно lo..hi секунд, стартовая скорость случайна."""
    total = random.uniform(lo, hi)
    d0 = random.uniform(0.35, max(0.36, min(0.55, total / k)))
    a, b = 1.0, 4.0
    for _ in range(40):
        g = (a + b) / 2
        s = d0 * (g ** k - 1) / (g - 1)
        a, b = (g, b) if s < total else (a, g)
    g = (a + b) / 2
    return [d0 * g ** j for j in range(k)]


async def put(msg, text, markup=None, final=False):
    for _ in range(4 if final else 1):
        try:
            await msg.edit_text(text, reply_markup=markup)
            return True
        except TelegramRetryAfter as e:
            if not final:
                return False
            await asyncio.sleep(min(e.retry_after, 10) + 0.3)
        except TelegramBadRequest as e:
            return "not modified" in str(e)
        except Exception as e:
            logging.warning("Анимация: не удалось обновить сообщение: %s", e)
            return False
    return False


def tape_frame(tape, j):
    cells = tape[j:j + 7]
    return "<" + " | ".join(f"[{x}]" if i == 3 else x for i, x in enumerate(cells)) + ">"


GRID = [(0, 0), (0, 1), (0, 2), (1, 2), (2, 2), (2, 1), (2, 0), (1, 0)]  # по часовой стрелке


def wheel_frame(pos, icons):
    cells = [[None] * 3 for _ in range(3)]
    for i, (y, x) in enumerate(GRID):
        cells[y][x] = f"[{icons[i]}]" if i == pos else f" {icons[i]} "
    cells[1][1] = " 🎡 "
    return "<code>" + "\n".join("".join(row) for row in cells) + "</code>"


async def animate(msg, head, frame_at, steps, lo, hi):
    ds = delays(steps, lo, hi)
    await put(msg, f"{head}\n{DIV}\n{frame_at(0)}")
    for j in range(steps):
        await asyncio.sleep(ds[j])
        if j + 1 < steps:
            await put(msg, f"{head}\n{DIV}\n{frame_at(j + 1)}")
    return frame_at(steps)


# ---------- колесо ----------

def wheel_text(row):
    free = row["wheel_day"] != today()
    lines = "\n".join(f"{e} {n} — {w}%" for _, e, n, w in SECTORS)
    return (f"🎡 <b>КОЛЕСО УДАЧИ</b>\n{DIV}\n"
            f"Один бесплатный оборот в день (по МСК), дальше — {WHEEL_PRICE} 💰 за оборот.\n"
            f"<blockquote>{lines}</blockquote>\n"
            "<i>Эффекты не складываются: действует более сильный. Скидка применяется к покупке шляпы.</i>\n"
            f"Бесплатный оборот: <b>{'доступен' if free else 'уже был, следующий после 00:00 МСК'}</b> · 💰 <b>{fmt(row['coins'])}</b>"
            f"{effects_text(row)}")


def wheel_kb(row, owner, private):
    free = row["wheel_day"] != today()
    label = "🎡 Крутить бесплатно" if free else f"🎡 Крутить за {WHEEL_PRICE} 💰"
    return kb([Btn(text=label, callback_data=f"wh:s:{owner}")],
              [Btn(text="📦 Кейсы", callback_data=f"cs:m:{owner}"), Btn(text="🎩 Шляпы", callback_data=f"ht:m:0:{owner}")],
              nav_row(owner, private))


def grant_wheel(p, code, now):
    """Выдать приз в строку игрока p (изменяется на месте). Возвращает текст результата."""
    if code in ("d10", "d25", "d50"):
        pct = int(code[1:])
        cur = p.get("coupon") or {}
        if cur.get("until", 0) > now and cur.get("pct", 0) >= pct:
            return f"🏷 Скидка {pct}% — но у тебя уже есть купон −{cur['pct']}%, он сильнее."
        p["coupon"] = {"pct": pct, "until": now + COUPON_DAYS * 86400}
        return f"🏷 Купон <b>−{pct}%</b> на шляпу на {COUPON_DAYS} дня (потолок скидки {fmt(COUPON_CAP)} 💰)."
    if code in ("b2", "b15"):
        mult, dur = (2.0, 3600) if code == "b2" else (1.5, 10800)
        cur = p.get("boost") or {}
        if cur.get("until", 0) > now:
            mult, until = max(mult, cur["m"]), max(now + dur, cur["until"])
        else:
            until = now + dur
        p["boost"] = {"m": mult, "until": until}
        return f"⚡ Награда за победы в рейтинге ×{str(mult).replace('.', ',').rstrip('0').rstrip(',')} — ещё {left(until)}."
    if code == "sh":
        p["shield"] = max(p.get("shield", 0.0), now + 3600)
        return "🛡 Щит: час проигрыши не отнимают ⭐ рейтинга."
    if code == "hat":
        have = set(p["hats"])
        cheap = [h for h, _ in HATS[:5] if h not in have]
        if not cheap:
            p["coupon"] = {"pct": 10, "until": now + COUPON_DAYS * 86400}
            return "🎩 Все дешёвые шляпы у тебя уже есть — держи купон −10% на шляпу."
        h = SYS.choice(cheap)
        p["hats"].append(h)
        if not p["hat"]:
            p["hat"] = h
        return f"🎩 Шляпа {h} теперь твоя!"
    return "❌ Колесо ничего не дало. Завтра повезёт больше."


async def spin_wheel(c: CallbackQuery):
    uid = c.from_user.id
    if uid in SPINNING:
        return await c.answer("Уже крутится")
    SPINNING.add(uid)
    try:
        now, note, code = time.time(), None, None
        async with store.tx(("u", uid)) as t:
            P = t.r(("u", uid))
            free = P["wheel_day"] != today()
            if not free and P["coins"] < WHEEL_PRICE:
                note = f"Нужно {fmt(WHEEL_PRICE)} 💰"
            else:
                p = t.w(("u", uid))
                if free:
                    p["wheel_day"] = today()
                else:
                    p["coins"] -= WHEEL_PRICE
                code = SYS.choices([s[0] for s in SECTORS], weights=[s[3] for s in SECTORS])[0]
                result = grant_wheel(p, code, now)
            row = dict(t.r(("u", uid)))
        if note:
            return await c.answer(note, show_alert=True)
        await c.answer("Крутим!")
        evt("wheel", u=U(c.from_user), prize=code, paid=not free)
        idx = [s[0] for s in SECTORS].index(code)
        icons = [s[1] for s in SECTORS]
        steps = random.randint(len(SECTORS) + 2, 15)
        start = (idx - steps) % len(SECTORS)
        head = "🎡 <b>КОЛЕСО УДАЧИ</b> · крутится…"
        await animate(c.message, head, lambda j: wheel_frame((start + j) % len(SECTORS), icons), steps, 8, 12)
        text = (f"🎡 <b>КОЛЕСО УДАЧИ</b>\n{DIV}\n{wheel_frame(idx, icons)}\n{DIV}\n{result}"
                f"{effects_text(row)}")
        await put(c.message, text, wheel_kb(row, uid, is_private(c.message.chat)), final=True)
    finally:
        SPINNING.discard(uid)


# ---------- кейсы ----------

def cases_text(row):
    parts = []
    for n, (em, name, price, (lo, hi), blank) in TIERS.items():
        pool = hat_pool(n)
        w = [1 / p for _, p in pool]
        top = w[-1] / sum(w) * (1 - blank) * 100
        extra = f" · шанс ничего: {round(blank * 100)}%" if blank else ""
        parts.append(f"{em} <b>{name}</b> — {fmt(price)} 💰\n"
                     f"Шляпы {fmt(lo)}–{fmt(hi)} 💰{extra}. Самая дорогая ({pool[-1][0]}) — {top:.1f}%")
    return (f"📦 <b>КЕЙСЫ</b>\n{DIV}\n<blockquote>" + "\n\n".join(parts) + "</blockquote>\n"
            "<i>Чем дороже шляпа, тем реже она выпадает. Повторка не пропадает: вернём 90% её цены пулями.</i>\n"
            f"💰 <b>{fmt(row['coins'])}</b>")


def cases_kb(owner, private):
    rows = [[Btn(text=f"{em} {name} · {fmt(price)} 💰", callback_data=f"cs:o:{n}:{owner}")]
            for n, (em, name, price, _, _) in TIERS.items()]
    rows.append([Btn(text="🎡 Колесо", callback_data=f"wh:m:{owner}"), Btn(text="🎩 Шляпы", callback_data=f"ht:m:0:{owner}")])
    rows.append(nav_row(owner, private))
    return kb(*rows)


async def open_case(c: CallbackQuery, tier):
    uid = c.from_user.id
    if tier not in TIERS:
        return await c.answer()
    if uid in SPINNING:
        return await c.answer("Уже крутится")
    em, name, price, _, blank = TIERS[tier]
    SPINNING.add(uid)
    try:
        note, drop, result = None, None, ""
        async with store.tx(("u", uid)) as t:
            P = t.r(("u", uid))
            if P["coins"] < price:
                note = f"Нужно {fmt(price)} 💰"
            else:
                p = t.w(("u", uid))
                p["coins"] -= price
                if blank and SYS.random() < blank:
                    drop, result = "❌", "❌ Кейс оказался пустым."
                else:
                    drop = pick_hat(tier)
                    if drop in p["hats"]:
                        back = round(PRICE[drop] * REFUND)
                        p["coins"] += back
                        result = f"{drop} Повторка! Вернули {fmt(back)} 💰 (90% от {fmt(PRICE[drop])})."
                    else:
                        p["hats"].append(drop)
                        result = f"{drop} Новая шляпа"
                        if not p["hat"]:
                            p["hat"] = drop
                            result += " — уже надета!"
                        else:
                            result += " — надеть: меню шляп."
            row = dict(t.r(("u", uid)))
        if note:
            return await c.answer(note, show_alert=True)
        await c.answer("Открываем!")
        evt("case", u=U(c.from_user), tier=tier, drop=drop)
        pool = [h for h, _ in hat_pool(tier)]
        steps = random.randint(10, 14)
        tape = []
        for _ in range(steps + 7):
            tape.append("❌" if blank and random.random() < blank else random.choice(pool))
        tape[steps + 3] = drop
        head = f"{em} <b>КЕЙС «{name.upper()}»</b> · открывается…"
        await animate(c.message, head, lambda j: tape_frame(tape, j), steps, 7, 11)
        text = (f"{em} <b>КЕЙС «{name.upper()}»</b>\n{DIV}\n{tape_frame(tape, steps)}\n{DIV}\n{result}\n"
                f"💰 <b>{fmt(row['coins'])}</b>")
        await put(c.message, text, cases_kb(uid, is_private(c.message.chat)), final=True)
    finally:
        SPINNING.discard(uid)


# ---------- вход ----------

@r.message(Cmd("колесо", "колесо удачи", "wheel", "fortune"))
async def wheel_cmd(m: Message, args: list):
    if is_junk_id(m.from_user.id):
        return
    row = await store.read(("u", m.from_user.id))
    await say(m, wheel_text(row), markup=wheel_kb(row, m.from_user.id, is_private(m.chat)))


@r.message(Cmd("кейс", "кейсы", "case", "cases"))
async def cases_cmd(m: Message, args: list):
    if is_junk_id(m.from_user.id):
        return
    row = await store.read(("u", m.from_user.id))
    await say(m, cases_text(row), markup=cases_kb(m.from_user.id, is_private(m.chat)))


@r.callback_query(F.data.startswith("wh:"))
async def wheel_cb(c: CallbackQuery):
    _, act, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "s":
        return await spin_wheel(c)
    if c.from_user.id in SPINNING:
        return await c.answer("Подожди, колесо крутится")
    row = await store.read(("u", c.from_user.id))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(wheel_text(row), reply_markup=wheel_kb(row, owner, is_private(c.message.chat)))
    await c.answer()


@r.callback_query(F.data.startswith("cs:"))
async def cases_cb(c: CallbackQuery):
    parts = c.data.split(":")
    act, owner = parts[1], parts[-1]
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "o":
        return await open_case(c, int(parts[2]))
    if c.from_user.id in SPINNING:
        return await c.answer("Подожди, кейс открывается")
    row = await store.read(("u", c.from_user.id))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(cases_text(row), reply_markup=cases_kb(owner, is_private(c.message.chat)))
    await c.answer()
