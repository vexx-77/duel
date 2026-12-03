import json
import os
import random
import re
import secrets
import time
from aiogram import F
from aiogram.filters import Filter
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from contextlib import suppress
from config import ADMIN_IDS, DIV, GLOBAL_DIR
import ctx
import events
from util import clean_name, day_hit, esc, fmt, hat_tag, is_junk_id
from storage import store
from core import ALL_CMDS, Cmd, close_btn, ensure, err, is_private, kb, mention, say, th
from pick import lookup_arg
from quests import qp
from evlog import C, U, evt
from hats import find as find_hat, PRICE as HAT_PRICES
from ctx import bot, r

BASE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rp")
CUSTOM_F = os.path.join(GLOBAL_DIR, "rp_custom.json")
PEND_F = os.path.join(GLOBAL_DIR, "rp_pending.json")
CUSTOM_PRICE = 5000
RP_CD = 5
DB = {"neutral": {}, "adult": {}, "paid": {}, "custom": {}}
INDEX = {}
PEND = {}
RPCD = {}


def jload(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def jsave(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, path)


def reload():
    for cat in ("neutral", "adult", "paid"):
        DB[cat] = jload(os.path.join(BASE, cat + ".json"), {})
    DB["custom"] = {k: {"c": [k], **v} for k, v in jload(CUSTOM_F, {}).items()}
    PEND.clear()
    PEND.update(jload(PEND_F, {}))
    INDEX.clear()
    for cat, d in DB.items():
        for key, e in d.items():
            for name in e["c"]:
                INDEX.setdefault(name.lower(), (cat, key))


reload()


def parse(text):
    parts = text.split()
    low = [p.lower() for p in parts]
    for n in range(min(4, len(parts)), 0, -1):
        hit = INDEX.get(" ".join(low[:n]))
        if hit:
            return hit, " ".join(parts[n:])
    return None, ""


def render(tpl, a, b, note=""):
    if note:
        tokens = tpl.split(" ")
        i = len(tokens)
        while i > 0 and not re.search(r"[A-Za-zА-Яа-яЁё0-9{}]", tokens[i - 1]):
            i -= 1
        tpl = " ".join(tokens[:i] + [esc(note)] + tokens[i:])
    return tpl.replace("{a}", a).replace("{b}", b)


ASK = ["Спросив", "Поинтересовавшись", "Уточнив", "Прищурившись и спросив", "Хитро спросив"]
SHOUT = ["Крикнув", "Рявкнув", "Выпалив", "Гаркнув", "Воскликнув"]
SAY = ["Сказав", "Произнеся", "Прошептав", "Бросив", "Заметив", "Добавив", "Буркнув", "Ухмыльнувшись и сказав",
       "Тихо произнеся", "Проронив"]


def speech(phrase):
    p = phrase.strip()
    tail = p.rstrip(")(").rstrip()
    pool = ASK if tail.endswith("?") else SHOUT if tail.endswith("!") else SAY
    return f"\n{random.choice(pool)} «{esc(p)}»"


class RpHit(Filter):
    async def __call__(self, m: Message):
        if not (m.text and m.reply_to_message):
            return False
        first_line, _, rest = m.text.partition("\n")
        phrase = " ".join(rest.split())
        hit, note = parse(first_line)
        if not hit or len(note) > 30 or len(note.split()) > 3 or BAD.search(note) \
                or len(phrase) > 128 or BAD.search(phrase):
            return False
        return {"rp": hit, "note": note, "say": phrase}


def eff(price):
    return events.discount(price)


@r.message(RpHit())
async def rp_use(m: Message, rp: tuple, note: str = "", say: str = ""):
    cat, key = rp
    e = DB[cat][key]
    rep = m.reply_to_message
    if is_private(m.chat) or not m.from_user or not rep.from_user or rep.from_user.is_bot or rep.forum_topic_created \
            or is_junk_id(rep.from_user.id) or rep.from_user.id == m.from_user.id:
        return
    uid, tid = m.from_user.id, rep.from_user.id
    g = await store.read(("g", m.chat.id))
    if cat == "adult" and not g["rp18"]:
        return
    if cat == "paid":
        me_row = await store.read(("u", uid))
        if key not in me_row["rp"]:
            return await err(m, f"это платная РП-команда — {fmt(eff(e['p']))} 💰. Купить: <code>купить рп {e['c'][0]}</code>")
    now = time.monotonic()
    if now - RPCD.get((uid, tid), -99) < RP_CD:
        with suppress(Exception):
            await bot.delete_message(m.chat.id, m.message_id)
        return
    RPCD[(uid, tid)] = now
    if len(RPCD) > 5000:
        for k in [k for k, v in RPCD.items() if now - v > RP_CD]:
            RPCD.pop(k, None)
    await ensure(rep.from_user, m.chat)
    ra, rb = await store.read(("u", uid)), await store.read(("u", tid))
    a = hat_tag(ra) + mention(uid, clean_name(m.from_user.full_name))
    b = hat_tag(rb) + mention(tid, clean_name(rep.from_user.full_name))
    text = render(e["t"], a, b, note) + (speech(say) if say else "")
    extra, done = "", []
    async with store.tx(("u", uid)) as t:
        P = t.w(("u", uid))
        if (ach := day_hit(P)):
            extra += f"\n{ach}"
        done = qp(P, [("rp", None, 1)])
    extra += "".join(f"\n🎯 «{tx}» · +{fmt(rw)} 💰" for tx, rw in done)
    evt("rp", u=U(m.from_user), to=U(rep.from_user), chat=C(m.chat), cmd=key)
    try:
        await bot.send_message(m.chat.id, text + extra, reply_to_message_id=rep.message_id, message_thread_id=th(m))
    except TelegramBadRequest:
        await bot.send_message(m.chat.id, text + extra, message_thread_id=th(m))


def first(e):
    return e["c"][0]


@r.message(Cmd("рп", "рп команды", "рп список", "rp", "рпшки"))
async def rp_list(m: Message, args: list):
    row = await store.read(("u", m.from_user.id))
    g = await store.read(("g", m.chat.id)) if not is_private(m.chat) else None
    q = lambda body: f"<blockquote expandable>{body}</blockquote>"
    paid = [f"{'✅' if k in row['rp'] else '🔒'} {first(e)} — {fmt(eff(e['p']))} 💰" for k, e in DB["paid"].items()]
    mine = ["\n<b>Свои, от игроков:</b>\n" + ", ".join(list(DB["custom"])[:60])] if DB["custom"] else []
    adult = ", ".join(first(e) for e in DB["adult"].values()) if g and g["rp18"] else \
        "<i>В этом чате 18+ выключено — включает админ бота в настройках группы.</i>"
    head = (f"🎭 <b>РП-КОМАНДЫ</b>\n{DIV}\n"
            "Ответь на сообщение игрока и напиши команду — бот ответит на него. "
            "Можно дописать пару слов: <code>выебать жестко</code>.\n\n"
            f"🙂 <b>Обычные</b> · {len(DB['neutral'])}\n" + q(", ".join(first(e) for e in DB["neutral"].values())) +
            f"\n💎 <b>Платные и свои</b>\n" + q("\n".join(paid) + "\n<i>Купить: <code>купить рп имя</code></i>" + "".join(mine)))
    foot = (f"\n<i>Своя команда: <code>создать рп слово | &lt;my-name&gt; сделал что-то с &lt;target-name&gt; 🙂</code> — "
            f"{fmt(eff(CUSTOM_PRICE))} 💰, после проверки админом.</i>")
    adult_head = f"🔞 <b>18+</b> · {len(DB['adult'])}\n" if g and g["rp18"] else "🔞 <b>18+</b>\n"
    adult_q = adult_head + q(adult)
    mk = kb([close_btn(m.from_user.id)])
    if len(head + adult_q + foot) <= 3900:
        return await say(m, head + adult_q + foot, ttl=0, markup=mk)
    await say(m, head + foot, ttl=0, markup=mk)
    await say(m, adult_q[:3990], ttl=0, markup=mk)


def find_paid(words):
    name = " ".join(words).lower()
    for k, e in DB["paid"].items():
        if name in [c.lower() for c in e["c"]]:
            return k, e
    return None, None


@r.message(Cmd("купить рп", args=True))
async def rp_buy(m: Message, args: list):
    key, e = find_paid(args)
    if not e:
        return await err(m, "не нашёл такую платную команду, список — <code>рп</code>.")
    price = eff(e["p"])
    res = None
    async with store.tx(("u", m.from_user.id)) as t:
        P = t.r(("u", m.from_user.id))
        if key in P["rp"]:
            res = "уже куплена"
        elif P["coins"] < price:
            res = f"не хватает пуль — нужно {fmt(price)} 💰, у тебя {fmt(P['coins'])} 💰"
        else:
            p = t.w(("u", m.from_user.id))
            p["coins"] -= price
            p["rp"].append(key)
    if res:
        return await err(m, res)
    await say(m, f"🎭 Куплено: <code>{e['c'][0]}</code> за {fmt(price)} 💰. Ответь им на сообщение игрока!")


def target_of(m, args):
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not is_private(m.chat):
        return rep.from_user.id, clean_name(rep.from_user.full_name), args
    rest = []
    tid = None
    for a in args:
        h = lookup_arg(a)
        if h and tid is None:
            tid = h
        else:
            rest.append(a)
    return (tid, None, rest) if tid else (None, None, args)


@r.message(Cmd("подарить рп", args=True))
async def rp_gift(m: Message, args: list):
    tid, tname, rest = target_of(m, args)
    key, e = find_paid(rest)
    if not tid or not e:
        return await err(m, "формат: <code>подарить рп обожествить</code> ответом на сообщение игрока или с @ником.")
    if tid == m.from_user.id or is_junk_id(tid):
        return await err(m, "так подарить нельзя.")
    price = eff(e["p"])
    res = None
    async with store.tx(("u", m.from_user.id), ("u", tid)) as t:
        P, T = t.r(("u", m.from_user.id)), t.r(("u", tid))
        if key in T["rp"]:
            res = "у этого игрока такая команда уже есть."
        elif P["coins"] < price:
            res = f"не хватает пуль — нужно {fmt(price)} 💰, у тебя {fmt(P['coins'])} 💰"
        else:
            t.w(("u", m.from_user.id))["coins"] -= price
            t.w(("u", tid))["rp"].append(key)
            tname = T["name"]
    if res:
        return await err(m, res)
    await say(m, f"🎁 Подарок для <b>{esc(tname)}</b>: РП-команда <code>{e['c'][0]}</code> ({fmt(price)} 💰).")


@r.message(Cmd("подарить шляпу", args=True))
async def hat_gift(m: Message, args: list):
    tid, tname, rest = target_of(m, args)
    hat = find_hat(rest[0]) if rest else None
    if not tid or not hat or hat not in HAT_PRICES:
        return await err(m, "формат: <code>подарить шляпу 👑</code> ответом на сообщение игрока или с @ником.")
    if tid == m.from_user.id or is_junk_id(tid):
        return await err(m, "так подарить нельзя.")
    price = eff(HAT_PRICES[hat])
    res = None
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
    await say(m, f"🎁 Подарок для <b>{esc(tname)}</b>: шляпа {hat} ({fmt(price)} 💰). Надеть — <code>купить шляпу</code> в личке.")


BAD = re.compile(r"(https?:|www\.|t\.me|@|://|tg:|\.(?:com|ru|org|me)\b)", re.I)


@r.message(Cmd("создать рп", args=True, long=True))
async def rp_create(m: Message, args: list):
    if not ADMIN_IDS:
        return await err(m, "создание своих команд сейчас недоступно.")
    parts = (m.text or "").split(None, 2)
    body = parts[2] if len(parts) > 2 else ""
    if "|" not in body:
        return await err(m, "формат: <code>создать рп слово | &lt;my-name&gt; делает что-то с &lt;target-name&gt; 🙂</code>")
    name, text = (x.strip() for x in body.split("|", 1))
    name = " ".join(name.lower().split())
    if not re.fullmatch(r"[а-яёa-z0-9 ]{2,20}", name):
        return await err(m, "название команды: 2–20 символов, буквы и цифры.")
    if name in INDEX or name in ALL_CMDS or any(v["n"] == name for v in PEND.values()):
        return await err(m, "такое название уже занято.")
    if text.count("<my-name>") != 1 or text.count("<target-name>") != 1 or len(text) > 100 or BAD.search(text):
        return await err(m, "в тексте должны быть ровно по одному <code>&lt;my-name&gt;</code> и "
                            "<code>&lt;target-name&gt;</code>, не длиннее 100 символов, без ссылок и @.")
    tpl = esc(text.replace("<my-name>", "\x00A").replace("<target-name>", "\x00B")) \
        .replace("\x00A", "{a}").replace("\x00B", "{b}")
    price = eff(CUSTOM_PRICE)
    res = None
    async with store.tx(("u", m.from_user.id)) as t:
        P = t.r(("u", m.from_user.id))
        if P["coins"] < price:
            res = f"не хватает пуль — нужно {fmt(price)} 💰, у тебя {fmt(P['coins'])} 💰"
        else:
            t.w(("u", m.from_user.id))["coins"] -= price
    if res:
        return await err(m, res)
    pid = secrets.token_urlsafe(5)
    PEND[pid] = {"o": m.from_user.id, "n": name, "t": tpl, "p": price, "ts": time.time(),
                 "chat": m.chat.id, "mid": m.message_id, "thr": th(m), "who": clean_name(m.from_user.full_name)}
    jsave(PEND_F, PEND)
    evt("rp_create", u=U(m.from_user), chat=C(m.chat), name=name, text=tpl)
    await say(m, "🎭 Команда отправлена на проверку админу. Если её не одобрят, пули вернутся.")
    for aid in ADMIN_IDS:
        with suppress(Exception):
            await bot.send_message(aid, pend_text(pid), reply_markup=pend_kb(pid))


def pend_text(pid):
    p = PEND[pid]
    row = store.gidx.get(p["o"]) or {}
    sample = p["t"].replace("{a}", "<b>Иван</b>").replace("{b}", "<b>Пётр</b>")
    return (f"🎭 <b>Новая РП-команда</b>\nАвтор: {esc(row.get('name') or p['o'])} ({p['o']})\n"
            f"Команда: <code>{p['n']}</code>\nПример: {sample}")


def pend_kb(pid):
    return kb([Btn(text="✅ Одобрить", callback_data=f"rpm:ok:{pid}"), Btn(text="❌ Отклонить", callback_data=f"rpm:no:{pid}")])


@r.callback_query(F.data.startswith("rpm:"))
async def rp_mod(c: CallbackQuery):
    _, act, pid = c.data.split(":")
    if c.from_user.id not in ADMIN_IDS:
        return await c.answer("Только для админа", show_alert=True)
    p = PEND.pop(pid, None)
    if not p:
        with suppress(TelegramBadRequest):
            await c.message.edit_text("Заявка уже обработана")
        return await c.answer()
    jsave(PEND_F, PEND)
    if act == "ok" and p["n"] not in INDEX:
        cur = jload(CUSTOM_F, {})
        cur[p["n"]] = {"t": p["t"], "o": p["o"]}
        jsave(CUSTOM_F, cur)
        reload()
        note = "Одобрено"
    else:
        async with store.tx(("u", p["o"])) as t:
            t.w(("u", p["o"]))["coins"] += p["p"]
        note = "Отклонено"
    evt("rp_mod", u=U(c.from_user), action=note, name=p["n"])
    word = "одобрили" if note == "Одобрено" else "отклонили"
    try:
        await bot.send_message(p["o"], f"Вашу РП-команду «<code>{p['n']}</code>» {word}." +
                               ("" if note == "Одобрено" else f" {fmt(p['p'])} 💰 возвращены."))
    except Exception:
        with suppress(Exception):
            await bot.send_message(p["chat"], f"{mention(p['o'], p.get('who') or 'Игрок')} вашу РП-команду «<code>{p['n']}</code>» {word}.",
                                   reply_to_message_id=p["mid"], message_thread_id=p.get("thr"))
    with suppress(TelegramBadRequest):
        await c.message.edit_text(f"{note}: <code>{p['n']}</code>")
    await c.answer(note)


@r.message(Cmd("админка", "admin", "удалить рп", args=True))
async def admin_cmd(m: Message, args: list):
    if m.from_user.id not in ADMIN_IDS or not is_private(m.chat):
        return
    if (m.text or "").lower().startswith("удалить рп"):
        name = " ".join(args).lower()
        cur = jload(CUSTOM_F, {})
        if cur.pop(name, None) is None:
            return await say(m, "Такой своей команды нет.")
        jsave(CUSTOM_F, cur)
        reload()
        return await say(m, f"Удалено: {name}")
    for pid in PEND:
        await bot.send_message(m.chat.id, pend_text(pid), reply_markup=pend_kb(pid))
    await say(m, f"🛠 <b>Админка</b>\nЗаявок на модерации: <b>{len(PEND)}</b>\nСвоих команд: <b>{len(DB['custom'])}</b>\n"
                 "Удалить свою: <code>удалить рп слово</code>", ttl=0)
