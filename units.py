import re
from aiogram.client.session.middlewares.base import BaseRequestMiddleware
from aiogram.types import InlineKeyboardMarkup

RE = re.compile(r"(\d(?:[\d ]*\d)?)((?:</b>|</code>)?) 💰")


def plural(n):
    n = abs(int(n))
    if 11 <= n % 100 <= 14:
        return "пуль"
    return {1: "пуля", 2: "пули", 3: "пули", 4: "пули"}.get(n % 10, "пуль")


def conv(text):
    if not isinstance(text, str) or "💰" not in text:
        return text
    return RE.sub(lambda m: f"{m.group(1)}{m.group(2)} {plural(re.sub(r'[^0-9]', '', m.group(1)))}", text)


class Units(BaseRequestMiddleware):
    async def __call__(self, make_request, bot, method):
        for f in ("text", "caption"):
            v = getattr(method, f, None)
            if isinstance(v, str):
                setattr(method, f, conv(v))
        mk = getattr(method, "reply_markup", None)
        if isinstance(mk, InlineKeyboardMarkup):
            for row in mk.inline_keyboard:
                for b in row:
                    b.text = conv(b.text)
        return await make_request(bot, method)
