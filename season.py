import asyncio
import json
import os
from contextlib import suppress
from config import DATA_DIR, GLOBAL_DIR, START_COINS, START_RATING
from util import season_name, season_now
from storage import store
from core import public_name
from evlog import evt
from ctx import bot

META = os.path.join(GLOBAL_DIR, "meta.json")
MED = ["🥇", "🥈", "🥉"]


def load():
    try:
        with open(META, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save(d):
    tmp = META + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, META)


async def rollover(old, new):
    dirs = [dn for dn in os.listdir(DATA_DIR) if dn.startswith("group_") and dn[6:].lstrip("-").isdigit()]
    winners, tops = {}, {}
    for dn in dirs:
        gid = int(dn[6:])
        gr = await store.group_ratings(gid)
        rows = sorted(((v[0], uid) for uid, v in gr.items() if v[1]), key=lambda x: (-x[0], x[1]))[:3]
        if rows:
            tops[gid] = rows
        for place, (_, uid) in enumerate(rows):
            if uid not in winners or place < winners[uid]:
                winners[uid] = place
    for n, uid in enumerate(list(store.gidx)):
        async with store.tx(("u", uid)) as t:
            p = t.w(("u", uid))
            p["rating"] = START_RATING
            p["coins"] = START_COINS
            p["medal"] = {"e": MED[winners[uid]], "s": new} if uid in winners else None
        if n % 50 == 49:
            await asyncio.sleep(0)
    for dn in dirs:
        gid = int(dn[6:])
        for fn in os.listdir(os.path.join(DATA_DIR, dn)):
            if fn.startswith("user_") and fn.endswith(".json"):
                with suppress(ValueError):
                    uid = int(fn[5:-5])
                    async with store.tx(("gu", gid, uid)) as t:
                        t.w(("gu", gid, uid))["rating"] = START_RATING
        await asyncio.sleep(0)
    evt("season", old=old, new=new, winners={str(k): v for k, v in winners.items()})
    for gid, rows in tops.items():
        lines = []
        for place, (rt, uid) in enumerate(rows):
            lines.append(f"{MED[place]} {public_name(await store.read(('u', uid)))} — <b>{rt}</b> ⭐")
        text = (f"🌀 <b>ВАЙБ ЗАКОНЧИЛСЯ</b> · {season_name(old)}\n━━━━━ ✦ ━━━━━\n" + "\n".join(lines) +
                "\n\nНачался новый вайб: рейтинг и пули у всех сброшены до 100. Медаль вайба — награда на месяц, слот под неё в меню <code>купить шляпу</code>.")
        with suppress(Exception):
            await bot.send_message(gid, text)


async def loop():
    while True:
        try:
            cur, d = season_now(), load()
            if not d.get("season"):
                save({"season": cur})
            elif d["season"] != cur:
                await rollover(d["season"], cur)
                save({"season": cur})
        except asyncio.CancelledError:
            raise
        except Exception:
            import logging
            logging.exception("season")
        await asyncio.sleep(30)
