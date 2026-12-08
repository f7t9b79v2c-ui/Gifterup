import asyncio
import logging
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

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("server")

WEBAPP_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "webapp")
BOT = None


def _polling_done(task: asyncio.Task):
    """Если polling упал, пишем причину в лог (раньше ошибка терялась молча)."""
    if task.cancelled():
        return
    exc = task.exception()
    if exc:
        log.error("Polling бота остановился с ошибкой", exc_info=exc)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global BOT
    task = None
    if bot_module.BOT_TOKEN:
        BOT = bot_module.make_bot()
        await bot_module.setup(BOT)
        log.info("Бот запускается, WEBAPP_URL %s, база: %s, админов: %d",
                 "задан" if bot_module.WEBAPP_URL else "НЕ ЗАДАН", getattr(game, "DB_PATH", os.getenv("DB_PATH", "cases.sqlite3")), len(game.ADMINS))
        # handle_signals=False: сигналы остановки обрабатывает uvicorn, а не aiogram
        task = asyncio.create_task(bot_module.dp.start_polling(BOT, handle_signals=False))
        task.add_done_callback(_polling_done)
    else:
        log.error("BOT_TOKEN не задан: бот не запущен, работает только API")
    yield
    if task:
        task.cancel()
        try:
            await task
        except BaseException:
            pass
    if BOT is not None:
        await BOT.session.close()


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


async def notify_admins(text: str) -> int:
    """Отправляет текст всем админам обычным текстом (без parse_mode,
    чтобы символы вроде < > не ломали отправку). Возвращает число доставленных."""
    sent = 0
    if BOT is None:
        return 0
    for a in game.ADMINS:
        try:
            await BOT.send_message(a, text, parse_mode=None)
            sent += 1
        except Exception:
            log.exception("Не удалось отправить сообщение админу %s", a)
    return sent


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
    if BOT is None:
        raise HTTPException(503, "Бот не запущен")
    if _dep.get(uid, 0) > time.time():
        raise HTTPException(400, "Заявка уже отправлена, подожди минуту")
    _dep[uid] = time.time() + 60
    mode = b.get("mode") == "balance"
    # Раньше здесь не хватало оператора между f-строкой и скобкой:
    # Python пытался «вызвать» строку, и заявка падала с TypeError.
    action = (
        "Хочет ПОПОЛНИТЬ БАЛАНС: /cred "
        if mode
        else "Хочет получить ПРЕДМЕТ: /give "
    )
    text = (
        f"Заявка на внесение NFT от {uid} (tg://user?id={uid}).\n"
        + action
        + f"{uid} номер_предмета, список: /tiers"
    )
    if await notify_admins(text) == 0:
        _dep.pop(uid, None)  # заявка не дошла: даём отправить ещё раз
        raise HTTPException(503, "Не удалось отправить заявку, попробуй позже")
    return {"ok": True}


@app.post("/api/withdraw")
async def withdraw(b: dict):
    uid = await need(b)
    tier = run(game.withdraw, uid, b.get("item"))
    name, icon, val = game.TIERS[tier]
    sent = await notify_admins(
        f"Заявка на вывод: {icon} {name} ({val} ⭐)\n"
        f"Пользователь: {uid} (tg://user?id={uid}), предмет #{b.get('item')}"
    )
    if sent == 0:
        log.error("Заявка на вывод не доставлена админам: user=%s item=%s tier=%s",
                  uid, b.get("item"), tier)
    return {"ok": True, "tier": tier}


if os.path.isdir(WEBAPP_DIR):
    app.mount("/", StaticFiles(directory=WEBAPP_DIR, html=True), name="web")
