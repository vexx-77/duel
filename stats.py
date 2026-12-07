import asyncio
import json
import os
import time
from collections import Counter
from contextlib import suppress
from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message
from config import ADMIN_IDS, DATA_DIR, DIV, GAMES, GROUPS_DIR, NOT_YOURS, USERS_DIR
from core import Cmd, close_btn, is_private, kb, public_name, say
from ctx import r
import usage
from social import user_chats
from storage import store
from util import esc, fmt, fmt_dt, is_junk_id

H, D = 3600, 86400
CACHE = {"t": 0.0, "v": None}
SKIP = ("won", "lost")
MED = ["🥇", "🥈", "🥉"]


def kinds_line(c):
    parts = [f"{GAMES[k][0]} {GAMES[k][2]}: <b>{n}</b>" for k, n in c.most_common() if k in GAMES]
    return "\n".join(parts) or "—"


def periods(times, now):
    return [sum(1 for t in times if t >= now - x) for x in (D, 7 * D)]


async def group_text(gid, uid):
    g = await store.read(("g", gid))
    gr = await store.group_ratings(gid)
    now, hist = time.time(), g["history"]
    act = {x: set() for x in (D, 7 * D, 30 * D)}
    kinds, cnt, bets, turnover, draws = Counter(), Counter(), 0, 0, 0
    for e in hist:
        kinds[e.get("k")] += 1
        draws += not e.get("w")
        if e.get("s"):
            bets += 1
            turnover += e["s"] * 2 if e.get("w") else 0
        for p in (e.get("a"), e.get("b")):
            if p and not is_junk_id(p):
                cnt[p] += 1
                for x in act:
                    if e["t"] >= now - x:
                        act[x].add(p)
    d1, d7 = periods([e["t"] for e in hist], now)
    played = sum(1 for v in gr.values() if v[1])
    top = []
    for n, (pid, c) in enumerate(cnt.most_common(3)):
        top.append(f"{MED[n]} {public_name(await store.read(('u', pid)))} — <b>{c}</b>")
    mine = cnt.get(uid, 0)
    title = esc(g["title"] or f"Чат {gid}")
    return (f"📊 <b>СТАТИСТИКА ЧАТА</b> · {title}\n{DIV}\n"
            f"<blockquote>👥 <b>Игроки</b>\n"
            f"Зарегистрировано: <b>{len(gr)}</b>\n"
            f"Играли хотя бы раз: <b>{played}</b>\n"
            f"Активны за сутки: <b>{len(act[D])}</b> · за неделю: <b>{len(act[7 * D])}</b> · за месяц: <b>{len(act[30 * D])}</b></blockquote>\n"
            f"<blockquote>🎮 <b>Игры</b>\n"
            f"Всего: <b>{len(hist)}</b> · за сутки: <b>{d1}</b> · за неделю: <b>{d7}</b>\n"
            f"{kinds_line(kinds)}\n"
            f"🤝 Ничьих: <b>{draws}</b>\n"
            f"💰 Со ставкой: <b>{bets}</b> · оборот: <b>{fmt(turnover)}</b></blockquote>\n"
            + ("🔥 <b>Больше всех игр:</b>\n" + "\n".join(top) + "\n" if top else "")
            + f"📍 Твоих игр здесь: <b>{mine}</b>\n"
            f"📅 Бот в чате с <b>{fmt_dt(g['created'])}</b> МСК")


