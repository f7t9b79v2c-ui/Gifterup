import os
import random
import secrets
import sqlite3

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")

# Вес определяет вероятность награды.
# Пример: 70 + 25 + 5 = 100, то есть шансы 70%, 25%, 5%.
CASES = {
    "starter": {
        "name": "Стартовый кейс",
        "price": 10,  # цена в Telegram Stars
        "rewards": [
            {"name": "Обычная награда", "weight": 70},
            {"name": "Редкая награда", "weight": 25},
            {"name": "Особая награда", "weight": 5},
        ],
    },
    "premium": {
        "name": "Премиум-кейс",
        "price": 50,
        "rewards": [
            {"name": "Обычная награда", "weight": 50},
            {"name": "Редкая награда", "weight": 35},
            {"name": "Особая награда", "weight": 15},
        ],
    },
}

# На Railway файловая система сбрасывается при каждом деплое.
# Чтобы заказы не пропадали, подключи Volume и задай DB_PATH=/data/cases.sqlite3
DB_PATH = os.getenv("DB_PATH", "cases.sqlite3")
db = sqlite3.connect(DB_PATH)
db.execute(
    """
    CREATE TABLE IF NOT EXISTS orders (
        payload TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        case_id TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pending',
        reward TEXT
    )
    """
)
db.commit()

dp = Dispatcher()


def odds_text(case: dict) -> str:
    total = sum(item["weight"] for item in case["rewards"])
    return "\n".join(
        f"• {item['name']} — {item['weight'] / total * 100:.0f}%"
        for item in case["rewards"]
    )


def choose_reward(case: dict) -> str:
    rewards = case["rewards"]
    return random.choices(
        [item["name"] for item in rewards],
        weights=[item["weight"] for item in rewards],
        k=1,
    )[0]


@dp.message(CommandStart())
async def start(message: Message):
    buttons = [
        [
            InlineKeyboardButton(
                text=f"{case['name']} — {case['price']} ⭐",
                callback_data=f"case:{case_id}",
            )
        ]
        for case_id, case in CASES.items()
    ]
    await message.answer(
        "Выберите кейс. Перед оплатой проверьте шансы выпадения:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.callback_query(F.data.startswith("case:"))
async def open_case(callback: CallbackQuery):
    case_id = callback.data.split(":", 1)[1]
    case = CASES.get(case_id)
    if not case:
        await callback.answer("Такого кейса нет.", show_alert=True)
        return

    payload = f"{callback.from_user.id}:{case_id}:{secrets.token_urlsafe(12)}"
    db.execute(
        "INSERT INTO orders(payload, user_id, case_id) VALUES (?, ?, ?)",
        (payload, callback.from_user.id, case_id),
    )
    db.commit()

    await callback.message.answer(
        f"{case['name']}\n"
        f"Цена: {case['price']} ⭐\n\n"
        f"Шансы:\n{odds_text(case)}\n\n"
        "Награда выбирается случайно после подтверждения оплаты."
    )

    await callback.bot.send_invoice(
        chat_id=callback.from_user.id,
        title=case["name"],
        description="Оплата открытия кейса в Telegram Stars",
        payload=payload,
        provider_token="",  # Для Telegram Stars оставляется пустым
        currency="XTR",
        prices=[LabeledPrice(label=case["name"], amount=case["price"])],
    )
    await callback.answer()


@dp.pre_checkout_query()
async def pre_checkout(query: PreCheckoutQuery):
    row = db.execute(
        "SELECT user_id, case_id, status FROM orders WHERE payload = ?",
        (query.invoice_payload,),
    ).fetchone()
    valid = False
    if row:
        user_id, case_id, status = row
        case = CASES.get(case_id)
        valid = (
            user_id == query.from_user.id
            and status == "pending"
            and case is not None
            and query.currency == "XTR"
            and query.total_amount == case["price"]
        )

    await query.answer(
        ok=valid,
        error_message=None if valid else "Не удалось проверить заказ. Попробуйте снова.",
    )


@dp.message(F.successful_payment)
async def payment_success(message: Message):
    payment = message.successful_payment
    payload = payment.invoice_payload

    db.execute("BEGIN IMMEDIATE")
    row = db.execute(
        "SELECT user_id, case_id, status FROM orders WHERE payload = ?",
        (payload,),
    ).fetchone()

    if not row:
        db.rollback()
        await message.answer(
            "Платёж получен, но заказ не найден. Обратитесь к поддержке и укажите "
            "время платежа."
        )
        return

    user_id, case_id, status = row
    case = CASES.get(case_id)

    if (
        status != "pending"
        or user_id != message.from_user.id
        or not case
        or payment.currency != "XTR"
        or payment.total_amount != case["price"]
    ):
        db.rollback()
        await message.answer(
            "Не удалось автоматически сопоставить платёж с заказом. "
            "Обратитесь к поддержке."
        )
        return

    reward = choose_reward(case)
    db.execute(
        "UPDATE orders SET status = 'paid', reward = ? "
        "WHERE payload = ? AND status = 'pending'",
        (reward, payload),
    )
    db.commit()

    await message.answer(f"Кейс открыт! Ваша награда: <b>{reward}</b>", parse_mode="HTML")


def make_bot() -> Bot:
    if not BOT_TOKEN:
        raise RuntimeError("Не задана переменная BOT_TOKEN")
    return Bot(BOT_TOKEN)
