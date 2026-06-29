import asyncio
import os
import random
from datetime import datetime
from typing import Dict, List, Optional

import aiosqlite
from aiogram import Bot, Dispatcher, F
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.filters import Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()}
DB_PATH = os.getenv("DB_PATH", "kriss_loto.db")

if not BOT_TOKEN:
    raise RuntimeError("Не найден BOT_TOKEN. Добавь токен в Railway Variables или в файл .env")

bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

CARD_SIZE = 5
MAX_NUMBER = 75
AUTO_DRAW_SECONDS = 10

auto_tasks: Dict[int, asyncio.Task] = {}


def main_menu() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎮 Новая игра", callback_data="newgame"), InlineKeyboardButton(text="🎟 Войти", callback_data="join")],
        [InlineKeyboardButton(text="🎫 Моя карточка", callback_data="card"), InlineKeyboardButton(text="🎱 Тянуть число", callback_data="draw")],
        [InlineKeyboardButton(text="🏆 Проверить БИНГО", callback_data="check"), InlineKeyboardButton(text="👥 Игроки", callback_data="players")],
        [InlineKeyboardButton(text="🛑 Стоп игра", callback_data="stopgame")]
    ])


def generate_card() -> List[List[int]]:
    # Классическая карточка 5x5 по колонкам B-I-N-G-O: 1-15,16-30,31-45,46-60,61-75
    columns = [random.sample(range(1 + i * 15, 16 + i * 15), CARD_SIZE) for i in range(CARD_SIZE)]
    card = [[columns[col][row] for col in range(CARD_SIZE)] for row in range(CARD_SIZE)]
    card[2][2] = 0  # free cell
    return card


def card_to_text(card: List[List[int]], drawn: List[int]) -> str:
    text = "🎟 <b>КАРТОЧКА КРИС ЛОТО</b>\n\n"
    text += "<code> B   I   N   G   O </code>\n"
    for row in card:
        parts = []
        for n in row:
            if n == 0:
                parts.append("⭐")
            elif n in drawn:
                parts.append("✅")
            else:
                parts.append(f"{n:02d}")
        text += "<code>" + "  ".join(parts) + "</code>\n"
    text += "\n✅ — выпавшее число, ⭐ — свободная клетка"
    return text


def check_bingo(card: List[List[int]], drawn: List[int]) -> bool:
    def marked(n: int) -> bool:
        return n == 0 or n in drawn

    for row in card:
        if all(marked(n) for n in row):
            return True
    for col in range(CARD_SIZE):
        if all(marked(card[row][col]) for row in range(CARD_SIZE)):
            return True
    if all(marked(card[i][i]) for i in range(CARD_SIZE)):
        return True
    if all(marked(card[i][CARD_SIZE - 1 - i]) for i in range(CARD_SIZE)):
        return True
    return False


def card_pack(card: List[List[int]]) -> str:
    return ";".join(",".join(map(str, row)) for row in card)


def card_unpack(data: str) -> List[List[int]]:
    return [[int(x) for x in row.split(",")] for row in data.split(";")]


