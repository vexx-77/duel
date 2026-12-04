import json
import os
import queue
import threading
import time
from datetime import datetime

from config import LOG_DIR, LOG_MAX, MSK

_q = queue.SimpleQueue()
_thread = None
_STOP = object()
RAW = os.path.join(LOG_DIR, "r_log.log")
PRETTY = os.path.join(LOG_DIR, "p_log.log")


def U(u):
    if u is None:
        return None
    if isinstance(u, dict):
        return u
    if isinstance(u, int):
        from storage import store
        row = store.gidx.get(u) or {}
        return {"id": u, "name": row.get("name") or "", "un": (row.get("names") or [""])[0]}
    return {"id": u.id, "name": getattr(u, "full_name", "") or "", "un": getattr(u, "username", "") or ""}


TITLES = {}


def C(chat):
    if chat is None:
        return None
    if isinstance(chat, int):
        return {"id": chat, "title": TITLES.get(chat, ""), "type": "private" if chat > 0 else "group"}
    title = getattr(chat, "title", "") or ""
    if title:
        TITLES[chat.id] = title
    return {"id": chat.id, "title": title, "type": chat.type}


def evt(kind, **fields):
    _q.put_nowait((time.time(), kind, fields))


def _who(d):
    if not d:
        return "—"
    tag = f"@{d['un']} | {d['id']}" if d.get("un") else f"{d['id']}"
    return f"{d.get('name') or 'Без имени'} ({tag})"


def _where(c):
    if not c:
        return ""
    if c["type"] == "private":
        return " в личке с ботом"
    return f" в чате «{c.get('title') or '?'}» ({c['id']})"


def _n(v):
    return f"{v:,}".replace(",", " ")


GAME = {"duel": "дуэль", "rr": "русскую рулетку", "dice": "кубик", "ttt": "крестики-нолики", "rps": "камень-ножницы-бумага"}


