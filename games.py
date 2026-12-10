import asyncio
import itertools
import logging
import random
import re
import secrets
import time
from aiogram import F
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError, TelegramRetryAfter
from aiogram.types import CallbackQuery, InlineKeyboardButton as Btn, Message, ReplyParameters
from contextlib import suppress
from dataclasses import dataclass, field
import ctx
import events
from config import BOT_NAME, CANCEL_TTL, CHALLENGE_TIMEOUT, DICE_ANIM, DICE_FAIR, DICE_TIMEOUT, DIV, DUEL_AIM, DUEL_CHANCE, DUEL_DRAW_AT, DUEL_FIRST_SHOT, DUEL_LONG_AT, DUEL_MAX_AIM, DUEL_MISS, ELO_K, ELO_SCALE, FLEE_CONFIRM, GAMES, LOSS_CD, LOSS_RATIO, REFUSE_CD, NOT_YOURS, PENDING_TTL, PERSONAL_HISTORY_MAX, RESULT_TTL, RR_CHAMBERS, RR_SPINS, STAT_COLS, STREAK_BONUS_CAP, TURN_TIMEOUT, WATCH_EVERY
from util import clean_name, clean_note, day_hit, day_step, dur, esc, fmt, give_ach, left
from storage import store
from core import NOTE_OK, Cmd, _del, split_cmd, ban_of, ban_plate, bg, ensure, err, is_private, kb, me, mention, parse_amount, say, schedule, th, track, unschedule
from quests import qp
from units import plural
from evlog import C, U, evt
from pick import PICK_HANDLERS, lookup_arg, is_amount, resolve_user
from ctx import bot, r


@dataclass
class Game:
    id: int
    kind: str
    chat: int
    a: int
    an: str
    b: int | None
    bn: str | None
    stake: int
    msg: int = 0
    cmd: int = 0
    thread: int | None = None
    state: str = "wait"
    turn: int = 0
    rnd: int = 0
    ra: int = 0
    rb: int = 0
    ver: int = 0
    aim: dict = field(default_factory=dict)
    bullet: int = 0
    pulls: int = 0
    spins: dict = field(default_factory=dict)
    must_self: bool = False
    dice: dict = field(default_factory=dict)
    dice_msgs: list = field(default_factory=list)
    result: list = field(default_factory=list)
    nudges: list = field(default_factory=list)
    solo: bool = False
    pick: dict = field(default_factory=dict)
    reveal: str = ""
    score: dict = field(default_factory=dict)
    flee: dict = field(default_factory=dict)
    note: str = ""  # комментарий к вызову (уже безопасный HTML)
    first: int = 0  # кто ходит первым (случайно) — он выше в списке
    red: int = 0  # кто 🔴, второй 🔵 (случайно)
    shown: str = ""
    bonus: dict = field(default_factory=dict)
    log: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    def other(self, u):
        return self.b if u == self.a else self.a

    def name(self, u):
        return self.an if u == self.a else self.bn

    def m(self, u):
        return mention(u, self.name(u))

    def title(self):
        e, t, _ = GAMES[self.kind]
        return f"{e} <b>{t}</b>"



OFFER = [
    "{m}, пока никто не откликнулся. Может, сыграем с тобой вдвоём?",
    "{m}, желающих нет, зато есть я. Составить компанию?",
    "{m}, вызов остался без ответа. Могу занять место соперника.",
    "{m}, тишина в чате. Давай я побуду твоим противником?",
    "{m}, четыре минуты ожидания — это много. Сыграю с тобой, если хочешь.",
]
OFFER_AT = 240


GAMES_LIVE: dict[int, Game] = {}
BUSY: dict[int, int] = {}
LAST_LOSS: dict[int, float] = {}
SEQ = itertools.count(1)


def duel_chance(g: Game, u):
    base = DUEL_FIRST_SHOT if g.rnd == 0 else DUEL_CHANCE
    return min(100, base + DUEL_AIM * g.aim.get(u, 0) + g.bonus.get(u, 0))


def rr_left(g: Game):
    return RR_CHAMBERS - g.pulls


def rr_drum(g: Game):
    return " ".join(["○"] * g.pulls + ["●"] * rr_left(g))


def rr_spin(g: Game):
    g.bullet = random.randrange(RR_CHAMBERS)
    g.pulls = 0


def rr_pull(g: Game) -> bool:
    if g.pulls == g.bullet:
        return True
    g.pulls += 1
    return False


RPS = ["🪨", "✂️", "📄"]
RPS_NAME = ["камень", "ножницы", "бумага"]
RPS_WINS = 2
REVEAL = 3


def order(g: Game):
    f = g.first or g.a
    return [f, g.b if f == g.a else g.a]


def col(g: Game, u):
    return "🔴" if u == (g.red or g.a) else "🔵"


def set_order(g: Game):
    """Первый ход и цвет определяются случайно, а не по тому, кто бросил вызов."""
    g.first = random.choice([g.a, g.b])
    g.red = random.choice([g.a, g.b])
    g.turn = g.first


def rps_idle(g: Game):
    return [u for u in (g.a, g.b) if u not in g.pick]


def player_line(g: Game, u, color):
    if g.solo:
        rating = None
    else:
        rating = g.ra if u == g.a else g.rb
    extra = ""
    if g.kind == "rr" and g.state == "fight" and g.spins.get(u, 0):
        extra = " · 🔄"
    if g.kind == "dice" and u in g.dice:
        extra = f" · 🎲 <b>{g.dice[u]}</b>"
    if g.kind == "rps":
        extra = f" · 🏆 <b>{g.score.get(u, 0)}</b>" + (" · ✅" if u in g.pick else " · ⏳")
    star = f" · ⭐{rating}" if rating is not None else ""
    return f"{color} {g.m(u)}{star}{extra}"


def head_line(g: Game):
    if g.solo:
        return f"{g.title()} · 🤖 тренировка"
    if not g.stake:
        return f"{g.title()} · ⭐ на рейтинг"
    bank = g.stake * 2 if g.state != "wait" else g.stake
    return f"{g.title()} · 💰 <b>{fmt(bank)} {plural(bank)}</b>"


