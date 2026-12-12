import html
import json
import logging
import os
import re
import secrets
import time
import unicodedata
from contextlib import suppress
from datetime import datetime, timedelta
from config import BAD_IDS, DATA_DIR, GLOBAL_DIR, GROUPS_DIR, MSK, NAME_MAX, NF_KINDS, RANKS, START_COINS, START_RATING, STAT_KEYS, USERS_DIR, WORK_CURVE


_KEEP = {"️", "︎", "⃣", "‍"}


def clean_name(s):
    s = unicodedata.normalize("NFC", s or "")
    out, mark = [], False
    for ch in s:
        if ch in _KEEP:
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me"):
            if not mark:
                out.append(ch)
            mark = True
            continue
        mark = False
        if cat in ("Cc", "Cf", "Co", "Cs"):
            continue
        out.append(ch)
    s = re.sub(r"\s+", " ", "".join(out)).strip() or "Без имени"
    return s if len(s) <= NAME_MAX else s[:NAME_MAX - 1] + "…"


def esc(s):
    return html.escape(s or "?")


NOTE_MAX = 75
_NOTE_SAFE = {"@": "＠", "/": "／", "#": "＃", "$": "＄", ".": "․", "\\": "＼", "`": "ˋ"}


def _emoji(ch):
    o = ord(ch)
    return (0x1F000 <= o <= 0x1FAFF and not 0x1F3FB <= o <= 0x1F3FF) or 0x2600 <= o <= 0x27BF or o in (
        0x2B50, 0x2B55, 0x231A, 0x231B, 0x23E9, 0x23EA, 0x23EB, 0x23EC, 0x23F0, 0x23F3, 0x2705, 0x274C, 0x2764)


def clean_note(text):
    """Комментарий к вызову: одна строка до 75 «единиц» (эмодзи = 2). Возвращает безопасный HTML-текст или None.
    Всё, что вписал игрок, остаётся простым текстом: HTML экранируется, упоминания, ссылки, команды, хэштеги
    обезвреживаются; управляющие и невидимые символы, zalgo — комментарий отбрасывается."""
    import unicodedata
    if not text:
        return None
    s = " ".join(text.split())
    if not s:
        return None
    run = 0
    for ch in s:
        cat = unicodedata.category(ch)
        if cat[0] == "M":
            run += 1
            if ch not in "\ufe0f\ufe0e" and run > 2 or run > 3:
                return None  # zalgo
            continue
        run = 0
        if cat[0] == "C" and ch != "\u200d":
            return None  # управляющие, невидимые, RTL-подмена и т.п.
        if cat in ("Zl", "Zp"):
            return None
    out, size = [], 0
    for ch in s:
        w = 0 if (unicodedata.category(ch)[0] == "M" or ch == "\u200d" or 0x1F3FB <= ord(ch) <= 0x1F3FF) else (2 if _emoji(ch) else 1)
        if size + w > NOTE_MAX:
            break
        size += w
        out.append(ch)
    while out and (out[-1] == "\u200d" or out[-1] == " "):
        out.pop()
    s = "".join(out).strip()
    if not s:
        return None
    return html.escape("".join(_NOTE_SAFE.get(c, c) for c in s), quote=True)


def pct(x):
    return str(x).replace(".", ",")


def fmt(n):
    return f"{n:,}".replace(",", " ")


def signed(n):
    return f"+{n}" if n > 0 else (f"−{abs(n)}" if n < 0 else "0")


def dur(s):
    if s % 60 == 0:
        m = s // 60
        if m % 10 == 1 and m % 100 != 11:
            w = "минуту"
        elif 2 <= m % 10 <= 4 and not 12 <= m % 100 <= 14:
            w = "минуты"
        else:
            w = "минут"
        return f"{m} {w}"
    return f"{s} сек"


def left(s):
    s = int(s)
    h, m = s // 3600, (s % 3600) // 60
    return f"{h} ч {m} мин" if h else f"{max(1, m)} мин"


def winrate(w, l):
    return f"{round(w / (w + l) * 100)}%" if w + l else "—"


