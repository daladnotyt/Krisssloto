# Крис Лото — Telegram Bingo Bot

## Команды
/start — меню
/newgame — создать игру (админ чата)
/join — войти в игру
/card — показать карточку
/draw — вытянуть число (админ)
/autodraw — автотяга чисел каждые 10 секунд (админ)
/stopdraw — остановить автотягу (админ)
/check — проверить бинго
/players — список игроков
/stopgame — остановить игру (админ)
/help — помощь

## Railway
1. Загрузите файлы в GitHub.
2. Railway → New Project → GitHub Repository.
3. Variables → добавьте BOT_TOKEN.
4. Deploy.
5. Добавьте бота в чат и сделайте администратором.

## Локальный запуск
```bash
pip install -r requirements.txt
cp .env.example .env
python bot.py
```