def scan_bot():
    now = time.time()
    u = Counter()
    act = {x: 0 for x in (D, 7 * D, 30 * D)}
    coins, top_players = 0, []
    for fn in os.listdir(USERS_DIR):
        if not (fn.startswith("user_") and fn.endswith(".json")):
            continue
        try:
            with open(os.path.join(USERS_DIR, fn), encoding="utf-8") as f:
                x = json.load(f)
        except (OSError, ValueError):
            continue
        uid = x.get("id") or 0
        if is_junk_id(uid):
            continue
        games = sum(int(v or 0) for k, v in (x.get("stats") or {}).items() if k not in SKIP)
        b, w = bool(x.get("last_daily")), bool(x.get("last_work"))
        u["all"] += 1
        u["played"] += games > 0
        u["bonus"] += b
        u["work"] += w
        u["uniq"] += games > 0 or b or w
        u["ban"] += bool(x.get("ban"))
        coins += int(x.get("coins") or 0)
        cr = x.get("created") or 0
        u["new1"] += cr >= now - D
        u["new7"] += cr >= now - 7 * D
        last = max([x.get("last_daily") or 0, x.get("last_work") or 0,
                    *[e.get("t", 0) for e in (x.get("history") or [])[-1:]]])
        for k in act:
            act[k] += last >= now - k
        if games:
            top_players.append((games, uid))
    gcount, gone, g1, g7, profiles, afk, hidden = 0, 0, 0, 0, 0, 0, 0
    kinds, total, t1, t7, bets, draws = Counter(), 0, 0, 0, 0, 0
    tops = []
    for fn in os.listdir(GROUPS_DIR):
        if not (fn.startswith("group_") and fn.endswith(".json")):
            continue
        try:
            gid = int(fn[6:-5])
            with open(os.path.join(GROUPS_DIR, fn), encoding="utf-8") as f:
                g = json.load(f)
        except (OSError, ValueError):
            continue
        hist = g.get("history") or []
        ts = [e.get("t", 0) for e in hist]
        last = max([g.get("act") or 0, *ts[-1:]])
        if g.get("gone") and now - (g.get("gone_t") or last) > 3 * D:
            hidden += 1  # бота удалили больше 3 дней назад — в статистику не входит (база остаётся)
            continue
        gcount += 1
        gone += bool(g.get("gone"))
        afk += (not g.get("gone")) and now - last > 7 * D
        a1, a7 = periods(ts, now)
        g1 += a1 > 0
        g7 += a7 > 0
        total += len(hist)
        t1 += a1
        t7 += a7
        for e in hist:
            kinds[e.get("k")] += 1
            draws += not e.get("w")
            bets += bool(e.get("s"))
        d = os.path.join(DATA_DIR, f"group_{gid}")
        n = len([x for x in os.listdir(d) if x.startswith("user_")]) if os.path.isdir(d) else 0
        profiles += n
        if not g.get("gone") and now - last <= 7 * D:
            tops.append((len(hist), n, g.get("title") or f"Чат {gid}", False))
    tops.sort(key=lambda x: -x[0])
    top_players.sort(reverse=True)
    return dict(u=u, act=act, coins=coins, g=(gcount, gone, g1, g7, profiles, afk, hidden), games=(total, t1, t7, bets, draws),
                kinds=kinds, tops=tops[:5], players=top_players[:5])


async def bot_text():
    if not CACHE["v"] or time.time() - CACHE["t"] > 60:
        CACHE["v"], CACHE["t"] = await asyncio.to_thread(scan_bot), time.time()
    s = CACHE["v"]
    u, a = s["u"], s["act"]
    gc, gone, g1, g7, prof, afk, hidden = s["g"]
    total, t1, t7, bets, draws = s["games"]
    tg = [f"{MED[n] if n < 3 else '▫️'} {esc(t)} — <b>{c}</b> игр · игроков: {p}" + (" · ушёл" if off else "")
          for n, (c, p, t, off) in enumerate(s["tops"])]
    pl = []
    for n, (c, pid) in enumerate(s["players"]):
        pl.append(f"{MED[n] if n < 3 else '▫️'} {public_name(await store.read(('u', pid)))} — <b>{c}</b>")
    return (f"🤖 <b>СТАТИСТИКА БОТА</b>\n{DIV}\n"
            f"<blockquote>👥 <b>Игроки</b>\n"
            f"Всего в базе: <b>{u['all']}</b>\n"
            f"Уникальных активных: <b>{u['uniq']}</b>\n"
            f"├ играли: <b>{u['played']}</b> · бонус: <b>{u['bonus']}</b> · работа: <b>{u['work']}</b>\n"
            f"└ за сутки: <b>{a[D]}</b> · за неделю: <b>{a[7 * D]}</b> · за месяц: <b>{a[30 * D]}</b>\n"
            f"Новых: за сутки <b>{u['new1']}</b> · за неделю <b>{u['new7']}</b>\n"
            f"В бане бота: <b>{u['ban']}</b>\n"
            f"💰 Пуль в обороте: <b>{fmt(s['coins'])}</b></blockquote>\n"
            f"<blockquote>💬 <b>Группы</b>\n"
            f"Бот в чате: <b>{gc - gone}</b>\n"
            f"├ живые: <b>{gc - gone - afk}</b> · 😴 афк (7+ дней тишины): <b>{afk}</b>\n"
            f"└ с играми за сутки: <b>{g1}</b> · за неделю: <b>{g7}</b>\n"
            f"Недавно удалили бота (до 3 дней): <b>{gone}</b>\n"
            f"Профилей в группах: <b>{prof}</b>\n"
            f"<i>Скрыто давно удалённых: {hidden} (в базе остаются)</i></blockquote>\n"
            f"<blockquote>🎮 <b>Игры</b>\n"
            f"Всего: <b>{total}</b> · за сутки: <b>{t1}</b> · за неделю: <b>{t7}</b>\n"
            f"{kinds_line(s['kinds'])}\n"
            f"🤝 Ничьих: <b>{draws}</b> · 💰 со ставкой: <b>{bets}</b></blockquote>\n"
            + ("🏆 <b>Топ живых групп по играм:</b>\n" + "\n".join(tg) + "\n" if tg else "")
            + ("🔥 <b>Больше всех игр:</b>\n" + "\n".join(pl) if pl else ""))


