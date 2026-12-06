import asyncio
import signal
import logging
import time
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import (BotCommand, BotCommandScopeChat, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats, ChatAdministratorRights, Message)
from contextlib import suppress
from datetime import datetime
import ctx
from config import MSK, PAGE_SIZE, TOKEN
from storage import store
from evlog import evt
from core import Gate, _del, _tasks, bg, err, is_cmd, is_private
from games import GAMES_LIVE, close_simple, watcher
from menus import AWAIT, hist_items, hist_kb, hist_text, parse_date
from ctx import bot, r
import evlog
import quests  # noqa: F401
import events
from units import Units
import hats  # noqa: F401
import lucky  # noqa: F401
import tourney  # noqa: F401
import dday  # noqa: F401
import backup  # noqa: F401
import bans  # noqa: F401
import usage
import guide  # noqa: F401
import stats  # noqa: F401
import season
import games  # noqa: F401
import social  # noqa: F401
import money  # noqa: F401
import menus  # noqa: F401


@r.message(F.text)
async def free_text(m: Message):
    key = (m.chat.id, m.from_user.id)
    a = AWAIT.get(key)
    if not a:
        return
    if a["exp"] < time.time():
        AWAIT.pop(key, None)
        return
    if is_cmd(m.text):
        AWAIT.pop(key, None)
        return
    items = await hist_items(a["scope"], m.from_user.id, m.chat.id)
    pages = max(1, -(-len(items) // PAGE_SIZE))
    txt = m.text.strip()
    page, note = None, ""
    if txt.isdigit():
        page = int(txt)
        if not 1 <= page <= pages:
            return await err(m, f"такой страницы нет — всего {pages}.")
    else:
        day = parse_date(txt)
        if not day:
            return await err(m, "не понял. Пример: <code>3</code> или <code>25.11.26</code>")
        idx = next((i for i, e in enumerate(items) if datetime.fromtimestamp(e["t"], MSK).date() == day), None)
        if idx is None:
            return await err(m, f"за {day.strftime('%d.%m.%Y')} игр нет.")
        page = idx // PAGE_SIZE + 1
        note = f"\n📅 {day.strftime('%d.%m.%Y')}"
    AWAIT.pop(key, None)
    text, page, pages = await hist_text(a["scope"], m.from_user.id, m.chat.id, page, note)
    with suppress(Exception):
        await bot.edit_message_text(text, chat_id=m.chat.id, message_id=a["mid"],
                                    reply_markup=hist_kb(a["scope"], page, pages, m.from_user.id))
    if not is_private(m.chat):
        bg(_del(m.chat.id, m.message_id, 0))


async def cancel_all(text):
    for g in list(GAMES_LIVE.values()):
        async with g.lock:
            if g.state != "done":
                await close_simple(g, text)


async def shutdown():
    with suppress(Exception):
        await asyncio.wait_for(cancel_all("🛑 Бот выключен, игра отменена, ставки возвращены."), 20)
    with suppress(Exception):
        usage.flush()
    evt("stop")
    for t in list(_tasks):
        t.cancel()
    evlog.stop()
    if bot:
        with suppress(Exception):
            await bot.session.close()


async def main():
    with suppress(Exception):  # SIGTERM хостинга — штатная остановка с сохранением данных
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, asyncio.current_task().cancel)
    logging.basicConfig(level=logging.ERROR, format="%(asctime)s %(levelname)s %(message)s")
    if not TOKEN:
        raise SystemExit("Заполни token в .env")
    await store.startup()
    evlog.start()
    evt("start")
    real = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML, link_preview_is_disabled=True))
    real.session.middleware(Units())
    ctx.bot.set(real)
    dp = Dispatcher()
    dp.message.outer_middleware(Gate())
    dp.callback_query.outer_middleware(Gate())
    dp.include_router(r)
    try:
        _me = await bot.get_me()
        ctx.BOT_USERNAME = _me.username or ""
        ctx.BOT_ID = _me.id
        menu = BotCommand(command="menu", description="🏠 Меню")
        common = [
            BotCommand(command="profile", description="👤 Профиль"),
            BotCommand(command="balance", description="💰 Баланс"),
            BotCommand(command="bonus", description="🎁 Ежедневный бонус"),
            BotCommand(command="work", description="🛠 Работа"),
            BotCommand(command="quests", description="📋 Задания"),
            BotCommand(command="top", description="🏆 Топ"),
            BotCommand(command="hats", description="🎩 Шляпы"),
            BotCommand(command="wheel", description="🎡 Колесо удачи"),
            BotCommand(command="cases", description="📦 Кейсы со шляпами"),
            BotCommand(command="give", description="💸 Передать пули"),
            BotCommand(command="history", description="📜 История игр"),
            BotCommand(command="transfers", description="🧾 История переводов"),
            BotCommand(command="help", description="📖 Гайд по боту"),
            BotCommand(command="stats", description="📊 Статистика чата"),
        ]
        group = [
            menu,
            BotCommand(command="duel", description="🎯 Дуэль (ответом, можно со ставкой)"),
            BotCommand(command="roulette", description="🔫 Русская рулетка"),
            BotCommand(command="dice", description="🎲 Кубик"),
            BotCommand(command="rps", description="✊ Камень-ножницы-бумага"),
            *common,
        ]
        private = [menu, *common, BotCommand(command="settings", description="⚙️ Настройки топа")]
        for scope, cmds in ((BotCommandScopeAllGroupChats(), group), (BotCommandScopeAllPrivateChats(), private)):
            try:
                await bot.set_my_commands(cmds, scope=scope)
            except Exception as e:
                logging.error("Не удалось выставить меню команд (%s): %s", scope.type, e)
        from config import ADMIN_IDS
        for aid in ADMIN_IDS:  # убрать ранее выставленное меню с backup_data
            with suppress(Exception):
                await bot.delete_my_commands(scope=BotCommandScopeChat(chat_id=aid))
        with suppress(Exception):
            flags = {k: False for k, f in ChatAdministratorRights.model_fields.items() if f.is_required()}
            flags["can_delete_messages"] = True
            flags["can_pin_messages"] = True
            await bot.set_my_default_administrator_rights(ChatAdministratorRights(**flags))
        await bot.delete_webhook(drop_pending_updates=True)
        bg(watcher())
        bg(usage.loop())
        bg(season.loop())
        bg(events.loop())
        bg(tourney.loop())
        bg(dday.loop())
        print("Бот запущен. Ctrl+C — остановить.")
        await dp.start_polling(real, allowed_updates=dp.resolve_used_update_types())
    finally:
        await shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    print("Бот остановлен.")
