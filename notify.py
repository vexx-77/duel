import logging
from storage import store

KINDS = (("gold", "🔥 Золотые пол часа"), ("sale", "🏷 Распродажа шляп"), ("tour", "🏆 Турнир"))
PER_MSG = 50  # скрытых отметок в одном сообщении (лимит Telegram — 100 сущностей)
EXTRA = 3  # дополнительных сообщений-ответов


def subs(gid, kind):
    return sorted(store.nfidx.get((gid, kind), ()))


def tags(uids):
    """Скрытые отметки: ссылка на человека на невидимом символе — уведомление приходит, списка в тексте нет."""
    return "".join(f'<a href="tg://user?id={u}">\u200b</a>' for u in uids)


def split(uids, head=True):
    """(отметки в самом сообщении, [пачки для ответов]); всего не больше PER_MSG * (1 + EXTRA) человек."""
    if head:
        first, rest = uids[:PER_MSG], uids[PER_MSG:]
    else:
        first, rest = [], uids
    rest = rest[:PER_MSG * (EXTRA if head else EXTRA + 1)]
    return first, [rest[i:i + PER_MSG] for i in range(0, len(rest), PER_MSG)]


async def replies(gid, mid, chunks):
    from ctx import bot
    for ch in chunks:
        try:
            await bot.send_message(gid, "🔔 <i>Напоминание подписчикам</i>" + tags(ch), reply_to_message_id=mid,
                                   allow_sending_without_reply=True)
        except Exception as ex:
            logging.error("Уведомления: не отправил в %s: %s", gid, ex)
