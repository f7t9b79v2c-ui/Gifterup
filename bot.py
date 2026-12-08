import logging
import os

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandStart
from aiogram.types import (CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup,
                           MenuButtonWebApp, Message, PreCheckoutQuery, WebAppInfo)

import game

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
WEBAPP_URL = os.getenv("WEBAPP_URL", "")
CHANNEL = os.getenv("CHANNEL_CHAT", "@kPo4wVFR442MzRi")
SUPPORT = "barsikhdidh"
BANNER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "banner.png")
dp = Dispatcher()

MENU = ("<b>🎁 Главное меню</b>\n\n"
        "Открывай кейсы, улучшай подарки и выводи награды.\n\n"
        "🚀 <b>Открой приложение</b> — кнопка ниже\n"
        "🎯 <b>Выполняй задания</b> — в приложении или прямо здесь\n"
        "💰 <b>Забирай награду</b> — она приходит на баланс, вывод — в приложении\n\n"
        f"💬 Поддержка — @{SUPPORT}")


def menu_kb():
    rows = []
    if WEBAPP_URL:
        rows.append([InlineKeyboardButton(text="🚀 Открыть приложение", web_app=WebAppInfo(url=WEBAPP_URL))])
    rows.append([InlineKeyboardButton(text="🎯 Задания", callback_data="tasks"),
                 InlineKeyboardButton(text="👤 Профиль", callback_data="profile")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def back_kb(extra=None):
    rows = list(extra or [])
    rows.append([InlineKeyboardButton(text="⬅️ Назад", callback_data="menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def edit(cb: CallbackQuery, text: str, kb):
    try:
        if cb.message.photo:
            await cb.message.edit_caption(caption=text, reply_markup=kb, parse_mode="HTML")
        else:
            await cb.message.edit_text(text, reply_markup=kb, parse_mode="HTML")
    except Exception:
        pass


async def subscribed(bot: Bot, uid: int):
    m = await bot.get_chat_member(CHANNEL, uid)
    return not (m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member))


@dp.message(CommandStart())
async def start(m: Message):
    if os.path.exists(BANNER):
        try:
            await m.answer_photo(FSInputFile(BANNER), caption=MENU, reply_markup=menu_kb(), parse_mode="HTML")
            return
        except Exception:
            logging.exception("Не удалось отправить banner.png, шлю меню текстом")
    await m.answer(MENU, reply_markup=menu_kb(), parse_mode="HTML")


@dp.callback_query(F.data == "menu")
async def menu(cb: CallbackQuery):
    await edit(cb, MENU, menu_kb())
    await cb.answer()


def tasks_view(uid: int):
    st = game.state(uid)
    lines, rows = ["<b>🎯 Задания</b>\n"], []
    for t in st["tasks"]:
        lines.append(f"{'✅' if t['done'] else '🔸'} {t['title']} — <b>+{t['reward']} ⭐</b>")
        if not t["done"]:
            rows.append([InlineKeyboardButton(text="Подписаться", url=f"https://t.me/{t['link']}"),
                         InlineKeyboardButton(text="Проверить", callback_data=f"claim:{t['id']}")])
    lines.append("\nЗвёзды приходят на баланс в приложении.")
    return "\n".join(lines), back_kb(rows)


@dp.callback_query(F.data == "tasks")
async def tasks(cb: CallbackQuery):
    text, kb = tasks_view(cb.from_user.id)
    await edit(cb, text, kb)
    await cb.answer()


@dp.callback_query(F.data.startswith("claim:"))
async def claim(cb: CallbackQuery):
    try:
        if not await subscribed(cb.bot, cb.from_user.id):
            await cb.answer("Сначала подпишись на канал", show_alert=True)
            return
        r = game.claim(cb.from_user.id, cb.data.split(":", 1)[1])
    except ValueError as e:
        await cb.answer(str(e), show_alert=True)
        return
    except Exception:
        await cb.answer("Не удалось проверить подписку, попробуй позже", show_alert=True)
        return
    await cb.answer(f"+{r['reward']} ⭐ на баланс!", show_alert=True)
    text, kb = tasks_view(cb.from_user.id)
    await edit(cb, text, kb)


@dp.callback_query(F.data == "profile")
async def profile(cb: CallbackQuery):
    st = game.state(cb.from_user.id)
    total = sum(game.TIERS[i["tier"]][2] for i in st["items"])
    done = sum(t["done"] for t in st["tasks"])
    text = (f"<b>👤 Профиль</b>\n\nID: <code>{cb.from_user.id}</code>\n"
            f"Баланс: <b>{st['balance']} ⭐</b>\n"
            f"Предметов: <b>{len(st['items'])}</b> на {total} ⭐\n"
            f"Заданий выполнено: {done}/{len(st['tasks'])}\n\n💬 Поддержка — @{SUPPORT}")
    await edit(cb, text, back_kb())
    await cb.answer()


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


@dp.message(Command("cred"))
async def cred(m: Message):
    if m.from_user.id not in game.ADMINS:
        return
    try:
        _, uid, tier = m.text.split()
        amount = game.TIERS[int(tier)][2] * game.SELL // 10
        game.credit(int(uid), amount, f"nft:{uid}:{m.message_id}")
    except Exception:
        await m.answer("Формат: /cred <id пользователя> <номер NFT>")
        return
    await m.answer(f"Начислено {amount} ⭐")
    try:
        await m.bot.send_message(int(uid), f"NFT принят, баланс пополнен на {amount} ⭐")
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


async def setup(bot: Bot):
    """Кнопка «Играть» рядом с полем ввода."""
    if not WEBAPP_URL:
        logging.warning("WEBAPP_URL не задан: кнопки открытия приложения не появятся")
        return
    try:
        await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
            text="Играть", web_app=WebAppInfo(url=WEBAPP_URL)))
    except Exception:
        logging.exception("Не удалось поставить кнопку меню")


def make_bot() -> Bot:
    if not BOT_TOKEN:
        raise RuntimeError("Не задана переменная BOT_TOKEN")
    return Bot(BOT_TOKEN)
