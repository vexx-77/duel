"""Независимый счётчик использования команд (в ЛС и группах). Уникальность не учитывается — только частота."""
import asyncio
import os
import time
from collections import Counter
from datetime import datetime
from config import GLOBAL_DIR, MSK
from util import read_json, write_atomic

FILE = os.path.join(GLOBAL_DIR, "usage.json")
KEEP_DAYS = 60
TOTAL: Counter = Counter()
DAYS: dict[str, Counter] = {}
_dirty = False


def load():
    global TOTAL, DAYS
    try:
        d = read_json(FILE) or {}
        TOTAL = Counter({k: int(v) for k, v in (d.get("t") or {}).items()})
        DAYS = {day: Counter({k: int(v) for k, v in c.items()}) for day, c in (d.get("d") or {}).items()}
    except Exception:
        TOTAL, DAYS = Counter(), {}


def hit(cmd):
    global _dirty
    day = datetime.now(MSK).strftime("%Y-%m-%d")
    TOTAL[cmd] += 1
    DAYS.setdefault(day, Counter())[cmd] += 1
    _dirty = True


def flush():
    global _dirty
    if not _dirty:
        return
    _dirty = False
    for day in sorted(DAYS)[:-KEEP_DAYS]:
        DAYS.pop(day, None)
    write_atomic(FILE, {"t": dict(TOTAL), "d": {d: dict(c) for d, c in DAYS.items()}})


def window(days):
    c = Counter()
    for day in sorted(DAYS)[-days:]:
        c.update(DAYS[day])
    return c


async def loop():
    load()
    while True:
        await asyncio.sleep(20)
        try:
            await asyncio.to_thread(flush)
        except Exception:
            pass
