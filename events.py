import time

BOOST = {"until": 0.0, "kind": "", "mult": 1.0, "disc": 0, "cap": 0, "chats": {}}


def active(chat=None):
    return time.time() < BOOST["until"]


def mult():
    return BOOST["mult"] if active() and BOOST["kind"] == "mult" else 1.0


def discount(price):
    if not (active() and BOOST["kind"] == "disc"):
        return price
    off = min(round(price * BOOST["disc"] / 100), BOOST["cap"])
    return max(1, price - off)
