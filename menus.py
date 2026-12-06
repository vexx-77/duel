import logging
import re
import time
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
from datetime import datetime
import ctx
from evlog import C, U, evt
from config import ADMIN_IDS, ANON, TX_CD, TX_CONFIRM, TX_CONFIRM2, TX_FEE, TX_FREE_DAY, DICE_FAIR, DIV, DUEL_AIM, DUEL_CHANCE, DUEL_FIRST_SHOT, DUEL_MAX_AIM, GAMES, INPUT_TTL, LOSS_CD, MSK, NOT_YOURS, PAGE_SIZE, RR_CHAMBERS, RR_SPINS, STREAK_BONUS_CAP, TURN_TIMEOUT
from util import dur, fmt, pct, fmt_dt, signed
from storage import store
from core import Cmd, close_btn, err, is_private, kb, public_name, say
from ctx import bot, r


def onoff(v):
    return "✅ вкл" if v else "❌ выкл"


def settings_text(row):
    return (f"⚙️ <b>НАСТРОЙКИ</b>\n{DIV}\n"
            f"Так тебя видят в топах и истории:\n{public_name(row)}\n{DIV}\n"
            f"🔗 Ссылка на профиль: {onoff(not row['hide_link'])}\n"
            f"🕶 Анонимность: {onoff(row['anon'])}\n"
            f"💸 Комиссия перевода: {'на получателе' if row['fee_recv'] else 'на мне'}\n\n"
            f"<i>Анонимность заменяет ник на «{ANON}» без ссылки.</i>")


def settings_kb(row, owner, back=False):
    sfx = ":b" if back else ""
    return kb([Btn(text=("🔗 Убрать ссылку" if not row["hide_link"] else "🔗 Вернуть ссылку"),
                   callback_data=f"s:link:{owner}{sfx}")],
              [Btn(text=("🕶 Скрыть ник" if not row["anon"] else "🕶 Показать ник"),
                   callback_data=f"s:anon:{owner}{sfx}")],
              [Btn(text=("💸 Комиссия: на получателе" if row["fee_recv"] else "💸 Комиссия: на мне"),
                   callback_data=f"s:fee:{owner}{sfx}")],
              [Btn(text="‹ Назад", callback_data=f"h:pm:{owner}")] if back else [close_btn(owner)])


async def can_manage(uid, chat_id):
    if uid in ADMIN_IDS:
        return True
    with suppress(Exception):
        return (await bot.get_chat_member(chat_id, uid)).status == "creator"
    return False


def gs_text(g):
    return (f"⚙️ <b>НАСТРОЙКИ ГРУППЫ</b>\n{DIV}\n<blockquote>"
            f"🎉 События дня и турнир: {onoff(g['ev'])}\n"
            f"📌 Закреп события: {onoff(g['pin'])}</blockquote>\n\n"
            "<i>Событие закрепляется на полчаса, уведомление приходит один раз — при закреплении.\n"
            "Менять может владелец чата. Личные настройки — в личке со мной.</i>")


def gs_kb(g, gid, owner):
    rows = [[Btn(text="🎉 События и турнир: " + onoff(g["ev"]), callback_data=f"gs:ev:{gid}:{owner}")],
            [Btn(text="📌 Закреп: " + onoff(g["pin"]), callback_data=f"gs:pin:{gid}:{owner}")]]
    if ctx.BOT_USERNAME:
        rows.append([Btn(text="⚙️ Личные настройки", url=f"https://t.me/{ctx.BOT_USERNAME}?start=settings")])
    return kb(*rows, [close_btn(owner)])


@r.callback_query(F.data.startswith("gs:"))
async def gs_cb(c: CallbackQuery):
    _, what, gid, owner = c.data.split(":")
    gid = int(gid)
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    if what not in ("ev", "pin"):
        return await c.answer()
    if not await can_manage(c.from_user.id, gid):
        return await c.answer("Менять настройки может владелец чата", show_alert=True)
    async with store.tx(("g", gid)) as t:
        g = t.w(("g", gid))
        g[what] = not g[what]
        g = dict(g)
    evt("setting", u=U(c.from_user), chat=C(c.message.chat), what="группа: " + what, value=str(g[what]))
    try:
        await c.message.edit_text(gs_text(g), reply_markup=gs_kb(g, gid, owner))
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            logging.error("Настройки группы: не удалось обновить меню: %s", e)
            await bot.send_message(c.message.chat.id, gs_text(g), reply_markup=gs_kb(g, gid, owner),
                                   message_thread_id=c.message.message_thread_id if c.message.is_topic_message else None)
    await c.answer("Сохранено")