def cmd_text():
    today, week = usage.window(1), usage.window(7)
    rows = sorted(usage.TOTAL.items(), key=lambda x: -x[1])[:25]
    body = [f"<code>{c}</code> — сегодня <b>{today.get(c, 0)}</b> · 7 дн <b>{week.get(c, 0)}</b> · всего <b>{n}</b>"
            for c, n in rows] or ["<i>пока пусто</i>"]
    return (f"📈 <b>ИСПОЛЬЗОВАНИЕ КОМАНД</b>\n{DIV}\nСинонимы считаются вместе, без учёта уникальности.\n"
            f"<blockquote expandable>" + "\n".join(body) + "</blockquote>")


def tabs(owner, admin, bot_tab, many, cmd_tab=False):
    rows = []
    if admin:
        rows.append([Btn(text=("● " if bot_tab else "") + "🤖 Бот", callback_data=f"st:{owner}:bot"),
                     Btn(text=("● " if not bot_tab and not cmd_tab else "") + "💬 Чаты", callback_data=f"st:{owner}:0"),
                     Btn(text=("● " if cmd_tab else "") + "📈 Команды", callback_data=f"st:{owner}:cmd")])
    if many and not bot_tab and not cmd_tab:
        rows.append([Btn(text="‹ К чатам", callback_data=f"st:{owner}:0")])
    rows.append([close_btn(owner)])
    return kb(*rows)


async def render(uid, target):
    admin = uid in ADMIN_IDS
    chats = await user_chats(uid)
    if target == "bot" and admin:
        return await bot_text(), tabs(uid, admin, True, False)
    if target == "cmd" and admin:
        return cmd_text(), tabs(uid, admin, False, False, True)
    if not chats:
        return "📊 Ты пока не играл ни в одном чате — статистика появится после первой игры в группе.", tabs(uid, admin, False, False)
    if target in ("0", "") and len(chats) > 1:
        rows = [[Btn(text=t[:32], callback_data=f"st:{uid}:{gid}")] for gid, t in chats]
        head = [[Btn(text="🤖 Бот", callback_data=f"st:{uid}:bot"), Btn(text="● 💬 Чаты", callback_data=f"st:{uid}:0"),
                 Btn(text="📈 Команды", callback_data=f"st:{uid}:cmd")]] if admin else []
        return "📊 <b>СТАТИСТИКА</b>\nВыбери чат:", kb(*head, *rows, [close_btn(uid)])
    gid = chats[0][0] if target in ("0", "") or not target.lstrip("-").isdigit() else int(target)
    if gid not in [c[0] for c in chats]:
        gid = chats[0][0]
    return await group_text(gid, uid), tabs(uid, admin, False, len(chats) > 1)


@r.message(Cmd("статистика", "стата", "stats"))
async def stats_cmd(m: Message, args: list):
    uid = m.from_user.id
    if not is_private(m.chat):
        return await say(m, await group_text(m.chat.id, uid), markup=kb([close_btn(uid)]))
    text, mk = await render(uid, "bot" if uid in ADMIN_IDS else "0")
    await say(m, text, markup=mk)


@r.callback_query(F.data.startswith("st:"))
async def stats_cb(c: CallbackQuery):
    _, owner, target = c.data.split(":")
    if c.from_user.id != int(owner):
        return await c.answer(NOT_YOURS, show_alert=True)
    if not is_private(c.message.chat):
        return await c.answer()
    text, mk = await render(int(owner), target)
    with suppress(TelegramBadRequest):
        await c.message.edit_text(text, reply_markup=mk)
    await c.answer()
