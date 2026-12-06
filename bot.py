from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject
from aiogram.types import (Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton,
                           PreCheckoutQuery, WebAppInfo)
import config, db, subs

bot = Bot(config.BOT_TOKEN)
dp = Dispatcher()
is_admin = lambda uid: uid in config.ADMIN_IDS

def sub_kb():
    rows = [[InlineKeyboardButton(text=f"📢 {c['title']}", url=c["url"])] for c in config.CHANNELS]
    rows.append([InlineKeyboardButton(text="✅ Проверить подписку", callback_data="check_sub")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

def main_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🎁 Открыть GiftUp", web_app=WebAppInfo(url=config.WEBAPP_URL))],
        [InlineKeyboardButton(text="🛟 Поддержка", url=config.SUPPORT_URL)]])

@dp.message(Command("start"))
async def start(m: Message):
    await db.upsert_user(m.from_user.id, m.from_user.username, m.from_user.first_name)
    st = await subs.check_all(bot, m.from_user.id)
    if all(st.values()):
        await m.answer("🎁 Добро пожаловать в GiftUp! Открывай боксы и выигрывай подарки.", reply_markup=main_kb())
    else:
        await m.answer("Для доступа подпишись на обязательные каналы:", reply_markup=sub_kb())

@dp.callback_query(F.data == "check_sub")
async def check_sub(c: CallbackQuery):
    st = await subs.check_all(bot, c.from_user.id)
    if all(st.values()):
        await c.message.edit_text("✅ Подписка подтверждена! Доступ открыт.", reply_markup=main_kb())
    else:
        await c.answer("Подписка найдена не на все каналы 🙁", show_alert=True)

@dp.message(Command("support"))
async def support(m: Message):
    await m.answer("Связь с поддержкой:", reply_markup=InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🛟 Написать в поддержку", url=config.SUPPORT_URL)]]))

# ---- Telegram Stars ----
@dp.pre_checkout_query()
async def pre_checkout(q: PreCheckoutQuery):
    ok = q.currency == "XTR" and q.invoice_payload.startswith(f"topup:{q.from_user.id}:")
    await q.answer(ok=ok, error_message=None if ok else "Неверный платёж")

@dp.message(F.successful_payment)
async def paid(m: Message):
    sp = m.successful_payment
    coins = sp.total_amount * config.STARS_TO_COINS
    if await db.credit_stars(m.from_user.id, sp.total_amount, sp.telegram_payment_charge_id, coins):
        await m.answer(f"✅ Баланс пополнен на {coins} 🪙")
        for a in config.ADMIN_IDS:
            try: await bot.send_message(a, f"⭐ {sp.total_amount} Stars от {m.from_user.id} (@{m.from_user.username})")
            except Exception: pass

# ---- Админка ----
async def notify_admins(text, kb=None):
    for a in config.ADMIN_IDS:
        try: await bot.send_message(a, text, reply_markup=kb)
        except Exception: pass

@dp.message(Command("stats"))
async def stats(m: Message):
    if not is_admin(m.from_user.id): return
    s = await db.stats()
    await m.answer(f"Пользователей: {s['u']}\nStars получено: {s['stars']}\nОткрытий: {s['spins']}\nМаржа (ставки − выигрыши): {s['profit']}")

@dp.message(Command("nft"))
async def nft_list(m: Message):
    if not is_admin(m.from_user.id): return
    rows = await db.pending_nft()
    await m.answer("\n".join(f"#{r['id']} user {r['user_id']}: {r['comment']}" for r in rows) or "Заявок нет.\n/credit <id> <монеты> — зачислить")

@dp.message(Command("credit"))
async def credit(m: Message, command: CommandObject):
    if not is_admin(m.from_user.id): return
    try: pid, amt = map(int, command.args.split())
    except Exception: return await m.answer("Формат: /credit <id заявки> <монеты>")
    if amt <= 0: return await m.answer("Сумма должна быть > 0")
    uid = await db.approve_nft(pid, amt)
    if not uid: return await m.answer("Заявка не найдена или уже обработана")
    await m.answer(f"✅ Заявка #{pid}: {amt} 🪙 → {uid}")
    try: await bot.send_message(uid, f"✅ Ваш подарок/NFT принят. Зачислено {amt} 🪙")
    except Exception: pass

@dp.callback_query(F.data.startswith("nft_no:"))
async def nft_no(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer()
    pid = int(c.data.split(":")[1]); uid = await db.reject_nft(pid)
    if uid:
        await c.message.edit_text(c.message.text + "\n❌ Отклонено")
        try: await bot.send_message(uid, f"Заявка #{pid} отклонена. Вопросы — в поддержку: {config.SUPPORT_URL}")
        except Exception: pass

@dp.callback_query(F.data.startswith("wd:"))
async def wd(c: CallbackQuery):
    if not is_admin(c.from_user.id): return await c.answer()
    _, act, i = c.data.split(":")
    item = await db.resolve_withdraw(int(i), act == "ok")
    if not item: return await c.answer("Уже обработано", show_alert=True)
    await c.message.edit_text(c.message.text + ("\n✅ Выдано" if act == "ok" else "\n❌ Отклонено, приз возвращён"))
    try:
        await bot.send_message(item["user_id"], f"{item['emoji']} {item['name']}: " + ("отправлен вам администратором." if act == "ok" else f"вывод отклонён, приз в инвентаре. Поддержка: {config.SUPPORT_URL}"))
    except Exception: pass

async def notify_withdraw(user, item):
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Выдано", callback_data=f"wd:ok:{item['id']}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wd:no:{item['id']}")]])
    await notify_admins(f"📤 Заявка на вывод #{item['id']}\n{item['emoji']} {item['name']} ({item['value']} 🪙)\n"
                        f"Пользователь: {user['id']} @{user['username']}\ntg://user?id={user['id']}", kb)

async def notify_nft(user, pid, comment):
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Отклонить", callback_data=f"nft_no:{pid}")]])
    await notify_admins(f"🎁 Заявка на пополнение подарком/NFT #{pid}\nUser {user['id']} @{user['username']}\nКомментарий: {comment}\n"
                        f"Проверьте получение на {config.NFT_RECEIVER}, затем: /credit {pid} <монеты>", kb)
