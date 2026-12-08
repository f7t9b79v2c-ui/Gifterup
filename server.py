import asyncio
import os
import time
from contextlib import asynccontextmanager

from aiogram.types import LabeledPrice
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles

load_dotenv()
import bot as bot_module  # noqa: E402
import game  # noqa: E402

WEBAPP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp")
BOT = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global BOT
    task = None
    if bot_module.BOT_TOKEN:
        BOT = bot_module.make_bot()
        await bot_module.setup(BOT)
        task = asyncio.create_task(bot_module.dp.start_polling(BOT))
    yield
    if task:
        task.cancel()


app = FastAPI(lifespan=lifespan)


CHANNEL = os.getenv("CHANNEL_CHAT", "@kPo4wVFR442MzRi")  # бот должен быть админом канала
REQUIRE_SUB = os.getenv("REQUIRE_SUB", "0") == "1"  # 1 = без подписки приложение закрыто
_seen = {}


async def need(b):
    """Проверяет Telegram-подпись и подписку на канал."""
    try:
        uid = game.auth(b.get("init", ""))
    except Exception:
        raise HTTPException(401, "Открой приложение через Telegram")
    if BOT is None or not REQUIRE_SUB or _seen.get(uid, 0) > time.time():
        return uid
    try:
        m = await BOT.get_chat_member(CHANNEL, uid)
    except Exception:
        raise HTTPException(503, "Не удалось проверить подписку, попробуй позже")
    if m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member):
        raise HTTPException(403, "sub")
    _seen[uid] = time.time() + 60
    return uid


def run(fn, *a):
    try:
        return fn(*a)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/health")
async def health():
    return {"ok": True}


@app.post("/api/me")
async def me(b: dict):
    return game.state(await need(b))


@app.post("/api/open")
async def open_(b: dict):
    return run(game.open_case, await need(b), b.get("case"))


@app.post("/api/upgrade")
async def upgrade(b: dict):
    return run(game.upgrade, await need(b), b.get("item"), b.get("target"))


@app.post("/api/topup")
async def topup(b: dict):
    uid = await need(b)
    amount = b.get("amount")
    if amount not in (50, 100, 250, 500, 1000) or BOT is None:
        raise HTTPException(400, "Неверная сумма")
    link = await BOT.create_invoice_link(
        title=f"Пополнение {amount} ⭐", description="Баланс для открытия кейсов",
        payload=f"top:{uid}", provider_token="", currency="XTR",
        prices=[LabeledPrice(label="Пополнение", amount=amount)])
    return {"link": link}


@app.post("/api/claim")
async def claim(b: dict):
    uid = await need(b)
    if BOT is None:
        raise HTTPException(503, "Бот не запущен")
    try:
        m = await BOT.get_chat_member(CHANNEL, uid)
    except Exception:
        raise HTTPException(503, "Не удалось проверить подписку, попробуй позже")
    if m.status in ("left", "kicked") or (m.status == "restricted" and not m.is_member):
        raise HTTPException(400, "Сначала подпишись на канал")
    return run(game.claim, uid, b.get("task"))


@app.post("/api/sell")
async def sell(b: dict):
    return run(game.sell, await need(b), b.get("item"))


_dep = {}


@app.post("/api/deposit")
async def deposit(b: dict):
    uid = await need(b)
    if _dep.get(uid, 0) > time.time():
        raise HTTPException(400, "Заявка уже отправлена, подожди минуту")
    _dep[uid] = time.time() + 60
    mode = b.get("mode") == "balance"
    for a in game.ADMINS:
        try:
            await BOT.send_message(a, f"Заявка на внесение NFT от {uid} (tg://user?id={uid}).\n"
                                      ("Хочет ПОПОЛНИТЬ БАЛАНС: /cred " if mode else "Хочет получить ПРЕДМЕТ: /give ") + f"{uid} <номер предмета>, список: /tiers")
        except Exception:
            pass
    return {"ok": True}


@app.post("/api/withdraw")
async def withdraw(b: dict):
    uid = await need(b)
    tier = run(game.withdraw, uid, b.get("item"))
    name, icon, val = game.TIERS[tier]
    for a in game.ADMINS:
        try:
            await BOT.send_message(a, f"Заявка на вывод: {icon} {name} ({val} ⭐)\n"
                                      f"Пользователь: {uid} (tg://user?id={uid}), предмет #{b.get('item')}")
        except Exception:
            pass
    return {"ok": True, "tier": tier}


if os.path.isdir(WEBAPP_DIR):
    app.mount("/", StaticFiles(directory=WEBAPP_DIR, html=True), name="web")