def game_text(g: Game):
    if g.state == "wait":
        tgt = mention(g.b, g.bn) if g.b else "<i>любой желающий</i>"
        st = f"💰 Ставка: <b>{fmt(g.stake)} {plural(g.stake)}</b>" if g.stake else "⭐ Ставка: только рейтинг"
        fair = f"\n{DICE_FAIR}" if g.kind == "dice" else ""
        return (f"{g.title()}\n{DIV}\n"
                f"{mention(g.a, g.an)} бросает вызов\n"
                + (f"<blockquote>Комментарий: «{g.note}»</blockquote>\n" if g.note else "") +
                f"<blockquote>Соперник: {tgt}\n{st}{fair}</blockquote>\n"
                f"⏱ На ответ <b>{dur(CHALLENGE_TIMEOUT)}</b>")
    if g.state == "done":
        parts = [head_line(g), DIV, *g.result]
        if g.log:
            parts.append("<blockquote expandable>" + "\n".join(g.log[-30:]) + "</blockquote>")
        return "\n".join(parts)
    parts = [head_line(g), DIV, *[player_line(g, u, col(g, u)) for u in order(g)], *([f"<blockquote>Комментарий: «{g.note}»</blockquote>"] if g.note else []), DIV]
    if g.kind == "rps" and g.reveal:
        parts += [g.reveal]
        if g.log:
            parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
        return "\n".join(parts)
    if g.kind == "rps":
        parts += [f"✊ <b>Раунд {g.rnd + 1}</b> · до {RPS_WINS} побед", "Выбирай тайно — ничья переигрывается"]
        if g.log:
            parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
        parts.append(f"⏱ <b>{dur(TURN_TIMEOUT)}</b> на выбор")
        return "\n".join(parts)
    if g.kind == "dice":
        parts += ["🎲 <b>Кубики летят…</b>", DICE_FAIR]
        if g.log:
            parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
        return "\n".join(parts)
    if g.kind == "duel":
        parts += [f"👉 <b>Ход: {g.m(g.turn)}</b>", f"🎯 Шанс попадания: <b>{duel_chance(g, g.turn)}%</b>"]
        if g.bonus.get(g.turn):
            parts.append(f"📈 Дуэль затянулась: <b>+{g.bonus[g.turn]}%</b> к шансу")
    else:
        parts.append(f"🛢 {rr_drum(g)}")
        if g.must_self:
            parts.append(f"👉 <b>{g.m(g.turn)}: выстрел в себя</b>")
        else:
            parts.append(f"👉 <b>Револьвер у {g.m(g.turn)}</b>")
        parts.append(f"🎰 Патрон в одном из <b>{rr_left(g)}</b> гнёзд")
    if g.log:
        parts.append("<blockquote>" + "\n".join(g.log[-4:]) + "</blockquote>")
    parts.append(f"⏱ <b>{dur(TURN_TIMEOUT)}</b> на ход")
    return "\n".join(parts)


