import events as boost
from evlog import U, evt
import random
from datetime import datetime, timedelta

from aiogram.types import Message

from config import DIV, MSK
from core import Cmd, close_btn, kb, me, say
from ctx import r
from storage import store
from util import fmt

DAILY = {
    "d_play2": ("play", None, 2, 100, "Сыграй 2 игры"),
    "d_win1": ("win", None, 1, 150, "Выиграй 1 игру"),
    "d_duel": ("play", "duel", 1, 100, "Сыграй дуэль"),
    "d_rr": ("play", "rr", 1, 100, "Сыграй в рулетку"),
    "d_dice": ("play", "dice", 1, 100, "Сыграй в кубик"),
    "d_work": ("work", None, 1, 80, "Сходи на работу"),
    "d_bonus": ("bonus", None, 1, 60, "Забери ежедневный бонус"),
    "d_opp": ("opp", None, 2, 150, "Победи 2 разных игроков"),
    "d_play3": ("play", None, 3, 200, "Сыграй 3 игры"),
    "d_kinds": ("kinds", None, 3, 250, "Сыграй в 3 разных режимах"),
    "d_bet": ("bet", None, 1, 120, "Сыграй игру со ставкой"),
    "d_bigbet": ("bet100", None, 1, 200, "Сыграй со ставкой от 100 💰"),
    "d_earn": ("earn", None, 150, 180, "Выиграй на ставках 150 💰"),
    "d_elo": ("elo", None, 20, 150, "Набери 20 рейтинга"),
    "d_wduel": ("win", "duel", 1, 170, "Выиграй дуэль"),
    "d_wrr": ("win", "rr", 1, 170, "Выиграй в рулетке"),
    "d_wdice": ("win", "dice", 1, 170, "Выиграй в кубик"),
    "d_ttt": ("play", "ttt", 1, 100, "Сыграй в крестики-нолики"),
    "d_rps": ("play", "rps", 1, 100, "Сыграй в камень-ножницы-бумага"),
    "d_wttt": ("win", "ttt", 1, 170, "Выиграй в крестики-нолики"),
    "d_wrps": ("win", "rps", 1, 170, "Выиграй в камень-ножницы-бумагу"),
    "d_streak2": ("streak", None, 2, 220, "Победная серия из 2 игр"),
}
WEEKLY = {
    "w_play": ("play", None, 12, 500, "Сыграй 12 игр"),
    "w_win": ("win", None, 6, 700, "Выиграй 6 игр"),
    "w_duel": ("win", "duel", 4, 600, "Выиграй 4 дуэли"),
    "w_rr": ("win", "rr", 3, 600, "Выиграй 3 раза в рулетке"),
    "w_dice": ("win", "dice", 4, 600, "Выиграй 4 раза в кубик"),
    "w_streak": ("streak", None, 3, 800, "Победная серия из 3 игр"),
    "w_earn": ("earn", None, 600, 700, "Выиграй на ставках 600 💰"),
    "w_work": ("work", None, 5, 400, "Сходи на работу 5 раз"),
    "w_opp": ("opp", None, 4, 800, "Победи 4 разных игроков"),
    "w_ttt": ("win", "ttt", 4, 600, "Выиграй 4 раза в крестики-нолики"),
    "w_rps": ("win", "rps", 4, 600, "Выиграй 4 раза в камень-ножницы-бумагу"),
    "w_bet": ("bet", None, 5, 600, "Сыграй 5 игр со ставкой"),
    "w_winbet": ("winbet", None, 3, 800, "Выиграй 3 игры со ставкой"),
    "w_bigbet": ("bet100", None, 3, 800, "Сыграй 3 раза со ставкой от 100 💰"),
    "w_winkinds": ("winkinds", None, 3, 900, "Выиграй в 3 разных режимах"),
    "w_elo": ("elo", None, 60, 700, "Набери 60 рейтинга"),
    "w_bonus": ("bonus", None, 5, 400, "Забери бонус 5 раз"),
    "w_streak5": ("streak", None, 5, 1200, "Победная серия из 5 игр"),
    "w_earn2": ("earn", None, 1500, 1300, "Выиграй на ставках 1 500 💰"),
}
MONTHLY = {
    "m_play": ("play", None, 60, 2500, "Сыграй 60 игр"),
    "m_win": ("win", None, 30, 3500, "Выиграй 30 игр"),
    "m_streak": ("streak", None, 6, 3500, "Победная серия из 6 игр"),
    "m_earn": ("earn", None, 5000, 4000, "Выиграй на ставках 5 000 💰"),
    "m_work": ("work", None, 30, 2000, "Сходи на работу 30 раз"),
    "m_opp": ("opp", None, 10, 3800, "Победи 10 разных игроков"),
    "m_duel": ("win", "duel", 15, 3000, "Выиграй 15 дуэлей"),
    "m_rr": ("win", "rr", 10, 3000, "Выиграй 10 раз в рулетке"),
    "m_dice": ("win", "dice", 15, 3000, "Выиграй 15 раз в кубик"),
    "m_ttt": ("win", "ttt", 15, 3000, "Выиграй 15 раз в крестики-нолики"),
    "m_rps": ("win", "rps", 15, 3000, "Выиграй 15 раз в камень-ножницы-бумагу"),
    "m_bet": ("bet", None, 25, 3000, "Сыграй 25 игр со ставкой"),
    "m_winbet": ("winbet", None, 12, 3800, "Выиграй 12 игр со ставкой"),
    "m_bigbet": ("bet100", None, 10, 3800, "Сыграй 10 раз со ставкой от 100 💰"),
    "m_winkinds": ("winkinds", None, 3, 2500, "Выиграй в 3 разных режимах"),
    "m_elo": ("elo", None, 200, 3500, "Набери 200 рейтинга"),
    "m_bonus": ("bonus", None, 20, 1800, "Забери бонус 20 раз"),
    "m_earn2": ("earn", None, 15000, 6000, "Выиграй на ставках 15 000 💰"),
}
POOLS = {"d": DAILY, "w": WEEKLY, "m": MONTHLY}
PICK = 3


