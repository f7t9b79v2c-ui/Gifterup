import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
# Публичный адрес сервиса на Railway, например https://gifterup-production.up.railway.app
WEBAPP_URL = os.getenv("WEBAPP_URL", "")

dp = Dispatcher()


@dp.message(CommandStart())
async def start(message: Message):
    rows = []
    if WEBAPP_URL:
        rows.append(
            [InlineKeyboardButton(text="Открыть магазин", web_app=WebAppInfo(url=WEBAPP_URL))]
        )
    kb = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
    await message.answer(
        "Привет! Здесь можно купить подписки на нейросети.", reply_markup=kb
    )


@dp.message(F.text)
async def fallback(message: Message):
    await message.answer("Нажми /start, чтобы открыть магазин.")


def make_bot() -> Bot:
    if not BOT_TOKEN:
        raise RuntimeError("Не задана переменная BOT_TOKEN")
    return Bot(BOT_TOKEN)