def game_kb(g: Game):
    if g.state == "wait":
        return kb([Btn(text="✅ Принять", callback_data=f"g:acc:{g.id}"),
                   Btn(text="✖️ Отказаться" if g.b else "✖️ Отменить", callback_data=f"g:no:{g.id}")])
    if g.state != "fight":
        return None
    if g.kind == "duel":
        aim_row = [Btn(text=f"🔭 Прицелиться +{DUEL_AIM}%", callback_data=f"g:aim:{g.id}")] \
            if g.aim.get(g.turn, 0) < DUEL_MAX_AIM else []
        return kb([Btn(text=f"🎯 Выстрел · {duel_chance(g, g.turn)}%", callback_data=f"g:shot:{g.id}")],
                  aim_row,
                  *([[Btn(text="🤝 Объявить ничью", callback_data=f"g:draw:{g.id}")]] if g.rnd >= DUEL_DRAW_AT else []),
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    if g.kind == "dice":
        return None
    flee = [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")]
    if g.kind == "rps":
        if g.reveal:
            return None
        return kb([Btn(text=f"{RPS[i]} {RPS_NAME[i].capitalize()}", callback_data=f"g:r{i}:{g.id}") for i in range(3)], flee)
    spin_row = [Btn(text="🔄 Крутануть барабан", callback_data=f"g:spin:{g.id}")] \
        if g.spins.get(g.turn, 0) else []
    if g.must_self:
        return kb([Btn(text="🫵 Выстрелить в себя", callback_data=f"g:self:{g.id}")],
                  spin_row,
                  [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])
    return kb([Btn(text="🎯 В соперника", callback_data=f"g:opp:{g.id}"),
               Btn(text="🫵 В себя", callback_data=f"g:self:{g.id}")],
              spin_row,
              [Btn(text="🏳 Сдаться", callback_data=f"g:flee:{g.id}")])


def is_gone(e):
    s = str(e).lower()
    return "message to edit not found" in s or "message_id_invalid" in s or "message not found" in s


async def redraw(g: Game):
    for _ in range(4):
        text = game_text(g)
        try:
            await bot.edit_message_text(text, chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))
            g.shown = text
            return
        except TelegramRetryAfter as e:
            await asyncio.sleep(min(e.retry_after, 10) + 0.2)
        except TelegramBadRequest as e:
            if "not modified" in str(e).lower():
                g.shown = text
            elif is_gone(e) and g.state != "done":
                bg(void_game(g))
            else:
                logging.error("Не удалось обновить игру: %s", e)
            return
        except (TelegramNetworkError, asyncio.TimeoutError):
            await asyncio.sleep(1)
        except Exception as e:
            logging.error("Не удалось обновить игру: %s", e)
            return


def clear_nudges(g: Game):
    for mid in g.nudges:
        bg(_del(g.chat, mid, 0))
    g.nudges = []


def release(g: Game):
    clear_nudges(g)
    GAMES_LIVE.pop(g.id, None)
    for u in (g.a, g.b):
        if u and BUSY.get(u) == g.id:
            BUSY.pop(u, None)


def drop_dice(g: Game, delay=0):
    for mid in g.dice_msgs:
        bg(_del(g.chat, mid, delay))
    g.dice_msgs = []


async def freeze(uid, n):
    if n <= 0:
        return True
    async with store.tx(("u", uid)) as t:
        if t.r(("u", uid))["coins"] < n:
            return False
        u = t.w(("u", uid))
        u["coins"] -= n
        u["frozen"] += n
    return True


async def unfreeze(uids, n):
    if n <= 0 or not uids:
        return
    async with store.tx(*[("u", x) for x in uids]) as t:
        for x in uids:
            u = t.w(("u", x))
            u["coins"] += n
            u["frozen"] = max(0, u["frozen"] - n)


HOOKS: dict = {}


def fire(g, w):
    h = HOOKS.pop(g.id, None)
    if h:
        h(w)


async def close_simple(g: Game, text, ttl=None, gone=False):
    fire(g, None)
    ttl = CANCEL_TTL if ttl is None else ttl
    holders = [g.a] if g.state == "wait" or not g.b else [g.a, g.b]
    g.state = "done"
    g.ver += 1
    release(g)
    drop_dice(g)
    await unfreeze(holders, g.stake)
    if gone:
        return
    with suppress(TelegramBadRequest):
        await bot.edit_message_text(f"{g.title()}\n{DIV}\n{text}", chat_id=g.chat, message_id=g.msg)
    schedule(g.chat, g.msg, ttl, [g.cmd])


def arm(g: Game):
    g.ver += 1
    clear_nudges(g)
    bg(_timeout(g, g.ver, CHALLENGE_TIMEOUT if g.state == "wait" else TURN_TIMEOUT))
    if g.state == "wait" and not g.b:
        bg(_offer(g, g.ver))
    if g.state == "fight" and g.kind != "dice":
        if g.solo and g.turn == ctx.BOT_ID:
            bg(bot_turn(g, g.ver))
        else:
            bg(_alert(g, g.ver, TURN_TIMEOUT - 60, NUDGE_1, (45, NUDGE_2)))


NUDGE_1 = [
    "⏳ {m}, у тебя идёт игра — на ход осталась <b>минута</b>.",
    "👀 {m}, соперник ждёт твоего хода. Осталась <b>минута</b>!",
    "🕰 {m}, напоминание: игра в разгаре, на ход осталась <b>минута</b>.",
    "🎯 {m}, твой выход! До технического поражения <b>минута</b>.",
]
NUDGE_2 = [
    "🚨 {m}, время поджимает: <b>15 секунд</b> — и засчитается поражение!",
    "⏰ {m}, до технического поражения <b>15 секунд</b>. Жми кнопку!",
    "🔥 {m}, последний шанс: <b>15 секунд</b> на ход!",
]


async def nudge(g: Game, texts, ver):
    if g.ver != ver or g.state != "fight":
        return
    who = " и ".join(g.m(u) for u in rps_idle(g)) if g.kind == "rps" else g.m(g.turn)
    text = random.choice(texts).format(m=who)
    try:
        s = await bot.send_message(g.chat, text,
                                   message_thread_id=g.thread,
                                   reply_parameters=ReplyParameters(message_id=g.msg,
                                                                    allow_sending_without_reply=True))
    except Exception as e:
        logging.error("Не удалось отправить напоминание: %s", e)
        return
    if g.ver == ver and g.state == "fight" and g.id in GAMES_LIVE:
        g.nudges.append(s.message_id)
    else:
        bg(_del(g.chat, s.message_id, 0))


async def _offer(g: Game, ver):
    await asyncio.sleep(OFFER_AT)
    if g.ver != ver or g.id not in GAMES_LIVE or g.state != "wait" or g.b:
        return
    try:
        s = await bot.send_message(
            g.chat, random.choice(OFFER).format(m=mention(g.a, g.an)) +
            "\n<i>Тренировка: без ставки, рейтинга и статистики.</i>",
            message_thread_id=g.thread, reply_markup=kb([Btn(text="🤖 Сыграть с ботом", callback_data=f"g:bot:{g.id}")]),
            reply_parameters=ReplyParameters(message_id=g.msg, allow_sending_without_reply=True))
    except Exception as e:
        logging.error("Не удалось предложить игру с ботом: %s", e)
        return
    if g.ver == ver and g.state == "wait" and g.id in GAMES_LIVE:
        g.nudges.append(s.message_id)
    else:
        bg(_del(g.chat, s.message_id, 0))


async def _alert(g: Game, ver, delay, texts, nxt=None):
    await asyncio.sleep(delay)
    if g.ver != ver or g.id not in GAMES_LIVE or g.state != "fight":
        return
    await nudge(g, texts, ver)
    if nxt and g.ver == ver:
        bg(_alert(g, ver, *nxt))


async def _timeout(g: Game, ver, sec):
    await asyncio.sleep(sec)
    async with g.lock:
        if g.ver != ver or g.id not in GAMES_LIVE:
            return
        if g.state == "wait":
            evt("game_timeout", u=U(g.a), chat=C(g.chat), gid=g.id)
            fire(g, g.a if g.b else None)
            await close_simple(g, f"⌛ Вызов для {g.m(g.b)} остался без ответа." if g.b else "⌛ Никто не принял вызов.")
        elif g.state == "fight" and g.kind == "rps" and len(rps_idle(g)) == 2:
            await draw_by_rule(g, "Никто не выбрал — игра закончена.")
        elif g.state == "fight" and g.kind != "dice":
            u = rps_idle(g)[0] if g.kind == "rps" else g.turn
            await finish(g, g.other(u), u, f"⌛ {g.m(u)} не успевает сходить — техническое поражение.")


def elo(wr, lr):
    return max(1, round(ELO_K * (1 - 1 / (1 + 10 ** ((lr - wr) / ELO_SCALE)))))


def add_hist(lst, entry, limit):
    if any(e.get("id") == entry["id"] for e in lst[-5:]):
        return
    lst.append(entry)
    if limit and len(lst) > limit:
        del lst[:-limit]


def delta_text(dc, dg, sign):
    s = f"{sign}{dc} ⭐"
    return s


def ordered(g: Game, blocks: dict):
    """Блоки результата в порядке ходов (первый ходивший выше), а не по исходу игры."""
    return [line for u in order(g) for line in blocks.get(u, [])]


def rm(g, u):
    d = f" · 🎲 <b>{g.dice[u]}</b>" if g.kind == "dice" and u in g.dice else ""
    return g.m(u) + d


def plain_log(g):
    return [re.sub(r"<[^>]+>", "", x) for x in g.log]


async def finish_solo(g: Game, w, l, why):
    g.state = "done"
    g.ver += 1
    g.log.append(why)
    evt("game_end", chat=C(g.chat), game=g.kind, gid=g.id, solo=True, w=U(w), l=U(l), stake=0, moves=plain_log(g))
    g.result = [*ordered(g, {w: [f"{col(g, w)} 🏆 <b>Победа:</b> {rm(g, w)}"], l: [f"{col(g, l)} 💀 <b>Поражение:</b> {rm(g, l)}"]}),
                "<i>Тренировка: рейтинг и статистика не меняются</i>"]
    release(g)
    drop_dice(g, 2)
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def finish(g: Game, w, l, why):
    if g.solo:
        return await finish_solo(g, w, l, why)
    g.state = "done"
    g.ver += 1
    g.log.append(why)
    fire(g, w)
    LAST_LOSS[l] = time.time()
    wcol, lcol = STAT_COLS[g.kind]
    pot = g.stake * 2
    keys = [("u", w), ("u", l), ("gu", g.chat, w), ("gu", g.chat, l), ("g", g.chat)]
    async with store.tx(*keys) as t:
        Wg, Lg = t.w(("u", w)), t.w(("u", l))
        Wc, Lc = t.w(("gu", g.chat, w)), t.w(("gu", g.chat, l))
        gain_g, gain_c = elo(Wg["rating"], Lg["rating"]), elo(Wc["rating"], Lc["rating"])
        loss_g = min(Lg["rating"], max(1, round(gain_g * LOSS_RATIO)))
        loss_c = min(Lc["rating"], max(1, round(gain_c * LOSS_RATIO)))
        Wg["rating"] += gain_g
        Lg["rating"] -= loss_g
        Wc["rating"] += gain_c
        Lc["rating"] -= loss_c
        st = Wg["streak"] + 1
        Wg["streak"] = st
        Wg["best_streak"] = max(Wg["best_streak"], st)
        Lg["streak"] = 0
        Wc["streak"] += 1
        Wc["best_streak"] = max(Wc["best_streak"], Wc["streak"])
        Lc["streak"] = 0
        if nd := day_step(Wc["dstreak"]):
            Wc["dstreak"] = nd
        ach_txt = day_hit(Wg)
        give_ach(Wg, "first")
        if st >= 10:
            give_ach(Wg, "w10")
        bonus = min(STREAK_BONUS_CAP, 50 * st) if st % 3 == 0 else 0
        for x in (Wg, Lg):
            x["frozen"] = max(0, x["frozen"] - g.stake)
        Wg["coins"] += pot + bonus
        for s_ in (Wg["stats"], Wc["stats"]):
            s_[wcol] += 1
            s_["won"] += g.stake
        for s_ in (Lg["stats"], Lc["stats"]):
            s_[lcol] += 1
            s_["lost"] += g.stake
        evw = [("play", g.kind, 1), ("win", g.kind, 1), ("streak", None, st), ("opp", l, 1), ("elo", None, gain_g)]
        evl = [("play", g.kind, 1)]
        if g.stake:
            evw += [("earn", None, g.stake), ("bet", None, 1), ("winbet", None, 1)]
            evl.append(("bet", None, 1))
            if g.stake >= 100:
                evw.append(("bet100", None, 1))
                evl.append(("bet100", None, 1))
        qm = events.mult_chat(g.chat)
        quest_done = [(w, *c) for c in qp(Wg, evw, qm)] + [(l, *c) for c in qp(Lg, evl, qm)]
        entry = {"id": secrets.token_hex(6), "t": time.time(), "k": g.kind, "c": g.chat, "w": w,
                 "a": g.a, "b": g.b, "s": g.stake,
                 "p": [[w, gain_c, gain_g, g.stake + bonus], [l, -loss_c, -loss_g, -g.stake]]}
        add_hist(Wg["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(Lg["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(t.w(("g", g.chat))["history"], entry, None)
    evt("game_end", chat=C(g.chat), game=g.kind, gid=g.id, w=U(w), l=U(l), stake=g.stake, bonus=bonus,
        elo=[gain_g, -loss_g], moves=plain_log(g))
    money = f" · +{fmt(pot)} 💰" if pot else ""
    g.result = ordered(g, {
        w: [f"{col(g, w)} 🏆 <b>Победа:</b> {rm(g, w)}", f"     {delta_text(gain_c, gain_g, '+')}{money}"],
        l: [f"{col(g, l)} 💀 <b>Поражение:</b> {rm(g, l)}",
            f"     {delta_text(loss_c, loss_g, '−')} · отдых {LOSS_CD} сек"]})
    if bonus:
        g.result.append(f"🔥 Серия из {st} побед · +{fmt(bonus)} 💰")
    if ach_txt:
        g.result.append(f"{g.m(w)}: {ach_txt}")
    for qu, qt, qr in quest_done:
        g.result.append(f"🎯 {g.m(qu)}: «{qt}» · +{fmt(qr)} 💰")
    release(g)
    drop_dice(g, 2)
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def draw_now(g: Game, u):
    await end_draw(g, False)
    g.result = ["🤝 <b>Ничья</b>", f"{g.m(u)} объявляет ничью" + ("" if g.solo else " — ставки возвращены.")]
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def draw_by_rule(g: Game, why):
    await end_draw(g, False)
    g.result = ["🤝 <b>Ничья</b>", why + ("" if g.solo else " Ставки возвращены.")]
    await redraw(g)
    schedule(g.chat, g.msg, RESULT_TTL, [g.cmd])


async def end_draw(g: Game, notify=True):
    if g.solo:
        g.state = "done"
        g.ver += 1
        release(g)
        drop_dice(g)
        return
    g.state = "done"
    g.ver += 1
    fire(g, None)
    evt("game_end", chat=C(g.chat), game=g.kind, gid=g.id, w=None, l=None, stake=g.stake, moves=plain_log(g))
    entry = {"id": secrets.token_hex(6), "t": time.time(), "k": g.kind, "c": g.chat, "w": 0,
             "a": g.a, "b": g.b, "s": g.stake, "p": [[g.a, 0, 0, 0], [g.b, 0, 0, 0]]}
    async with store.tx(("u", g.a), ("u", g.b), ("g", g.chat)) as t:
        for x in (g.a, g.b):
            u = t.w(("u", x))
            u["coins"] += g.stake
            u["frozen"] = max(0, u["frozen"] - g.stake)
            add_hist(u["history"], entry, PERSONAL_HISTORY_MAX)
        add_hist(t.w(("g", g.chat))["history"], entry, None)
    release(g)
    drop_dice(g)
    if not notify:
        return
    with suppress(Exception):
        s = await bot.send_message(g.chat, f"{g.title()}\n{DIV}\n🤝 <b>Ничья</b>: сообщение с игрой удалено, "
                                           "ставки возвращены.", message_thread_id=g.thread)
        schedule(s.chat.id, s.message_id, CANCEL_TTL, [g.cmd])


async def void_game(g: Game):
    async with g.lock:
        if g.state == "done" or g.id not in GAMES_LIVE:
            return
        if g.state == "wait":
            await close_simple(g, "", gone=True)
        else:
            await end_draw(g)


async def watcher():
    while True:
        await asyncio.sleep(WATCH_EVERY)
        for g in list(GAMES_LIVE.values()):
            if g.state not in ("wait", "fight") or not g.msg:
                continue
            try:
                if g.state == "fight" and g.kind != "dice" and game_text(g) != g.shown:
                    async with g.lock:
                        await redraw(g)
                else:
                    await bot.edit_message_reply_markup(chat_id=g.chat, message_id=g.msg, reply_markup=game_kb(g))
            except TelegramBadRequest as e:
                if is_gone(e):
                    bg(void_game(g))
            except Exception:
                pass
            await asyncio.sleep(0.3)


def loss_wait(uid):
    return LOSS_CD - (time.time() - LAST_LOSS.get(uid, 0))


async def dice_flow(g: Game):
    try:
        while True:
            vals, msgs = {}, []
            for u in order(g):
                if g.state != "fight":
                    return
                s = await asyncio.wait_for(
                    bot.send_dice(g.chat, emoji="🎲", message_thread_id=g.thread,
                                  reply_parameters=ReplyParameters(message_id=g.msg,
                                                                   allow_sending_without_reply=True)),
                    DICE_TIMEOUT)
                if s.dice is None:
                    raise RuntimeError("Telegram вернул сообщение без кубика")
                msgs.append(s.message_id)
                g.dice_msgs.append(s.message_id)
                await asyncio.sleep(DICE_ANIM)
                if g.state != "fight":
                    return
                vals[u] = g.dice[u] = s.dice.value
                g.log.append(f"🎲 {g.m(u)} выбрасывает <b>{s.dice.value}</b>")
                await redraw(g)
            if vals[g.a] != vals[g.b]:
                break
            g.log.append("🤝 Ничья — перебрасываем")
            g.dice = {}
            await redraw(g)
            await asyncio.sleep(1.5)
            for mid in msgs:
                bg(_del(g.chat, mid, 0))
                g.dice_msgs.remove(mid)
        async with g.lock:
            if g.state != "fight":
                return
            w = g.a if vals[g.a] > vals[g.b] else g.b
            await finish(g, w, g.other(w), f"🏁 Итог: {vals[w]} против {vals[g.other(w)]}")
    except Exception as e:
        logging.error("Кубик сломался (%s): %s", type(e).__name__, e)
        async with g.lock:
            if g.state == "fight":
                await draw_by_rule(g, "⚠️ Техническая ничья: Telegram не вернул результат кубика за "
                                      f"{DICE_TIMEOUT} сек.")


def add_to_group_kb():
    if not ctx.BOT_USERNAME:
        return None
    return kb([Btn(text="➕ Добавить в группу", url=f"https://t.me/{ctx.BOT_USERNAME}?startgroup=true")])


BUSY_MARK = "__busy__"


class FakeCb:
    async def answer(self, *a, **k):
        pass


async def bot_turn(g: Game, ver):
    await asyncio.sleep(random.uniform(1.5, 3))
    async with g.lock:
        if g.ver != ver or g.state != "fight" or g.turn != ctx.BOT_ID:
            return
        c = FakeCb()
        if g.kind == "duel":
            if g.aim.get(ctx.BOT_ID, 0) < DUEL_MAX_AIM and random.random() < 0.4:
                return await on_duel(c, g, "aim", ctx.BOT_ID)
            return await on_duel(c, g, "shot", ctx.BOT_ID)
        if g.kind == "rr":
            left, can_spin = rr_left(g), g.spins.get(ctx.BOT_ID, 0) > 0
            if g.must_self:
                if left == 1:
                    return await on_rr(c, g, "spin" if can_spin else "self", ctx.BOT_ID)
                return await on_rr(c, g, "self", ctx.BOT_ID)
            if left == 1:
                return await on_rr(c, g, "spin" if can_spin else "opp", ctx.BOT_ID)
            if can_spin and random.random() < 0.25:
                return await on_rr(c, g, "spin", ctx.BOT_ID)
            return await on_rr(c, g, "opp", ctx.BOT_ID)


def kind_start(g: Game):
    if g.kind == "rps":
        g.pick, g.score, g.turn = {}, {g.a: 0, g.b: 0}, g.a
        g.log.append(f"✊ Игра до {RPS_WINS} побед, выбирайте тайно")


def solo_init(g: Game):
    set_order(g)
    if g.kind == "rr":
        rr_spin(g)
        g.spins = {g.a: RR_SPINS, g.b: RR_SPINS}
        g.log.append(f"🛢 Один патрон, {RR_CHAMBERS} гнёзд. Барабан раскручен.")
        g.log.append(f"🪙 Жребий: револьвер у {g.m(g.turn)}")
    elif g.kind == "dice":
        g.log.append("🎲 Бросаем по очереди, у кого больше — тот и победил")
    elif g.kind == "rps":
        kind_start(g)
    else:
        g.log.append(f"🪙 Жребий: первым стреляет {g.m(g.turn)}")


async def join_bot(c: CallbackQuery, g: Game, user):
    if user.id != g.a:
        return await c.answer(NOT_YOURS, show_alert=True)
    await unfreeze([g.a], g.stake)
    g.stake = 0
    g.b, g.bn, g.solo, g.state = ctx.BOT_ID, BOT_NAME, True, "fight"
    g.ra = g.rb = 0
    g.log = []
    solo_init(g)
    await c.answer("Играем!")
    if g.kind == "dice":
        g.ver += 1
        clear_nudges(g)
        await redraw(g)
        bg(dice_flow(g))
    else:
        arm(g)
        await redraw(g)


async def drop_own_wait(uid, why):
    """Если у игрока висит свой непринятый вызов — отменить его (без вопросов). True, если занятости больше нет."""
    g = GAMES_LIVE.get(BUSY.get(uid))
    if not (g and g.state == "wait" and g.a == uid):
        return uid not in BUSY
    try:
        await asyncio.wait_for(g.lock.acquire(), 2)
    except asyncio.TimeoutError:
        return False
    try:
        if g.state == "wait":
            evt("game_cancel", u={"id": uid, "name": g.an, "un": ""}, chat=C(g.chat), gid=g.id)
            fire(g, g.b)
            await close_simple(g, why.format(m=esc(g.an)))
    finally:
        g.lock.release()
    return uid not in BUSY


async def make_solo(chat_id, thread, user, kind, cmd_msg):
    if user.id in BUSY and not await drop_own_wait(user.id, "✖️ Вызов отменён: {m} начинает другую игру."):
        return BUSY_MARK
    g = Game(id=next(SEQ), kind=kind, chat=chat_id, a=user.id, an=clean_name(user.full_name), b=ctx.BOT_ID,
             bn=BOT_NAME, stake=0, thread=thread, cmd=cmd_msg, solo=True, state="fight")
    solo_init(g)
    GAMES_LIVE[g.id] = g
    BUSY[user.id] = g.id
    try:
        s = await bot.send_message(chat_id, game_text(g), reply_markup=game_kb(g), message_thread_id=thread)
    except Exception as e:
        logging.error("Не удалось отправить игру: %s", e)
        release(g)
        return "не получилось начать игру, попробуй ещё раз."
    g.msg = s.message_id
    track(chat_id, g.msg)
    if kind == "dice":
        bg(dice_flow(g))
    else:
        arm(g)
    return None


async def make_game(chat_id, thread, user, kind, tid, tname, stake, cmd_msg, note=""):
    if tid == ctx.BOT_ID:
        return await make_solo(chat_id, thread, user, kind, cmd_msg)
    if user.id in BUSY and not await drop_own_wait(user.id, "✖️ Вызов заменён новым от {m}."):
        return BUSY_MARK
    BUSY[user.id] = -1
    try:
        if tid:
            t = await store.read(("u", tid))
            if t["coins"] < stake:
                BUSY.pop(user.id, None)
                return f"у {mention(tid, tname)} только {fmt(t['coins'])} 💰"
        if not await freeze(user.id, stake):
            BUSY.pop(user.id, None)
            p = await store.read(("u", user.id))
            return f"не хватает пуль — у тебя {fmt(p['coins'])} 💰"
    except BaseException:
        BUSY.pop(user.id, None)
        raise
    g = Game(id=next(SEQ), kind=kind, chat=chat_id, a=user.id, an=clean_name(user.full_name), b=tid, bn=tname,
             stake=stake, thread=thread, cmd=cmd_msg, note=note or "")
    GAMES_LIVE[g.id] = g
    BUSY[user.id] = g.id
    try:
        s = await bot.send_message(chat_id, game_text(g), reply_markup=game_kb(g), message_thread_id=thread)
    except Exception as e:
        logging.error("Не удалось отправить вызов: %s", e)
        release(g)
        await unfreeze([user.id], stake)
        return "не получилось отправить вызов, попробуй ещё раз."
    g.msg = s.message_id
    evt("game_new", u=U(user), chat=C(chat_id), game=kind, stake=stake, gid=g.id,
        target=({"id": tid, "name": tname, "un": ""} if tid else None))
    track(chat_id, g.msg)
    arm(g)
    return None


PENDING: dict[str, dict] = {}
OFFERS: dict[str, dict] = {}
REFUSED: dict[tuple, float] = {}


async def busy_prompt(m: Message, kind, tid, tname, stake, note=""):
    now = time.time()
    for k in [k for k, v in PENDING.items() if v["exp"] < now]:
        PENDING.pop(k, None)
    g = GAMES_LIVE.get(BUSY.get(m.from_user.id))
    token = secrets.token_urlsafe(6)
    PENDING[token] = {"uid": m.from_user.id, "chat": m.chat.id, "thread": th(m), "kind": kind, "tid": tid,
                      "tname": tname, "stake": stake, "note": note, "cmd": m.message_id, "exp": now + PENDING_TTL}
    if g and g.state == "fight":
        text, label = "ты сейчас в игре. Можно сдаться и сразу предложить новую.", "🏳 Сдаться в текущей игре"
    else:
        text, label = "у тебя уже есть открытый вызов. Можно отменить его и сразу предложить новую игру.", \
            "✖️ Отменить текущую игру"
    await say(m, f"⚠️ {me(m.from_user)}, {text}", markup=kb([Btn(text=label, callback_data=f"n:{token}")]))


async def challenge(m: Message, args: list, kind: str, forced=None):
    note = ""
    if m.text and "\n" in m.text:  # со второй строки — комментарий, команда разбирается только по первой
        first, _, tail = m.text.partition("\n")
        args = split_cmd(first)[1]
        note = clean_note(tail) or ""
    solo_words = {"соло", "solo", "бот", "bot"}
    if ctx.BOT_USERNAME:
        solo_words.add("@" + ctx.BOT_USERNAME.lower())
    solo = any(a.lower() in solo_words for a in args)
    rp = m.reply_to_message
    if rp and rp.from_user and rp.from_user.id == ctx.BOT_ID:
        solo = True
    if is_private(m.chat) and not solo:
        return await say(m, f"🎮 <b>Игры с людьми работают только в группах</b>\n{DIV}\n"
                            "Добавь меня в чат с друзьями — или сыграй со мной: "
                            f"<code>{ {'duel': 'дуэль', 'rr': 'рулетка', 'dice': 'кубик', 'rps': 'кнб'}[kind] } соло</code>",
                         markup=add_to_group_kb())
    u = m.from_user
    if solo:
        res = await make_game(m.chat.id, th(m), u, kind, ctx.BOT_ID, BOT_NAME, 0, m.message_id)
        if res == BUSY_MARK:
            return await busy_prompt(m, kind, ctx.BOT_ID, BOT_NAME, 0)
        if res:
            return await err(m, res)
        return
    if u.id not in BUSY and (w := loss_wait(u.id)) > 0:
        return await err(m, f"после поражения короткая пауза — ещё {int(w) + 1} сек.")
    tid = tname = None
    rep = m.reply_to_message
    if rep and rep.from_user and not rep.from_user.is_bot and not rep.forum_topic_created:
        await ensure(rep.from_user, m.chat)
        tid, tname = rep.from_user.id, clean_name(rep.from_user.full_name)
    p = await store.read(("u", u.id))
    stake = 0
    qwords = []
    if forced:
        tid, tname = forced
    for a in args:
        if (hit := lookup_arg(a)) is not None:
            uid = hit
            if not uid:
                return await err(m, "не знаю такого игрока — пусть сначала напишет что-нибудь в чат.")
            tid, tname = uid, (await store.read(("u", uid)))["name"]
        elif is_amount(a) and not stake:
            stake = parse_amount(a, p["coins"])
        else:
            qwords.append(a)
    if qwords and not tid:
        got = await resolve_user(m, kind, args, qwords)
        if not got:
            return
        tid, tname = got
    if tid == u.id:
        return await err(m, "сам с собой не получится.")
    if tid and (w := REFUSE_CD - (time.time() - REFUSED.get((u.id, tid), 0))) > 0:
        bg(_del(m.chat.id, m.message_id, 0))  # команду сразу убираем, а отказавшегося не отмечаем
        return await err(m, f"этому игроку ({esc(tname)}) недавно отказали — повторить можно через {left(w)}.")
    if tid:
        gb, cb = await ban_of(tid, m.chat.id)
        if gb or cb:
            return await err(m, "этого игрока вызвать нельзя.\n" + "\n".join(ban_plate(gb, cb)))
    if tid and stake and (tc := (await store.read(("u", tid)))["coins"]) < stake:
        tc = max(0, int(tc))
        for k in [k for k, v in OFFERS.items() if v["exp"] < time.time()]:
            OFFERS.pop(k, None)
        token = secrets.token_urlsafe(6)
        OFFERS[token] = {"uid": u.id, "chat": m.chat.id, "thread": th(m), "kind": kind, "tid": tid, "tname": tname,
                         "stake": tc, "note": note, "cmd": m.message_id, "exp": time.time() + PENDING_TTL}
        if tc <= 0:
            return await err(m, f"баланс {esc(tname)} пуст — на пули не сыграть. Предложить игру на рейтинг, без ставки?",
                             markup=kb([Btn(text="🎯 Предложить на рейтинг", callback_data=f"of:{token}")]))
        return await err(m, f"у {esc(tname)} только {fmt(tc)} 💰 — меньше твоей ставки. Предложить на эту сумму?",
                         markup=kb([Btn(text=f"🎯 Предложить {fmt(tc)} 💰", callback_data=f"of:{token}")]))
    res = await make_game(m.chat.id, th(m), u, kind, tid, tname, stake, m.message_id, note)
    if res == BUSY_MARK:
        return await busy_prompt(m, kind, tid, tname, stake, note)
    if res:
        return await err(m, res)


@r.message(Cmd("дуэль", "duel", "дуель", "вызов", "дд", args=True, note=True))
async def duel_cmd(m: Message, args: list):
    await challenge(m, args, "duel")


@r.message(Cmd("рулетка", "русская рулетка", "роковая рулетка", "русская", "револьвер", "барабан", "roulette", "rr", "рр", args=True, note=True))
async def rr_cmd(m: Message, args: list):
    await challenge(m, args, "rr")


@r.message(Cmd("кубик", "кубики", "кубы", "кости", "dice", "куб", "кк", args=True, note=True))
async def dice_cmd(m: Message, args: list):
    await challenge(m, args, "dice")


@r.message(Cmd("кнб", "камень-ножницы-бумага", "камень", "rps", args=True, note=True))
async def rps_cmd(m: Message, args: list):
    await challenge(m, args, "rps")


@r.callback_query(F.data.startswith("of:"))
async def offer_cb(c: CallbackQuery):
    """Соперник беднее ставки: вызов на его максимум по кнопке."""
    token = c.data.split(":", 1)[1]
    p = OFFERS.get(token)
    if not p or p["exp"] < time.time():
        OFFERS.pop(token, None)
        return await c.answer("Предложение устарело, отправь команду ещё раз", show_alert=True)
    if c.from_user.id != p["uid"]:
        return await c.answer(NOT_YOURS, show_alert=True)
    OFFERS.pop(token, None)
    res = await make_game(p["chat"], p["thread"], c.from_user, p["kind"], p["tid"], p["tname"], p["stake"],
                          p["cmd"], p["note"])
    if res == BUSY_MARK:
        OFFERS[token] = p
        return await c.answer("Ты сейчас в игре — доиграй её или отправь команду ещё раз", show_alert=True)
    if res:
        return await c.answer("Не получилось: " + re.sub(r"<[^>]+>", "", res), show_alert=True)
    unschedule(c.message.chat.id, c.message.message_id)
    with suppress(Exception):
        await c.message.delete()
    await c.answer("Вызов отправлен")


@r.callback_query(F.data.startswith("n:"))
async def pending_cb(c: CallbackQuery):
    token = c.data.split(":", 1)[1]
    p = PENDING.get(token)
    if not p or p["exp"] < time.time():
        PENDING.pop(token, None)
        return await c.answer("Предложение устарело, отправь команду ещё раз", show_alert=True)
    if c.from_user.id != p["uid"]:
        return await c.answer(NOT_YOURS, show_alert=True)
    PENDING.pop(token, None)
    uid = c.from_user.id
    g = GAMES_LIVE.get(BUSY.get(uid))
    if g:
        async with g.lock:
            if g.state == "wait":
                await close_simple(g, f"✖️ {esc(g.an)} отменяет вызов.")
            elif g.state == "fight":
                await finish(g, g.other(uid), uid, f"🏳 {g.m(uid)} сдаётся.")
    chat, mid = c.message.chat.id, c.message.message_id
    unschedule(chat, mid)
    with suppress(Exception):
        await c.message.delete()
    res = await make_game(p["chat"], p["thread"], c.from_user, p["kind"], p["tid"], p["tname"], p["stake"],
                          p["cmd"], p.get("note", ""))
    if res:
        bg(_del(p["chat"], p["cmd"], 0))
        return await c.answer("Не получилось: " + re.sub(r"<[^>]+>", "", res if res != BUSY_MARK else "ты всё ещё в игре"),
                              show_alert=True)
    await c.answer("Готово!")


@r.callback_query(F.data.startswith("g:"))
async def game_cb(c: CallbackQuery):
    _, act, gid = c.data.split(":")
    g = GAMES_LIVE.get(int(gid))
    if not g:
        return await c.answer("Игра уже закончилась")
    async with g.lock:
        if g.state == "wait":
            return await on_wait(c, g, act, c.from_user)
        if g.state == "fight":
            if c.from_user.id not in (g.a, g.b):
                return await c.answer(NOT_YOURS, show_alert=True)
            if act == "flee":
                u = c.from_user.id
                now = time.monotonic()
                if now - g.flee.get(u, -99) > FLEE_CONFIRM:
                    g.flee[u] = now
                    return await c.answer("Чтобы сдаться, нажми кнопку ещё раз в течение 5 секунд.", show_alert=True)
                await c.answer("Сдача принята")
                return await finish(g, g.other(u), u, f"🏳 {g.m(u)} сдаётся.")
            if act == "draw":
                if g.kind != "duel" or g.rnd < DUEL_DRAW_AT:
                    return await c.answer()
                await c.answer("Ничья")
                return await draw_now(g, c.from_user.id)
            if g.kind == "rps":
                return await on_rps(c, g, act, c.from_user.id)
            if c.from_user.id != g.turn:
                return await c.answer("Сейчас ход соперника", show_alert=True)
            if g.kind == "duel":
                return await on_duel(c, g, act, c.from_user.id)
            if g.kind == "rr":
                return await on_rr(c, g, act, c.from_user.id)
        else:
            return await c.answer("Игра уже закончилась")
    await c.answer()


async def on_wait(c: CallbackQuery, g: Game, act, user):
    u = user.id
    if act == "no":
        if u == g.a:
            await c.answer("Вызов отменён")
            evt("game_cancel", u=U(user), chat=C(g.chat), gid=g.id)
            fire(g, g.b)
            return await close_simple(g, f"✖️ {esc(g.an)} отменяет вызов.")
        if u == g.b:
            await c.answer()
            REFUSED[(g.a, g.b)] = time.time()
            fire(g, g.a)
            evt("game_decline", u=U(user), chat=C(g.chat), gid=g.id, to=U(g.a))
            return await close_simple(g, f"🐔 {g.m(g.b)} отказывается от вызова.")
        return await c.answer(NOT_YOURS, show_alert=True)
    if act == "bot":
        return await join_bot(c, g, user)
    if act != "acc":
        return await c.answer()
    if u == g.a:
        return await c.answer("Свой вызов принять нельзя", show_alert=True)
    if g.b and u != g.b:
        return await c.answer("Этот вызов не для тебя", show_alert=True)
    if u in BUSY:
        mine = GAMES_LIVE.get(BUSY[u])
        if mine is g or not (mine and mine.state == "wait" and mine.a == u):
            return await c.answer("Сначала доиграй текущую игру — потом сможешь принять вызов", show_alert=True)
        if not await drop_own_wait(u, "✖️ Вызов отменён: {m} принимает другой вызов."):
            if mine.state == "fight":
                return await c.answer("Твой вызов как раз приняли — сначала доиграй эту игру", show_alert=True)
            return await c.answer("Не получилось отменить твой вызов, попробуй ещё раз", show_alert=True)
    if u in BUSY:
        return await c.answer("Сначала доиграй текущую игру — потом сможешь принять вызов", show_alert=True)
    if g.state != "wait":
        return await c.answer("Вызов уже недоступен", show_alert=True)
    BUSY[u] = g.id
    frozen = False
    try:
        if not await freeze(u, g.stake):
            BUSY.pop(u, None)
            return await c.answer(f"Для игры нужно {fmt(g.stake)} 💰", show_alert=True)
        frozen = True
        g.ra = (await store.read(("gu", g.chat, g.a)))["rating"]
        g.rb = (await store.read(("gu", g.chat, u)))["rating"]
    except BaseException:
        BUSY.pop(u, None)
        if frozen:
            await unfreeze([u], g.stake)
        raise
    g.b, g.bn = u, clean_name(user.full_name)
    evt("game_accept", u=U(user), chat=C(g.chat), gid=g.id)
    set_order(g)
    g.state = "fight"
    if g.kind == "rr":
        rr_spin(g)
        g.spins = {g.a: RR_SPINS, g.b: RR_SPINS}
        g.log.append(f"🛢 Один патрон, {RR_CHAMBERS} гнёзд. Барабан раскручен.")
        g.log.append(f"🪙 Жребий: револьвер у {g.m(g.turn)}")
    elif g.kind == "dice":
        g.log.append("🎲 Бросаем по очереди, у кого больше — тот и победил")
        g.ver += 1
        await redraw(g)
        bg(dice_flow(g))
        return await c.answer("Бросаем!")
    elif g.kind == "rps":
        kind_start(g)
    else:
        g.log.append(f"🪙 Жребий: первым стреляет {g.m(g.turn)}")
    arm(g)
    await redraw(g)
    await c.answer("Поехали!")


async def on_rps(c: CallbackQuery, g: Game, act, u):
    if not (act[0] == "r" and act[1:].isdigit() and int(act[1:]) < 3):
        return await c.answer()
    if u in g.pick:
        return await c.answer("Выбор уже сделан", show_alert=True)
    g.pick[u] = int(act[1:])
    if g.solo:
        g.pick[ctx.BOT_ID] = random.randrange(3)
    idle = rps_idle(g)
    if idle:
        g.turn = idle[0]
        await c.answer(f"Выбрано: {RPS[g.pick[u]]}")
        arm(g)
        return await redraw(g)
    pa, pb = g.pick[g.a], g.pick[g.b]
    g.pick = {}
    g.rnd += 1
    line = f"Раунд {g.rnd}: {RPS[pa]} против {RPS[pb]}"
    w = None
    if pa == pb:
        g.log.append(f"{line} — 🤝 ничья, переигрываем")
        verdict = "🤝 <b>Ничья</b> — переигрываем раунд"
    else:
        w = g.a if (pb - pa) % 3 == 1 else g.b
        g.score[w] += 1
        g.log.append(f"{line} — очко {g.m(w)}")
        verdict = f"🏆 Очко: {g.m(w)}"
    await c.answer("Выбор сделан")
    g.ver += 1  # на время показа таймеры не тикают
    shown = {g.a: RPS[pa], g.b: RPS[pb]}
    g.reveal = (f"👀 <b>Раунд {g.rnd}</b>\n" + "\n".join(f"{shown[u]} {g.m(u)}" for u in order(g)) + f"\n{verdict}")
    await redraw(g)
    await asyncio.sleep(REVEAL)
    g.reveal = ""
    if w is not None and g.score[w] >= RPS_WINS:
        sc = f"{g.score[g.a]}:{g.score[g.b]}"
        return await finish(g, w, g.other(w), f"🏆 {g.m(w)} выигрывает со счётом <b>{sc}</b>")
    g.turn = g.a
    arm(g)
    await redraw(g)


async def on_duel(c: CallbackQuery, g: Game, act, u):
    en = g.other(u)
    if act == "aim":
        if g.aim.get(u, 0) >= DUEL_MAX_AIM:
            return await c.answer("Точнее уже некуда — стреляй", show_alert=True)
        g.aim[u] = g.aim.get(u, 0) + 1
        g.log.append(f"🔭 {g.m(u)} целится… (+{DUEL_AIM}%)")
    elif act == "shot":
        p = duel_chance(g, u)
        g.aim[u] = 0
        if random.randint(1, 100) <= p:
            await c.answer("Есть попадание!")
            return await finish(g, u, en, f"💥 {g.m(u)} попадает! ({p}%)")
        g.log.append("💨 " + random.choice(DUEL_MISS).format(g.m(u)))
        if g.rnd >= DUEL_LONG_AT:
            g.bonus[u] = g.bonus.get(u, 0) + 1
    else:
        return await c.answer()
    g.rnd += 1
    g.turn = en
    arm(g)
    await redraw(g)
    await c.answer()


async def on_rr(c: CallbackQuery, g: Game, act, u):
    en = g.other(u)
    if act == "spin":
        if not g.spins.get(u, 0):
            return await c.answer("Перекрут уже потрачен", show_alert=True)
        g.spins[u] -= 1
        was = " ".join("○" if i < g.pulls else ("💥" if i == g.bullet else "●") for i in range(RR_CHAMBERS))
        rr_spin(g)
        g.log.append(f"🔄 {g.m(u)} раскручивает барабан (было: {was})")
        arm(g)
        await redraw(g)
        return await c.answer("Барабан раскручен")
    if act == "opp":
        if g.must_self:
            return await c.answer("Сначала выстрел в себя", show_alert=True)
        if rr_pull(g):
            await c.answer("БАХ!")
            return await finish(g, u, en, f"🎯 {g.m(u)} стреляет в {g.m(en)} — 💥 <b>БАХ!</b>")
        g.must_self = True
        g.log.append(f"🎯 {g.m(u)} стреляет в {g.m(en)}: щёлк. Теперь очередь виска…")
        arm(g)
        await redraw(g)
        return await c.answer("Щёлк. Теперь в себя.")
    if act != "self":
        return await c.answer()
    if rr_pull(g):
        await c.answer("БАХ...")
        return await finish(g, en, u, f"🫵 {g.m(u)} стреляет в себя — 💥 <b>БАХ!</b>")
    g.log.append(f"🫵 {g.m(u)} стреляет в себя: щёлк.")
    g.must_self = False
    g.rnd += 1
    g.turn = en
    arm(g)
    await redraw(g)
    await c.answer("Щёлк. Пронесло.")


for _k in ("duel", "rr", "dice", "rps"):
    PICK_HANDLERS[_k] = (lambda m, a, f, k=_k: challenge(m, a, k, f))


@r.edited_message(F.text)
async def edited_challenge(m: Message):
    """Правка сообщения с командой игры: комментарий обновляется, пока игра не закончилась."""
    if not m.from_user or not m.text:
        return
    first, _, tail = m.text.partition("\n")
    w, _ = split_cmd(first)
    if w not in NOTE_OK:
        return
    g = next((x for x in GAMES_LIVE.values() if x.cmd == m.message_id and x.chat == m.chat.id and x.a == m.from_user.id), None)
    if not g or g.solo:
        return
    note = clean_note(tail) or ""
    async with g.lock:
        if g.state != "wait" or note == g.note:
            return
        g.note = note
        await redraw(g)
    evt("game_note", u=U(m.from_user), chat=C(m.chat), gid=g.id, note=bool(note))
