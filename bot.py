import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (InlineKeyboardButton, InlineKeyboardMarkup, Message,
                           PreCheckoutQuery, WebAppInfo)

import game

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
dp = Dispatcher()


@dp.message(CommandStart())
async def start(message: Message):
    kb = None
    if WEBAPP_URL:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="🎁 Открыть кейсы", web_app=WebAppInfo(url=WEBAPP_URL))]])
    await message.answer("Открывай кейсы, улучшай предметы и выводи награды.", reply_markup=kb)


@dp.message(Command("tiers"))
async def tiers(m: Message):
    if m.from_user.id in game.ADMINS:
        await m.answer("\n".join(f"{i}: {t[1]} {t[0]} ({t[2]}⭐){' NFT' if t[3] else ''}" for i, t in enumerate(game.TIERS)))


@dp.message(Command("give"))
async def give(m: Message):
    if m.from_user.id not in game.ADMINS:
        return
    try:
        _, uid, tier = m.text.split()
        iid = game.give(int(uid), int(tier))
    except Exception:
        await m.answer("Формат: /give <id пользователя> <номер предмета>")
        return
    await m.answer(f"Выдано, предмет #{iid}")
    try:
        await m.bot.send_message(int(uid), "Твой NFT внесён, он уже в инвентаре.")
    except Exception:
        pass


@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=q.currency == "XTR" and q.invoice_payload == f"top:{q.from_user.id}",
                   error_message="Не удалось проверить платёж")


@dp.message(F.successful_payment)
async def paid(m: Message):
    p = m.successful_payment
    game.credit(m.from_user.id, p.total_amount, p.telegram_payment_charge_id)
    await m.answer(f"Баланс пополнен на {p.total_amount} ⭐")


def make_bot() -> Bot:
    if not BOT_TOKEN:
        raise RuntimeError("Не задана переменная BOT_TOKEN")
    return Bot(BOT_TOKEN)
