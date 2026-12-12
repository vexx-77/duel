import os
from datetime import timedelta, timezone
from dotenv import load_dotenv


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
GLOBAL_DIR = os.path.join(DATA_DIR, "global")
LOG_DIR = os.path.join(DATA_DIR, "logs")
LOG_MAX = 20 * 1024 * 1024
USERS_DIR = os.path.join(GLOBAL_DIR, "users")
GROUPS_DIR = os.path.join(GLOBAL_DIR, "groups")
for _d in (DATA_DIR, USERS_DIR, GROUPS_DIR):
    os.makedirs(_d, exist_ok=True)
load_dotenv(os.path.join(BASE_DIR, ".env"))

TOKEN = (os.getenv("token") or "").strip()
ADMIN_IDS = {int(x) for x in (os.getenv("admin_id") or "").replace(";", ",").split(",") if x.strip().lstrip("-").isdigit()}


def _del_time():
    v = str(os.getenv("del_time") or "").strip()
    if not v.lstrip("-").isdigit():
        return 60
    return max(0, min(86400, int(v)))


DEL_TIME = _del_time()


def _dice_timeout():
    try:
        return max(3.0, float(str(os.getenv("dice_timeout") or "").strip().replace(",", ".")))
    except ValueError:
        return 10.0


DICE_TIMEOUT = _dice_timeout()  # сек: сколько ждём ответ Telegram на бросок кубика


def cap(sec):
    return min(sec, DEL_TIME) if DEL_TIME else 0


START_COINS = 100
START_RATING = 100
INFO_TTL = DEL_TIME
ERR_TTL = cap(8)
CANCEL_TTL = cap(15)
RESULT_TTL = DEL_TIME
CHALLENGE_TIMEOUT = 300
TURN_TIMEOUT = 180
DICE_ANIM = 4
DAILY_CD = 24 * 3600
WORK_CD = 10800
FLEE_CONFIRM = 5
SLOT_PRICE = 300
PICK_TTL = 60
PICK_MAX = 8
TX_FREE_DAY = 500
TX_FEE = 1.5
TX_CD = 300
TX_CONFIRM = 150
TX_CONFIRM2 = 5000
TX_TTL = 90
WORK_CURVE = ((3, 1.0), (6, 2.3), (9, 3.5), (12, 5.0))
ELO_K = 16
ELO_SCALE = 200
LOSS_RATIO = 0.6
FLOOD_DELAY = 1.0
STREAK_BONUS_CAP = 300
UNAME_CHECK = 6 * 3600
NAME_MAX = 20
TOP_SIZE = 10
PAGE_SIZE = 10
PERSONAL_XH_MAX = 1000
REFUSE_CD = 60
PERSONAL_HISTORY_MAX = 1000
WATCH_EVERY = 20
PENDING_TTL = 300
INPUT_TTL = 90
KEEP_LAST = 7
STALE_TTL = 900
BAD_IDS = {777000, 1087968824, 136817688, 1271266957}

DUEL_FIRST_SHOT = 5
DUEL_CHANCE = 10
DUEL_AIM = 5
DUEL_MAX_AIM = 2
DUEL_LONG_AT = 20
DUEL_DRAW_AT = 100

RR_CHAMBERS = 6
RR_SPINS = 1


MSK = timezone(timedelta(hours=3))
DIV = "━━━━━ ✦ ━━━━━"
ANON = "Анонимный стрелок."
GROUPS = ("group", "supergroup")

RANKS = [(1600, "👑 Легенда"), (1200, "🏆 Чемпион"), (850, "💎 Мастер"), (550, "🔥 Ветеран"),
         (350, "🎖 Снайпер"), (195, "🎯 Стрелок"), (0, "🌱 Новичок")]

JOBS = [
    ("разгрузка фуры с арбузами", 60, 130), ("ремонт роутера для соседа", 50, 120),
    ("смена за барной стойкой", 70, 140), ("выгул шести собак разом", 40, 110),
    ("помощь с переездом", 60, 150), ("раздача листовок у метро", 30, 90),
    ("сборка шкафа без инструкции", 80, 160), ("продажа старого велосипеда", 50, 200),
]

DUEL_MISS = [
    "{} стреляет — пуля свистит мимо уха.",
    "{} жмёт на спуск. Мимо.",
    "{} мажет: рука дрогнула.",
    "У {} осечка.",
    "{} попадает в стену за спиной соперника.",
    "{} стреляет и сбивает чью-то шляпу. Не ту.",
]

GAMES = {
    "duel": ("🎯", "ДУЭЛЬ", "Дуэль"),
    "rr": ("🔫", "РУССКАЯ РУЛЕТКА", "Русская рулетка"),
    "dice": ("🎲", "КУБИК", "Кубик"),
    "rps": ("✊", "КАМЕНЬ-НОЖНИЦЫ-БУМАГА", "Камень-ножницы-бумага"),
}
NF_KINDS = ("gold", "sale", "tour")  # уведомления: золотые пол часа, распродажа шляп, турнир
STAT_KEYS = ("duel_w", "duel_l", "rr_w", "rr_l", "dice_w", "dice_l", "rps_w", "rps_l", "won", "lost")
STAT_COLS = {"duel": ("duel_w", "duel_l"), "rr": ("rr_w", "rr_l"), "dice": ("dice_w", "dice_l"),
            "rps": ("rps_w", "rps_l")}
DICE_FAIR = "🛡 Кубик бросает сам Telegram — бот не может подкрутить результат."
NOT_YOURS = "Это не твоя кнопка"

BOT_NAME = "Бот"