def period_ids():
    d = datetime.now(MSK)
    return {"d": d.strftime("%Y%m%d"), "w": d.strftime("%G-W%V"), "m": d.strftime("%Y%m")}


# какие счётчики двигает действие: одно действие засчитывается сразу в несколько заданий
ALSO = {
    "win": {"play"}, "bet": {"play"}, "bet100": {"bet", "play"}, "kinds": {"play"},
    "winbet": {"win", "bet", "play"}, "earn": {"winbet", "win", "bet", "play"},
    "elo": {"win", "play"}, "streak": {"win", "play"}, "opp": {"win", "play"},
    "winkinds": {"win", "play"},
}


def feeds(a, b):
    """Выполнение задания a сразу двигает прогресс задания b."""
    (ea, ka, *_), (eb, kb, *_) = a, b
    if ea == eb and ka == kb:
        return True
    if ea == eb:
        return kb is None
    if eb in ALSO.get(ea, ()) or eb == ea:
        return kb is None or kb == ka
    return False


def clash(a, b):
    return feeds(a, b) or feeds(b, a)


def pick_items(pool, rnd):
    keys = sorted(pool)
    rnd.shuffle(keys)
    chosen = []
    for k in keys:
        if all(not clash(pool[k], pool[c]) for c in chosen):
            chosen.append(k)
            if len(chosen) == PICK:
                return chosen
    return chosen + [k for k in keys if k not in chosen][:PICK - len(chosen)]


def roll(P):
    q = P["q"]
    ids = period_ids()
    for pk, pool in POOLS.items():
        cur = q.get(pk)
        if not isinstance(cur, dict) or cur.get("id") != ids[pk]:
            rnd = random.Random(f"{P['id']}:{pk}:{ids[pk]}")
            keys = pick_items(pool, rnd)
            q[pk] = {"id": ids[pk], "items": [{"k": k, "n": 0, "done": False} for k in keys]}


def qp(P, events):
    roll(P)
    completed = []
    for pk, pool in POOLS.items():
        for it in P["q"][pk]["items"]:
            df = pool.get(it["k"])
            if not df or it["done"]:
                continue
            ev, kind, target, reward, text = df
            for e, k, val in events:
                if (ev == "kinds" and e == "play") or (ev == "winkinds" and e == "win"):
                    ids = it.setdefault("s", [])
                    if k not in ids:
                        ids.append(k)
                    it["n"] = len(ids)
                elif e == "opp" and ev == "opp":
                    ids = it.setdefault("s", [])
                    if k not in ids:
                        ids.append(k)
                    it["n"] = len(ids)
                elif e == ev and (kind is None or kind == k):
                    it["n"] = max(it["n"], val) if ev == "streak" else it["n"] + val
            if it["n"] >= target:
                it["done"] = True
                reward = round(reward * boost.mult())
                P["coins"] += reward
                completed.append((text, reward))
                evt("quest", u=U(P.get("id")), text=text, reward=reward)
    return completed


def until(pk):
    now = datetime.now(MSK)
    if pk == "d":
        end = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    elif pk == "w":
        end = (now + timedelta(days=7 - now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        end = (now.replace(day=28) + timedelta(days=4)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    sec = int((end - now).total_seconds())
    d, h, mi = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    if d:
        return f"{d} дн. {h} ч"
    return f"{h} ч {mi} мин" if h else f"{max(1, mi)} мин"


def quest_text(P):
    parts = [f"📋 <b>ЗАДАНИЯ</b>\n{DIV}"]
    for pk, title, icon in (("d", "Ежедневные", "☀️"), ("w", "Еженедельные", "📅"), ("m", "Ежемесячные", "🗓")):
        lines = []
        for it in P["q"][pk]["items"]:
            df = POOLS[pk].get(it["k"])
            if not df:
                continue
            _, _, target, reward, text = df
            mark = "✅" if it["done"] else "▫️"
            lines.append(f"{mark} {text} · <b>{fmt(min(it['n'], target))}/{fmt(target)}</b> · +{fmt(reward)} 💰")
        parts.append(f"{icon} <b>{title}</b> · сброс через {until(pk)}\n<blockquote>" + "\n".join(lines) + "</blockquote>")
    parts.append("<i>Награда начисляется сразу, как выполнишь задание.</i>")
    return "\n".join(parts)


@r.message(Cmd("задания", "квесты", "квест", "задачи", "ежедневки", "quests"))
async def quests_cmd(m: Message, args: list):
    uid = m.from_user.id
    async with store.tx(("u", uid)) as t:
        P = t.w(("u", uid))
        roll(P)
        text = quest_text(P)
    await say(m, text, markup=kb([close_btn(uid)]))
