import re

_DIG = [("shch", "щ"), ("sch", "щ"), ("sh", "ш"), ("ch", "ч"), ("zh", "ж"), ("kh", "х"), ("ts", "ц"),
        ("th", "т"), ("ph", "ф"), ("ck", "к"), ("qu", "кв"), ("yo", "ё"), ("yu", "ю"), ("ya", "я"),
        ("ye", "е"), ("ee", "и"), ("oo", "у"), ("ou", "у")]
_ONE = dict(a="а", b="б", c="к", d="д", e="е", f="ф", g="г", h="х", i="и", j="дж", k="к", l="л", m="м",
            n="н", o="о", p="п", q="к", r="р", s="с", t="т", u="у", v="в", w="в", x="кс", y="и", z="з")
_SOFT = str.maketrans({"ё": "е", "э": "е", "й": "и", "ы": "и", "ю": "у", "я": "а", "щ": "ш", "ц": "с",
                       "ь": "", "ъ": ""})
_VOICE = str.maketrans({"б": "п", "д": "т", "г": "к", "з": "с", "в": "ф", "ж": "ш"})
_CLEAN = re.compile(r"[^0-9a-zа-яё]+")
_REPEAT = re.compile(r"(.)\1+")


def phon(s):
    s = _CLEAN.sub("", (s or "").lower().replace("кью", "к"))
    s = _REPEAT.sub(r"\1", s)
    out, i = [], 0
    while i < len(s):
        ch = s[i]
        if "a" <= ch <= "z":
            for lat, cyr in _DIG:
                if s.startswith(lat, i):
                    out.append(cyr)
                    i += len(lat)
                    break
            else:
                if ch == "c" and s[i + 1:i + 2] in ("e", "i", "y"):
                    out.append("с")
                else:
                    out.append(_ONE[ch])
                i += 1
        else:
            out.append(ch)
            i += 1
    k1 = _REPEAT.sub(r"\1", "".join(out).translate(_SOFT))
    return k1, _REPEAT.sub(r"\1", k1.translate(_VOICE))


def _dist(a, b, lim):
    if abs(len(a) - len(b)) > lim:
        return lim + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _score(q1, q2, t1, t2):
    if not q1 or not t1:
        return 0
    if t1 == q1:
        return 100
    if len(q1) >= 2 and t1.startswith(q1):
        return 85
    if t2 == q2:
        return 75
    if len(q2) >= 2 and t2.startswith(q2):
        return 65
    if len(q2) >= 3 and q2 in t2:
        return 50
    if len(q2) >= 4 and _dist(q2, t2[:len(q2) + 1] if len(t2) > len(q2) + 1 else t2, 1) <= 1:
        return 45
    if len(q2) >= 7 and _dist(q2, t2, 2) <= 2:
        return 40
    return 0


def search(query, cands):
    q1, q2 = phon(query)
    best, res = 0, []
    for uid, name, uname in cands:
        parts = (name or "").split()
        forms = [(name, 0)] + ([(w, 5) for w in parts] if len(parts) > 1 else [])
        if uname:
            forms.append((uname, 0))
        sc = 0
        for f, pen in forms:
            t1, t2 = phon(f)
            v = _score(q1, q2, t1, t2)
            sc = max(sc, v - pen if v > pen else 0)
        if sc:
            res.append((sc, uid, name, uname))
    if not res:
        return 0, []
    best = max(r[0] for r in res)
    return best, [(u, n, un) for sc, u, n, un in sorted(res, key=lambda r: -r[0]) if sc == best]
