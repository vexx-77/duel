# 🤠 Duel — игровой бот для Telegram

Дуэль, русская рулетка и кубик, рейтинг ELO, пули на ставки, шляпы, события, турниры. Работает в любых группах, без доната и pay-to-win.

## Запуск
```
/app/main.py     # точка входа, остальные модули лежат рядом: config, util, storage, core, pick, games, social, money, menus, nick, ctx, evlog, hats, season, events, tourney, dday, quests, units, backup
/app/.env        # token, del_time (см. .env.example)
/app/data/       # статистика пользователей по группам: group_<id>/user_<id>.json
/app/data/global/ # users/user_<id>.json (общие данные и личная история), groups/group_<id>.json (история группы)
```
```
pip install -r requirements.txt
python main.py
```
Сделай бота админом группы с правом удалять сообщения — без него игра на паузе.

`del_time` — через сколько секунд бот удаляет свои сообщения (0 — не удалять, максимум 86400). В личке сообщения не удаляются.


## Лицензия

Все права защищены. Использование, копирование и распространение кода без письменного разрешения автора запрещено. См. [LICENSE](LICENSE).