async def open_settings(m: Message):
    if not is_private(m.chat):
        if not await can_manage(m.from_user.id, m.chat.id):
            url = f"https://t.me/{ctx.BOT_USERNAME}?start=settings" if ctx.BOT_USERNAME else None
            return await say(m, "⚙️ Настройки группы меняет владелец чата. Свои настройки — в личке со мной.",
                             markup=kb([Btn(text="⚙️ Личные настройки", url=url)]) if url else None)
        g = await store.read(("g", m.chat.id))
        return await say(m, gs_text(g), markup=gs_kb(g, m.chat.id, m.from_user.id))
    row = await store.read(("u", m.from_user.id))
    await say(m, settings_text(row), markup=settings_kb(row, m.from_user.id))


@r.message(Cmd("настройки", "settings", "приватность"))
async def settings_cmd(m: Message, args: list):
    await open_settings(m)


@r.callback_query(F.data.startswith("s:"))
async def settings_cb(c: CallbackQuery):
    parts = c.data.split(":")
    what, owner, back = parts[1], parts[2], len(parts) > 3
    uid = c.from_user.id
    if uid != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    async with store.tx(("u", uid)) as t:
        if what == "link":
            p = t.w(("u", uid))
            p["hide_link"] = not p["hide_link"]
        elif what == "anon":
            p = t.w(("u", uid))
            p["anon"] = not p["anon"]
        elif what == "fee":
            p = t.w(("u", uid))
            p["fee_recv"] = not p["fee_recv"]
        row = dict(t.r(("u", uid)))
    evt("setting", u=U(c.from_user), what=what, value=str({"link": not row["hide_link"], "anon": row["anon"], "fee": row["fee_recv"]}.get(what)))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(settings_text(row), reply_markup=settings_kb(row, owner, back))
    await c.answer("Сохранено" if what in ("link", "anon", "fee") else None)


AWAIT: dict[tuple, dict] = {}


def hist_entry(e, rows, viewer, scope):
    _, _, title = GAMES.get(e["k"], ("🎮", "", e["k"]))
    emoji = GAMES.get(e["k"], ("🎮",))[0]
    col = 2 if scope == "u" else 1

    def who(i):
        if scope == "u" and i == viewer:
            return "<b>Ты</b>"
        return public_name(rows.get(i) or {"id": i, "name": "?"})

    head = f"{emoji} <b>{title}</b> · {fmt_dt(e['t'])} МСК"
    lines = [head]
    if not e.get("w"):
        lines.append(f"🤝 {who(e['a'])} и {who(e['b'])} · ничья" + (" · ставки возвращены" if e.get("s") else ""))
    else:
        for icon, p in zip(("🏆", "💀"), e["p"]):
            line = f"{icon} {who(p[0])} · ⭐ {signed(p[col])}"
            if e.get("s") or p[3]:
                line += f" · 💰 {signed(p[3])}"
            lines.append(line)
    return "<blockquote>" + "\n".join(lines) + "</blockquote>"


async def hist_items(scope, uid, chat_id):
    if scope == "u":
        row = await store.read(("u", uid))
    else:
        row = await store.read(("g", chat_id))
    return row["history"][::-1]