MONTHS = ["январь", "февраль", "март", "апрель", "май", "июнь", "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]


def season_now():
    return datetime.now(MSK).strftime("%Y%m")


def season_name(s):
    return f"{MONTHS[int(s[4:]) - 1]} {s[:4]}"


def day_key(back=0):
    return (datetime.now(MSK) - timedelta(days=back)).strftime("%Y%m%d")


ACH = {"first": ("🎖", "первая победа"), "w10": ("🔥", "10 побед подряд"), "d30": ("📆", "30 дней подряд"),
       "d365": ("🐉", "365 дней подряд")}


def give_ach(P, key):
    if key in P["ach"]:
        return False
    P["ach"].append(key)
    return True


def day_step(ds):
    """Новая дневная серия после активности сегодня (None — сегодня уже засчитано)."""
    today = day_key()
    if ds.get("last") == today:
        return None
    return {"n": ds.get("n", 0) + 1 if ds.get("last") == day_key(1) else 1, "last": today}


def day_hit(P):
    """Засчитать активный день. Возвращает текст о достижении или None."""
    nd = day_step(P["dstreak"])
    if not nd:
        return None
    n = nd["n"]
    P["dstreak"] = nd
    if n >= 30 and give_ach(P, "d30"):
        pass
    if n >= 365 and give_ach(P, "d365"):
        if "🐉" not in P["hats"]:
            P["hats"].append("🐉")
        P["coins"] += 5000
        return "🐉 365 дней подряд! Особая шляпа 🐉 и +5 000 💰"
    return None


def day_flame(P):
    ds = P["dstreak"]
    if ds.get("n", 0) >= 3 and ds.get("last") in (day_key(), day_key(1)):
        return f"🔥 {ds['n']}"
    return ""


def hat_tag(row):
    s = row.get("hat") or ""
    m = row.get("medal")
    if m and m.get("s") == season_now() and row.get("slot") == m["s"]:
        s += m["e"]
    return f"<b>[{s}]</b> " if s else ""


def rank(rating):
    return next(t for lim, t in RANKS if rating >= lim)


def fmt_dt(ts):
    return datetime.fromtimestamp(ts, MSK).strftime("%d.%m.%Y %H:%M")


def age_text(ts):
    sec = max(0, int(time.time() - ts))
    d, h, mi = sec // 86400, sec % 86400 // 3600, sec % 3600 // 60
    if d < 1:
        return f"{h}ч., {mi}мин." if h else f"{mi}мин."
    if d < 14:
        return f"{d}дн., {h}ч."
    if d < 30:
        return f"{d}дн."
    y, rest = d // 365, d % 365
    mo, dd = rest // 30, rest % 30
    parts = [f"{y}г." if y else "", f"{mo}мес." if mo else "", f"{dd}дн." if dd else ""]
    return ", ".join(p for p in parts if p)


def work_mult(elapsed):
    h = elapsed / 3600
    pts = WORK_CURVE
    if h <= pts[0][0]:
        return 1.0
    if h >= pts[-1][0]:
        return pts[-1][1]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if h <= x1:
            return y0 + (y1 - y0) * (h - x0) / (x1 - x0)


def new_stats():
    return {k: 0 for k in STAT_KEYS}


def default(kind, ids):
    now = time.time()
    if kind == "u":
        return {"v": 2, "id": ids[0], "name": "?", "uname": "", "unames": [], "coins": START_COINS,
                "rating": START_RATING, "streak": 0, "best_streak": 0, "last_daily": 0.0, "last_work": 0.0,
                "hide_link": False, "anon": False, "frozen": 0, "fee_recv": False, "hat": "", "hats": [], "medal": None, "slot": "", "dstreak": {}, "ach": [], "q": {}, "x_day": "", "x_sum": 0, "x_to": {}, "xh": [], "nf": {}, "ban": {}, "stats": new_stats(), "history": [],
                "created": now}
    if kind == "gu":
        return {"v": 2, "gid": ids[0], "id": ids[1], "rating": START_RATING, "streak": 0, "best_streak": 0,
                "dstreak": {}, "stats": new_stats(), "created": now}
    return {"v": 2, "id": ids[0], "title": "", "history": [], "xh": [], "gone": False, "gone_t": 0.0, "bans": {}, "act": 0.0, "pin": True, "ev": True, "last_ev": "", "created": now}


def games_of(stats):
    return sum(stats[k] for k in ("duel_w", "duel_l", "rr_w", "rr_l", "dice_w", "dice_l", "rps_w", "rps_l"))


def is_junk_id(uid):
    return uid <= 0 or uid in BAD_IDS


def is_junk(obj):
    return is_junk_id(obj["id"]) or (obj["uname"].endswith("bot") and not games_of(obj["stats"])
                                     and not obj["last_daily"] and not obj["last_work"])


def normalize(kind, data, ids):
    if not isinstance(data, dict):
        raise ValueError("not a dict")
    base = default(kind, ids)
    if kind == "u" and data.get("hat") is True:
        data = {**data, "hat": "🎩", "hats": [*(data.get("hats") or []), "🎩"]}
    for k, dv in base.items():
        if k not in data:
            continue
        v = data[k]
        if isinstance(dv, bool):
            base[k] = bool(v)
        elif isinstance(dv, int):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                base[k] = int(v)
        elif isinstance(dv, float):
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                base[k] = float(v)
        elif isinstance(dv, str):
            if isinstance(v, str):
                base[k] = v
        elif k == "stats":
            if isinstance(v, dict):
                base[k] = {s: int(v.get(s) or 0) for s in STAT_KEYS}
        elif k == "q":
            if isinstance(v, dict):
                base[k] = {pk: c for pk, c in v.items() if pk in ("d", "w", "m") and isinstance(c, dict)
                           and isinstance(c.get("id"), str) and isinstance(c.get("items"), list)}
        elif k == "x_to":
            if isinstance(v, dict):
                base[k] = {str(a): float(b) for a, b in v.items() if isinstance(b, (int, float))}
        elif k == "nf":
            if isinstance(v, dict):
                base[k] = {str(g): [x for x in NF_KINDS if x in ks] for g, ks in v.items()
                           if isinstance(ks, list) and any(x in ks for x in NF_KINDS)}
        elif k in ("hats", "ach"):
            if isinstance(v, list):
                base[k] = [str(x) for x in v if x]
        elif k in ("ban", "bans"):
            if isinstance(v, dict):
                base[k] = v
        elif k in ("medal", "dstreak"):
            if isinstance(v, dict):
                base[k] = v
        elif k == "unames":
            if isinstance(v, list):
                base[k] = [str(x) for x in v if x]
        elif k == "xh":
            if isinstance(v, list):
                base[k] = [e for e in v if isinstance(e, dict) and "t" in e and "f" in e and "to" in e]
        elif k == "history":
            if isinstance(v, list):
                base[k] = [e for e in v if isinstance(e, dict) and "p" in e and "t" in e]
    base["v"] = 2
    for k in ("coins", "frozen", "rating", "streak", "best_streak"):
        if k in base:
            base[k] = max(0, base[k])
    if kind == "u":
        base["id"] = ids[0]
    elif kind == "gu":
        base["gid"], base["id"] = ids
    else:
        base["id"] = ids[0]
    return base


def read_json(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f), "ok"
    except FileNotFoundError:
        return None, "missing"
    except ValueError:
        return None, "corrupt"


def write_atomic(path, obj):
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    tmp = os.path.join(d, f".{os.path.basename(path)}.{secrets.token_hex(4)}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        with suppress(OSError):
            os.remove(tmp)
        raise


def load_entity(path, kind, ids):
    data, state = read_json(path)
    if state == "ok":
        try:
            return normalize(kind, data, ids), False
        except (ValueError, TypeError):
            state = "corrupt"
    if state == "corrupt":
        dst = f"{path}.corrupt-{int(time.time())}"
        with suppress(OSError):
            os.replace(path, dst)
        logging.error("Повреждён файл %s, перенесён в %s и создан заново", path, dst)
    return default(kind, ids), True


def p_user(uid):
    return os.path.join(USERS_DIR, f"user_{uid}.json")


def p_group(gid):
    return os.path.join(GROUPS_DIR, f"group_{gid}.json")


def p_gu(gid, uid):
    return os.path.join(DATA_DIR, f"group_{gid}", f"user_{uid}.json")


def cleanup_tmp():
    for root in (DATA_DIR, GLOBAL_DIR):
        for dp, _, files in os.walk(root):
            for fn in files:
                if fn.startswith(".") and fn.endswith(".tmp"):
                    with suppress(OSError):
                        os.remove(os.path.join(dp, fn))