def pretty(kind, f):
    u, c = _who(f.get("u")), _where(f.get("chat"))
    if kind == "start":
        return "Бот запущен"
    if kind == "stop":
        return "Бот остановлен"
    if kind == "cmd":
        return f"Юзер {u}{c} отправил команду: «{f['text']}»"
    if kind == "cb":
        return f"Юзер {u}{c} нажал кнопку «{f['data']}»"
    if kind == "chat_member":
        return f"Статус бота{c} изменён на «{f['status']}» (пользователь {u})"
    if kind == "game_new":
        tgt = _who(f["target"]) if f.get("target") else "всех (открытый вызов)"
        return (f"Юзер {u}{c} вызвал {tgt} на {GAME.get(f['game'], f['game'])}"
                f"{', ставка ' + _n(f['stake']) + ' монет' if f.get('stake') else ', на рейтинг'} (игра №{f['gid']})")
    if kind == "game_accept":
        return f"Юзер {u}{c} принял вызов (игра №{f['gid']})"
    if kind == "game_decline":
        return f"Юзер {u}{c} отказался от вызова (игра №{f['gid']})"
    if kind == "game_timeout":
        return f"Вызов закрыт без ответа{c} (игра №{f['gid']}, автор {u})"
    if kind == "game_cancel":
        return f"Юзер {u}{c} отменил вызов (игра №{f['gid']})"
    if kind == "game_end":
        what = GAME.get(f["game"], f["game"])
        head = (f"Игра №{f['gid']} ({what}){c} завершена: победитель {_who(f.get('w'))}, "
                f"проигравший {_who(f.get('l'))}") if f.get("w") else f"Игра №{f['gid']} ({what}){c} завершена вничью"
        tail = f"; ставка {_n(f['stake'])} монет" if f.get("stake") else ""
        if f.get("solo"):
            tail += "; тренировка с ботом"
        if f.get("elo"):
            tail += f"; рейтинг {f['elo'][0]:+d} / {f['elo'][1]:+d}"
        moves = " | ".join(f.get("moves") or [])
        return f"{head}{tail}. Ход игры: {moves}" if moves else head + tail
    if kind == "transfer":
        fee = f", комиссия {_n(f['fee'])}" if f.get("fee") else ""
        return (f"Юзер {u}{c} передал {_who(f['to'])} {_n(f['amt'])} монет{fee} "
                f"(получатель получил {_n(f['get'])}, у отправителя списано {_n(f['pay'])})")
    if kind == "work":
        return f"Юзер {u}{c} сходил на работу: +{_n(f['amt'])} монет (множитель ×{f['mult']:.2f})"
    if kind == "bonus":
        return f"Юзер {u}{c} забрал ежедневный бонус: +{_n(f['amt'])} монет"
    if kind == "hat":
        return f"Юзер {u} купил шляпу: {f['state']}"
    if kind == "quest":
        return f"Юзер {u} выполнил задание «{f['text']}»: +{_n(f['reward'])} монет"
    if kind == "setting":
        return f"Юзер {u} изменил настройку «{f['what']}» на «{f['value']}»"
    if kind == "ban":
        until = "навсегда" if not f.get("until") else "до " + datetime.fromtimestamp(f["until"]).strftime("%d.%m.%Y %H:%M")
        why = f", причина: {f['why']}" if f.get("why") else ""
        return f"Админ {u}: бан {f['scope']} {f['action']} для {f['target']} ({until}){why}"
    if kind == "backup":
        return f"Админ {u} скачал бэкап data: файлов {f['files']}, {f['size']} байт"
    if kind == "event":
        return f"Событие дня ({'награды ×2,5' if f['kind'] == 'mult' else 'скидка 10%'}) объявлено в чатах: {f['chats']}"
    if kind == "season":
        return f"Вайб: {f['old']} → {f['new']}, рейтинг и пули сброшены до 100"
    if kind == "tourney_open":
        return f"Открыта запись на турнир{c}"
    if kind == "tourney_end":
        return f"Турнир завершён: 1 место {f['first']} (+{_n(f['p1'])}), 2 место {f['second']} (+{_n(f['p2'])}), игроков {f['players']}"
    if kind == "duelday":
        return f"Дуэль дня{c}: {f['a']} против {f['b']}"
    if kind == "duelday_win":
        return f"Победитель дуэли дня {f['w']}: +{_n(f['amt'])} монет"
    if kind == "unpicked":
        return f"Юзер {u}{c}: {f['text']}"
    return f"{kind}: " + json.dumps({k: v for k, v in f.items()}, ensure_ascii=False)


def _stamp(ts):
    d = datetime.fromtimestamp(ts, MSK)
    return d.strftime("%d.%m.%Y %H:%M:%S.") + f"{d.microsecond // 1000:03d}"


def _append(path, lines):
    try:
        if os.path.exists(path) and os.path.getsize(path) > LOG_MAX:
            os.replace(path, path + ".1")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write("".join(lines))
    except Exception:
        pass


def _run():
    os.makedirs(LOG_DIR, exist_ok=True)
    stop = False
    while not stop:
        batch = [_q.get()]
        try:
            while len(batch) < 500:
                batch.append(_q.get_nowait())
        except queue.Empty:
            pass
        raw, pre = [], []
        for item in batch:
            if item is _STOP:
                stop = True
                continue
            ts, kind, f = item
            try:
                rec = {"ts": datetime.fromtimestamp(ts, MSK).isoformat(timespec="milliseconds"), "ev": kind, **f}
                raw.append(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
                pre.append(f"[{_stamp(ts)}] {pretty(kind, f)}\n")
            except Exception:
                pass
        _append(RAW, raw)
        _append(PRETTY, pre)


def start():
    global _thread
    if _thread is None:
        _thread = threading.Thread(target=_run, name="evlog", daemon=True)
        _thread.start()


def stop():
    if _thread is not None:
        _q.put(_STOP)
        _thread.join(timeout=3)