async def init_db():
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS games (
            chat_id INTEGER PRIMARY KEY,
            active INTEGER NOT NULL,
            numbers_left TEXT NOT NULL,
            drawn TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS players (
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            card TEXT NOT NULL,
            joined_at TEXT NOT NULL,
            PRIMARY KEY (chat_id, user_id)
        )
        """)
        await db.commit()


async def is_chat_admin(message: Message) -> bool:
    if message.from_user and message.from_user.id in ADMIN_IDS:
        return True
    try:
        member = await bot.get_chat_member(message.chat.id, message.from_user.id)
        return member.status in {"creator", "administrator"}
    except Exception:
        return False


async def get_game(chat_id: int) -> Optional[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM games WHERE chat_id=?", (chat_id,))
        row = await cur.fetchone()
        if not row:
            return None
        return {
            "chat_id": row["chat_id"],
            "active": bool(row["active"]),
            "numbers_left": [int(x) for x in row["numbers_left"].split(",") if x],
            "drawn": [int(x) for x in row["drawn"].split(",") if x],
        }


async def save_game(chat_id: int, active: bool, numbers_left: List[int], drawn: List[int]):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR REPLACE INTO games(chat_id, active, numbers_left, drawn, created_at) VALUES(?,?,?,?,?)",
            (chat_id, int(active), ",".join(map(str, numbers_left)), ",".join(map(str, drawn)), datetime.utcnow().isoformat())
        )
        await db.commit()


async def add_player(chat_id: int, user_id: int, name: str, card: List[List[int]]):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute(
            "INSERT OR IGNORE INTO players(chat_id, user_id, name, card, joined_at) VALUES(?,?,?,?,?)",
            (chat_id, user_id, name, card_pack(card), datetime.utcnow().isoformat())
        )
        await db.commit()


async def get_player(chat_id: int, user_id: int) -> Optional[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM players WHERE chat_id=? AND user_id=?", (chat_id, user_id))
        row = await cur.fetchone()
        if not row:
            return None
        return {"user_id": row["user_id"], "name": row["name"], "card": card_unpack(row["card"])}


async def get_players(chat_id: int) -> List[dict]:
    async with aiosqlite.connect(DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        cur = await db.execute("SELECT * FROM players WHERE chat_id=? ORDER BY joined_at", (chat_id,))
        rows = await cur.fetchall()
        return [{"user_id": r["user_id"], "name": r["name"], "card": card_unpack(r["card"])} for r in rows]


async def clear_players(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("DELETE FROM players WHERE chat_id=?", (chat_id,))
        await db.commit()


async def cmd_start_like(message: Message):
    await message.answer(
        "🎱 <b>КРИС ЛОТО</b>\n\n"
        "Игра БИНГО для Telegram-чата.\n\n"
        "👑 Админ запускает игру командой /newgame\n"
        "🎟 Игроки входят через /join\n"
        "🎱 Админ тянет числа через /draw\n"
        "🏆 Игрок проверяет победу через /check\n\n"
        "Выбирай действие ниже 👇",
        reply_markup=main_menu()
    )


@dp.message(Command("start", "help"))
async def start(message: Message):
    await cmd_start_like(message)


@dp.message(Command("newgame"))
async def newgame(message: Message):
    if not await is_chat_admin(message):
        await message.answer("⛔ Создать игру может только админ чата.")
        return
    chat_id = message.chat.id
    if chat_id in auto_tasks:
        auto_tasks[chat_id].cancel()
        auto_tasks.pop(chat_id, None)
    await clear_players(chat_id)
    await save_game(chat_id, True, list(range(1, MAX_NUMBER + 1)), [])
    await message.answer(
        "🎉 <b>НОВАЯ ИГРА КРИС ЛОТО НАЧАЛАСЬ!</b>\n\n"
        "🎟 Чтобы участвовать, нажми /join\n"
        "🎱 Когда все зайдут, админ тянет числа через /draw\n"
        "🏆 Для проверки победы — /check",
        reply_markup=main_menu()
    )


@dp.message(Command("join"))
async def join(message: Message):
    game = await get_game(message.chat.id)
    if not game or not game["active"]:
        await message.answer("❌ Активной игры нет. Админ должен написать /newgame")
        return
    player = await get_player(message.chat.id, message.from_user.id)
    if player:
        await message.answer("✅ Ты уже в игре. Твоя карточка:")
        await message.answer(card_to_text(player["card"], game["drawn"]))
        return
    card = generate_card()
    await add_player(message.chat.id, message.from_user.id, message.from_user.full_name, card)
    await message.answer(f"🎟 <b>{message.from_user.full_name}</b>, ты в игре!")
    await message.answer(card_to_text(card, game["drawn"]))


@dp.message(Command("card"))
async def card(message: Message):
    game = await get_game(message.chat.id)
    if not game:
        await message.answer("❌ Игры сейчас нет.")
        return
    player = await get_player(message.chat.id, message.from_user.id)
    if not player:
        await message.answer("❌ Ты ещё не участвуешь. Напиши /join")
        return
    await message.answer(card_to_text(player["card"], game["drawn"]))


async def draw_one(chat_id: int) -> Optional[int]:
    game = await get_game(chat_id)
    if not game or not game["active"] or not game["numbers_left"]:
        return None
    n = random.choice(game["numbers_left"])
    game["numbers_left"].remove(n)
    game["drawn"].append(n)
    await save_game(chat_id, True, game["numbers_left"], game["drawn"])
    return n


async def check_auto_winners(chat_id: int) -> List[dict]:
    game = await get_game(chat_id)
    if not game:
        return []
    players = await get_players(chat_id)
    return [p for p in players if check_bingo(p["card"], game["drawn"])]


@dp.message(Command("draw"))
async def draw(message: Message):
    if not await is_chat_admin(message):
        await message.answer("⛔ Тянуть числа может только админ чата.")
        return
    game = await get_game(message.chat.id)
    if not game or not game["active"]:
        await message.answer("❌ Активной игры нет.")
        return
    n = await draw_one(message.chat.id)
    if n is None:
        await message.answer("🏁 Числа закончились или игра остановлена.")
        return
    game = await get_game(message.chat.id)
    await message.answer(
        f"🎱 <b>Выпало число: {n}</b>\n\n"
        f"📌 Всего выпало: {len(game['drawn'])}\n"
        f"🔢 Последние числа: {', '.join(map(str, game['drawn'][-10:]))}"
    )
    winners = await check_auto_winners(message.chat.id)
    if winners:
        await save_game(message.chat.id, False, game["numbers_left"], game["drawn"])
        await message.answer("🏆 <b>БИНГО!</b>\n\n" + "\n".join(f"🎉 Победитель: <b>{w['name']}</b>" for w in winners[:5]))


async def auto_draw_loop(chat_id: int):
    try:
        while True:
            await asyncio.sleep(AUTO_DRAW_SECONDS)
            n = await draw_one(chat_id)
            if n is None:
                await bot.send_message(chat_id, "🏁 Автотяга остановлена: игра закончилась.")
                break
            game = await get_game(chat_id)
            await bot.send_message(chat_id, f"🎱 Выпало число: <b>{n}</b>\n📌 Выпало всего: {len(game['drawn'])}")
            winners = await check_auto_winners(chat_id)
            if winners:
                await save_game(chat_id, False, game["numbers_left"], game["drawn"])
                await bot.send_message(chat_id, "🏆 <b>БИНГО!</b>\n\n" + "\n".join(f"🎉 Победитель: <b>{w['name']}</b>" for w in winners[:5]))
                break
    except asyncio.CancelledError:
        pass
    finally:
        auto_tasks.pop(chat_id, None)


@dp.message(Command("autodraw"))
async def autodraw(message: Message):
    if not await is_chat_admin(message):
        await message.answer("⛔ Автотягу может включить только админ.")
        return
    game = await get_game(message.chat.id)
    if not game or not game["active"]:
        await message.answer("❌ Активной игры нет.")
        return
    if message.chat.id in auto_tasks:
        await message.answer("✅ Автотяга уже включена.")
        return
    auto_tasks[message.chat.id] = asyncio.create_task(auto_draw_loop(message.chat.id))
    await message.answer(f"▶️ Автотяга включена. Число будет выпадать каждые {AUTO_DRAW_SECONDS} секунд.")


@dp.message(Command("stopdraw"))
async def stopdraw(message: Message):
    if not await is_chat_admin(message):
        await message.answer("⛔ Только админ.")
        return
    task = auto_tasks.pop(message.chat.id, None)
    if task:
        task.cancel()
        await message.answer("⏸ Автотяга остановлена.")
    else:
        await message.answer("ℹ️ Автотяга не включена.")


@dp.message(Command("check"))
async def check_cmd(message: Message):
    game = await get_game(message.chat.id)
    if not game or not game["active"]:
        await message.answer("❌ Активной игры нет.")
        return
    player = await get_player(message.chat.id, message.from_user.id)
    if not player:
        await message.answer("❌ Ты не участвуешь. Напиши /join")
        return
    if check_bingo(player["card"], game["drawn"]):
        await save_game(message.chat.id, False, game["numbers_left"], game["drawn"])
        if message.chat.id in auto_tasks:
            auto_tasks[message.chat.id].cancel()
            auto_tasks.pop(message.chat.id, None)
        await message.answer(f"🏆 <b>БИНГО!</b>\n\n🎉 Победитель: <b>{player['name']}</b>")
    else:
        await message.answer("❌ Пока БИНГО нет. Ждём следующие числа 🎱")


@dp.message(Command("players"))
async def players_cmd(message: Message):
    players = await get_players(message.chat.id)
    if not players:
        await message.answer("👥 Игроков пока нет.")
        return
    text = "👥 <b>ИГРОКИ В КРИС ЛОТО:</b>\n\n"
    for i, p in enumerate(players, 1):
        text += f"{i}. {p['name']}\n"
    await message.answer(text)


@dp.message(Command("stopgame"))
async def stopgame(message: Message):
    if not await is_chat_admin(message):
        await message.answer("⛔ Остановить игру может только админ.")
        return
    game = await get_game(message.chat.id)
    if not game:
        await message.answer("❌ Игры нет.")
        return
    if message.chat.id in auto_tasks:
        auto_tasks[message.chat.id].cancel()
        auto_tasks.pop(message.chat.id, None)
    await save_game(message.chat.id, False, game["numbers_left"], game["drawn"])
    await message.answer("🛑 Игра остановлена.")


@dp.callback_query(F.data.in_({"newgame", "join", "card", "draw", "check", "players", "stopgame"}))
async def callbacks(call: CallbackQuery):
    fake = call.message
    fake.from_user = call.from_user
    mapping = {
        "newgame": newgame,
        "join": join,
        "card": card,
        "draw": draw,
        "check": check_cmd,
        "players": players_cmd,
        "stopgame": stopgame,
    }
    await call.answer()
    await mapping[call.data](fake)


async def main():
    await init_db()
    print("Крис Лото запущен")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
