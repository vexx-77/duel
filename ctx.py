from aiogram import Router

BOT_ID = 0
BOT_USERNAME = ""
r = Router()


class _Bot:
    _b = None

    def set(self, b):
        self._b = b

    def __getattr__(self, name):
        if self._b is None:
            raise AttributeError(name)
        return getattr(self._b, name)

    def __bool__(self):
        return self._b is not None


bot = _Bot()