async def hist_text(scope, uid, chat_id, page, note=""):
    items = await hist_items(scope, uid, chat_id)
    pages = max(1, -(-len(items) // PAGE_SIZE))
    page = min(max(1, page), pages)
    chunk = items[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    rows = {}
    for e in chunk:
        for p in e["p"]:
            if p[0] not in rows:
                rows[p[0]] = await store.read(("u", p[0]))
    head = "📜 <b>ИСТОРИЯ ИГР</b> · все чаты" if scope == "u" else \
        f"📜 <b>ИСТОРИЯ ЧАТА</b>"
    body = "\n".join(hist_entry(e, rows, uid, scope) for e in chunk) if chunk else "<i>игр пока нет</i>"
    return f"{head}\n{DIV}\n{body}\n{DIV}\nСтраница {page} из {pages} · игр: {len(items)}{note}", page, pages


def hist_kb(scope, page, pages, owner):
    prev = Btn(text="‹", callback_data=f"hi:{scope}:{max(1, page - 1)}:{owner}")
    nxt = Btn(text="›", callback_data=f"hi:{scope}:{min(pages, page + 1)}:{owner}")
    mid = Btn(text=f"🔎 {page}/{pages}", callback_data=f"hi:go:{scope}:{owner}")
    return kb([prev, mid, nxt], [close_btn(owner)])


@r.message(Cmd("история", "history", "hist"))
async def history_cmd(m: Message, args: list):
    scope = "u" if is_private(m.chat) else "g"
    text, page, pages = await hist_text(scope, m.from_user.id, m.chat.id, 1)
    await say(m, text, markup=hist_kb(scope, page, pages, m.from_user.id))


@r.callback_query(F.data.startswith("hi:"))
async def history_cb(c: CallbackQuery):
    parts = c.data.split(":")
    if parts[1] == "go":
        scope, owner = parts[2], int(parts[3])
        if c.from_user.id != owner:
            return await c.answer(NOT_YOURS, show_alert=True)
        AWAIT[(c.message.chat.id, owner)] = {"mid": c.message.message_id, "scope": scope,
                                             "exp": time.time() + INPUT_TTL}
        await c.answer("Жду номер страницы или дату", show_alert=False)
        text = (c.message.html_text or "") + \
            "\n\n✏️ <i>Отправь номер страницы или дату (дд.мм.гг, дд.мм.гггг или дд.мм)</i>"
        with suppress(TelegramBadRequest):
            await c.message.edit_text(text, reply_markup=c.message.reply_markup)
        return
    scope, page, owner = parts[1], int(parts[2]), int(parts[3])
    if c.from_user.id != owner:
        return await c.answer(NOT_YOURS, show_alert=True)
    AWAIT.pop((c.message.chat.id, owner), None)
    text, page, pages = await hist_text(scope, owner, c.message.chat.id, page)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=hist_kb(scope, page, pages, owner))
    await c.answer()


def parse_date(s):
    m = re.fullmatch(r"(\d{1,2})[./](\d{1,2})(?:[./](\d{2}|\d{4}))?", s.strip())
    if not m:
        return None
    d, mo, y = int(m.group(1)), int(m.group(2)), m.group(3)
    today = datetime.now(MSK).date()
    try:
        if y:
            y = int(y) + (2000 if len(y) == 2 else 0)
            return datetime(y, mo, d).date()
        cand = datetime(today.year, mo, d).date()
        return cand if cand <= today else datetime(today.year - 1, mo, d).date()
    except ValueError:
        return None


HELP = {
    "main": f"""🎰 <b>ИГРОВОЙ КЛУБ</b>
{DIV}
⚔️ <b>Как сыграть</b>
<blockquote>Ответь на сообщение игрока:
<code>дуэль 100</code> · <code>рулетка 100</code> · <code>кубик 100</code>
<code>кнб 100</code>
Или назови его: <code>дуэль @ник 100</code>, <code>дуэль бобр</code>
Без игрока — открытый вызов, <code>дуэль соло</code> — тренировка с ботом.
100 — ставка. Без числа играете на рейтинг.</blockquote>
❄️ <i>Ставка замораживается при вызове и возвращается, если игра не состоялась.</i>
📋 <b>Команды</b>
<blockquote>👤 <code>профиль</code> · 🏆 <code>топ</code> · 📜 <code>история</code>
📊 <code>статистика</code> — статистика чата
📋 <code>задания</code> — ежедневные, еженедельные, ежемесячные
🏆 Турнир: в субботу бот открывает запись (взнос 500), в воскресенье в 19:00 МСК — игры на выбывание
🎁 <code>бонус</code> — раз в сутки
🛠 <code>работа</code> — раз в 3 часа
💰 <code>баланс</code> — свой или чужой
💸 <code>передать 500 ник</code> — перевод пуль
🧾 <code>переводы</code> — история переводов
🎩 <code>купить шляпу</code> — шляпы</blockquote>
<i>Правила каждой игры — кнопками ниже 👇</i>""",
    "pm": f"""🎰 <b>ИГРОВОЙ КЛУБ</b>
{DIV}
Играть можно только <b>в группах</b> — добавь меня в чат с друзьями.

📋 <b>Здесь, в личке</b>
<blockquote>👤 <code>профиль</code> — статистика по всем чатам
🏆 <code>топ</code> — топ выбранного чата
📜 <code>история</code> — твои игры во всех чатах
📋 <code>задания</code> · 🎁 <code>бонус</code> · 🛠 <code>работа</code>
💸 <code>передать 500 @ник</code> — перевод пуль
⚙️ <code>настройки</code> — топы, комиссия перевода</blockquote>
<i>Игра с ботом: <code>дуэль соло</code>, <code>рулетка соло</code>, <code>кубик соло</code>, <code>кнб соло</code>.</i>""",
    "duel": f"""🎯 <b>ДУЭЛЬ</b>
{DIV}
<blockquote><code>дуэль 100</code> — ответом на сообщение
<code>дуэль @ник 100</code> — по нику
<code>дуэль 100</code> без ответа — открытый вызов
<code>дуэль</code> без суммы — только на рейтинг</blockquote>
📖 <b>Правила</b>
<blockquote>Стреляете по очереди. Базовый шанс попасть — <b>{DUEL_CHANCE}%</b> за выстрел.
🔭 <b>Прицелиться</b> — +{DUEL_AIM}% к следующему выстрелу (до {DUEL_MAX_AIM} раз), но ход уходит сопернику.
Самый первый выстрел в игре — навскидку, <b>{DUEL_FIRST_SHOT}%</b>: так право первого хода не даёт преимущества.
Дуэль затянулась (по 10 ходов у каждого): каждый твой промах добавляет +1% к твоему следующему выстрелу.
После 50 ходов у каждого появляется кнопка 🤝 <b>Ничья</b> — её может нажать любой из двоих.
🏳 <b>Сдаться</b> — нажми дважды в течение 5 секунд.</blockquote>
❄️ <i>Ставка замораживается при вызове и возвращается, если игра не состоялась.</i>""",
    "rr": f"""🔫 <b>РУССКАЯ РУЛЕТКА</b>
{DIV}
<blockquote><code>рулетка 100</code> — так же, как дуэль</blockquote>
📖 <b>Правила</b>
<blockquote>В барабане <b>{RR_CHAMBERS}</b> гнёзд и <b>один</b> патрон. Каждый щелчок приближает его.
🎯 <b>В соперника</b> — если щёлк, следующим нажатием стреляешь в себя
🫵 <b>В себя</b> — один выстрел, потом револьвер у соперника
🔄 <b>Крутануть</b> — перемешать барабан (по {RR_SPINS} разу на игру)</blockquote>
<i>○ — уже щёлкнуло, ● — ещё неизвестно.</i>""",
    "dice": f"""🎲 <b>КУБИК</b>
{DIV}
<blockquote><code>кубик 100</code> — так же, как дуэль</blockquote>
📖 <b>Правила</b>
<blockquote>Кубик за каждого по очереди бросает сам Telegram — у кого больше, тот забирает банк.
Ничья — кубики удаляются и бросаются заново.</blockquote>
{DICE_FAIR}""",
    "rps": f"""✊ <b>КАМЕНЬ-НОЖНИЦЫ-БУМАГА</b>
{DIV}
<blockquote><code>кнб 100</code> — так же, как дуэль (<code>кнб соло</code> — с ботом)</blockquote>
📖 <b>Правила</b>
<blockquote>Оба выбирают тайно, потом бот на 3 секунды показывает, кто что выбрал. 🪨 бьёт ✂️, ✂️ бьёт 📄, 📄 бьёт 🪨.
Игра идёт до <b>2 побед</b>, ничья в раунде переигрывается.
Не выбрал за {dur(TURN_TIMEOUT)} — техническое поражение. Не выбрал никто — ничья, ставки возвращаются.</blockquote>""",
    "tx": f"""💸 <b>ПЕРЕВОДЫ</b>
{DIV}
<blockquote><code>передать 500</code> — ответом на сообщение
<code>скинуть @ник 500</code> · <code>отправить бобр 1к</code>
Можно ссылкой <code>t.me/ник</code> или просто ником без @.</blockquote>
📖 <b>Правила</b>
<blockquote>До {TX_FREE_DAY} 💰 в сутки без комиссии, дальше — {pct(TX_FEE)}% сверх лимита.
Лимит копится за день: два перевода по {TX_FREE_DAY} — второй уже с комиссией.
Одному игроку — не чаще раза в {dur(TX_CD)}.
Свыше {TX_CONFIRM} 💰 нужно подтверждение, свыше {fmt(TX_CONFIRM2)} 💰 — двойное.
При подтверждении можно выбрать, на ком комиссия. По умолчанию — на отправителе, это меняется в настройках в личке.</blockquote>""",
    "eco": f"""💰 <b>МОНЕТЫ И РЕЙТИНГ</b>
{DIV}
<blockquote>🎁 <code>бонус</code> — 250–500 💰 раз в сутки
🛠 <code>работа</code> — 30–200 💰 раз в 3 часа. Чем дольше ждёшь, тем больше: 6 ч — ×2,3, 9 ч — ×3,5, 12 ч — ×5
📋 <code>задания</code> — ежедневные, еженедельные и ежемесячные, награда сразу</blockquote>
📖 <b>Правила</b>
<blockquote>Пули (валюта) общие для всех чатов. Рейтинг свой в каждом чате, общий виден в личке.
Победитель забирает банк и ⭐, проигравший теряет меньше.
Каждые 3 победы подряд — бонус до {STREAK_BONUS_CAP} 💰.
Нет хода за <b>{dur(TURN_TIMEOUT)}</b> — поражение. После поражения <b>{LOSS_CD} сек</b> нельзя предлагать игры.
Удалили сообщение с игрой — ничья.
🌀 Раз в месяц, 1-го числа в 00:00 МСК, наступает «вайб»: рейтинг и пули у всех сбрасываются до 100, топ-3 каждого чата получает медаль.</blockquote>
<i>Суммы: 500, 2к, всё. Топ — по чату (в личке выбираешь чат), история — в группе по чату.</i>""",
}


def help_kb(sec, owner, private):
    def b(key, text):
        return Btn(text=("● " if sec == key else "") + text, callback_data=f"h:{key}:{owner}")
    rows = [[b("duel", "🎯 Дуэль"), b("rr", "🔫 Рулетка")],
            [b("dice", "🎲 Кубик"), b("rps", "✊ КНБ")],
            [b("eco", "💰 Пули"), b("tx", "💸 Переводы")],
            [Btn(text="🎩 Шляпы", callback_data=f"ht:m:0:{owner}"), Btn(text="📖 Гайд", callback_data=f"gd:1:{owner}")],
            [Btn(text="🎡 Колесо", callback_data=f"wh:m:{owner}"), Btn(text="📦 Кейсы", callback_data=f"cs:m:{owner}")]]
    if not private:
        rows.append([b("main", "🏠 Меню")])
    else:
        rows.append([Btn(text="⚙️ Настройки", callback_data=f"s:open:{owner}:b")])
        if ctx.BOT_USERNAME:
            rows.append([Btn(text="➕ Добавить в группу", url=f"https://t.me/{ctx.BOT_USERNAME}?startgroup=true")])
        if sec != "pm":
            rows.append([Btn(text="‹ Назад", callback_data=f"h:pm:{owner}")])
        return kb(*rows)
    rows.append([close_btn(owner)])
    return kb(*rows)


@r.message(Cmd("меню", "menu", "start", "команды", "игра", args_for=("start",)))
async def help_cmd(m: Message, args: list):
    private = is_private(m.chat)
    if private and args and args[0] == "settings":
        return await open_settings(m)
    sec = "pm" if private else "main"
    await say(m, HELP[sec], markup=help_kb(sec, m.from_user.id, private))


@r.callback_query(F.data.startswith("h:"))
async def help_cb(c: CallbackQuery):
    _, sec, owner = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    private = is_private(c.message.chat)
    if private and sec == "main":
        sec = "pm"
    with suppress(TelegramBadRequest):
        await c.message.edit_text(HELP.get(sec, HELP["main"]), reply_markup=help_kb(sec, owner, private))
    await c.answer()
