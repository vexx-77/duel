# 🤠 Duel — игровой бот для Telegram-группы

Дуэли в стиле Iris, рейтинг ELO, золото на ставки. Работает только в одной группе, без магазинов и доната.

## Запуск
```
/app/bot.py
/app/.env        # token, allowed_group, bot_admin (см. .env.example)
/app/data/       # база game.db создаётся сама
```
```
pip install -r requirements.txt
python bot.py
```
Сделай бота админом группы с правом удалять сообщения: так он чистит чат и видит команды без слэша.
