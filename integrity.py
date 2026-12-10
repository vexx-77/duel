import asyncio
import logging
import math
import os
from config import DATA_DIR, USERS_DIR
from storage import store
from util import STAT_KEYS, read_json

U_INT = ("coins", "frozen", "rating", "streak", "best_streak", "x_sum")
GU_INT = ("rating", "streak", "best_streak")
EVERY = 86400


def bad(v):
    return isinstance(v, float) and not isinstance(v, bool)


def fix(obj, keys):
    """Дробные значения там, где нужны целые: отбрасываем дробную часть (100.99 → 100), без округления."""
    n = 0
    for k in keys:
        v = obj.get(k)
        if bad(v):
            obj[k] = int(v) if math.isfinite(v) else 0
            n += 1
    st = obj.get("stats")
    if isinstance(st, dict):
        for k in STAT_KEYS:
            if bad(st.get(k)):
                st[k] = int(st[k]) if math.isfinite(st[k]) else 0
                n += 1
    return n


def listing():
    out = []
    for fn in os.listdir(USERS_DIR):
        if fn.startswith("user_") and fn.endswith(".json"):
            try:
                out.append((("u", int(fn[5:-5])), os.path.join(USERS_DIR, fn), U_INT))
            except ValueError:
                pass
    for dn in os.listdir(DATA_DIR):
        d = os.path.join(DATA_DIR, dn)
        if dn.startswith("group_") and os.path.isdir(d):
            try:
                gid = int(dn[6:])
            except ValueError:
                continue
            for fn in os.listdir(d):
                if fn.startswith("user_") and fn.endswith(".json"):
                    try:
                        out.append((("gu", gid, int(fn[5:-5])), os.path.join(d, fn), GU_INT))
                    except ValueError:
                        pass
    return out


def raw_bad(path, keys):
    raw, _ = read_json(path)
    if not isinstance(raw, dict):
        return False
    return any(bad(raw.get(k)) for k in keys) or any(bad(v) for v in (raw.get("stats") or {}).values()
                                                       if isinstance(raw.get("stats"), dict))


async def sweep():
    fixed = 0
    items = await asyncio.to_thread(listing)
    for key, path, keys in items:
        cached = store.cache.get(key)
        if cached is not None:
            need = any(bad(cached.get(k)) for k in keys) or any(bad(v) for v in (cached.get("stats") or {}).values())
        else:
            need = await asyncio.to_thread(raw_bad, path, keys)
        if not need:
            continue
        async with store.tx(key) as t:
            n = fix(t.r(key), keys)
            if n or cached is None:  # из файла значение уже усечено при загрузке — просто перезаписываем
                t.w(key)
                fixed += max(n, 1)
        await asyncio.sleep(0)
    if fixed:
        logging.error("integrity: исправлено дробных значений: %s", fixed)
    return fixed


async def loop():
    await asyncio.sleep(120)
    while True:
        try:
            await sweep()
        except asyncio.CancelledError:
            raise
        except Exception:
            logging.exception("integrity")
        await asyncio.sleep(EVERY)
