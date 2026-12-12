import asyncio
import os
from contextlib import suppress
from config import DATA_DIR, USERS_DIR
from util import cleanup_tmp, games_of, is_junk, is_junk_id, load_entity, p_group, p_gu, p_user, read_json, write_atomic


class Tx:
    def __init__(self, store, keys):
        self.s = store
        self.keys = sorted(set(keys), key=repr)
        self.dirty = set()
        self.held = []

    async def __aenter__(self):
        try:
            for k in self.keys:
                lk = self.s.lock(k)
                await lk.acquire()
                self.held.append(lk)
            for k in self.keys:
                await self.s.load(k)
                if k in self.s.fresh:
                    self.dirty.add(k)
                    self.s.fresh.discard(k)
        except BaseException:
            self.release()
            raise
        return self

    def release(self):
        for lk in self.held:
            lk.release()
        self.held = []

    async def __aexit__(self, et, ev, tb):
        try:
            if et is None:
                for k in sorted(self.dirty, key=repr):
                    await self.s.save(k)
            else:
                for k in self.keys:
                    self.s.cache.pop(k, None)
        except BaseException:
            for k in self.keys:
                self.s.cache.pop(k, None)
            raise
        finally:
            self.release()
        return False

    def r(self, key):
        return self.s.cache[key]

    def w(self, key):
        self.dirty.add(key)
        return self.s.cache[key]


class Store:
    def __init__(self):
        self.cache = {}
        self.locks = {}
        self.fresh = set()
        self.gidx = {}
        self.uidx = {}
        self.grp = {}
        self.grp_ready = set()
        self.grp_build = {}
        self.nfidx = {}  # (gid, вид) -> {uid}: кто хочет уведомление
        self.nfu = {}

    def lock(self, key):
        lk = self.locks.get(key)
        if lk is None:
            lk = self.locks[key] = asyncio.Lock()
        return lk

    def path(self, key):
        k = key[0]
        if k == "u":
            return p_user(key[1])
        if k == "gu":
            return p_gu(key[1], key[2])
        return p_group(key[1])

    async def load(self, key):
        obj = self.cache.get(key)
        if obj is not None:
            return obj
        obj, fresh = await asyncio.to_thread(load_entity, self.path(key), key[0], key[1:])
        self.cache[key] = obj
        if fresh:
            self.fresh.add(key)
        return obj

    async def save(self, key):
        obj = self.cache[key]
        await asyncio.to_thread(write_atomic, self.path(key), obj)
        self.index(key, obj)

    def tx(self, *keys):
        return Tx(self, keys)

    async def read(self, key):
        async with self.lock(key):
            return await self.load(key)

    def index(self, key, obj):
        if key[0] == "u":
            uid = obj["id"]
            old = self.gidx.get(uid)
            if old:
                for un in old["names"]:
                    if self.uidx.get(un) == uid:
                        del self.uidx[un]
            names = [x for x in [obj["uname"], *obj["unames"]] if x]
            self.gidx[uid] = {"rating": obj["rating"], "coins": obj["coins"], "names": names,
                              "games": games_of(obj["stats"]), "name": obj["name"],
                              "eco": bool(obj["last_daily"] or obj["last_work"])}
            for un in names:
                self.uidx[un] = uid
            for k in self.nfu.pop(uid, ()):
                self.nfidx.get(k, set()).discard(uid)
            new = {(int(g), x) for g, ks in obj.get("nf", {}).items() for x in ks}
            for k in new:
                self.nfidx.setdefault(k, set()).add(uid)
            if new:
                self.nfu[uid] = new
        elif key[0] == "gu":
            gr = self.grp.get(key[1])
            if gr is not None:
                gr[key[2]] = (obj["rating"], games_of(obj["stats"]))

    def scan_sync(self):
        cleanup_tmp()
        out, junk = [], set()
        for fn in os.listdir(USERS_DIR):
            if not (fn.startswith("user_") and fn.endswith(".json")):
                continue
            try:
                uid = int(fn[5:-5])
            except ValueError:
                continue
            path = os.path.join(USERS_DIR, fn)
            raw, _ = read_json(path)
            obj, fresh = load_entity(path, "u", (uid,))
            if fresh:
                continue
            if is_junk(obj):
                junk.add(uid)
                with suppress(OSError):
                    os.remove(path)
                continue
            if obj["frozen"] > 0:
                obj["coins"] += obj["frozen"]
                obj["frozen"] = 0
                write_atomic(path, obj)
            out.append(obj)
        for dn in os.listdir(DATA_DIR):
            d = os.path.join(DATA_DIR, dn)
            if not (dn.startswith("group_") and os.path.isdir(d)):
                continue
            for fn in os.listdir(d):
                if fn.startswith("user_") and fn.endswith(".json"):
                    try:
                        uid = int(fn[5:-5])
                    except ValueError:
                        continue
                    if is_junk_id(uid) or uid in junk:
                        with suppress(OSError):
                            os.remove(os.path.join(d, fn))
        return out, len(junk)

    async def startup(self):
        out, _ = await asyncio.to_thread(self.scan_sync)
        for obj in out:
            self.index(("u", obj["id"]), obj)

    async def group_ratings(self, gid):
        if gid not in self.grp_ready:
            lk = self.grp_build.setdefault(gid, asyncio.Lock())
            async with lk:
                if gid not in self.grp_ready:
                    gr = self.grp.setdefault(gid, {})
                    d = os.path.join(DATA_DIR, f"group_{gid}")
                    names = await asyncio.to_thread(lambda: os.listdir(d) if os.path.isdir(d) else [])
                    for fn in names:
                        if fn.startswith("user_") and fn.endswith(".json"):
                            with suppress(ValueError):
                                uid = int(fn[5:-5])
                                if not is_junk_id(uid):
                                    o = await self.read(("gu", gid, uid))
                                    gr[uid] = (o["rating"], games_of(o["stats"]))
                    self.grp_ready.add(gid)
        return self.grp[gid]

    def by_username(self, un):
        return self.uidx.get(un.lower())


store = Store()
