import asyncio
import os
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

load_dotenv()

import bot as bot_module  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
WEBAPP_DIR = os.path.join(BASE_DIR, "webapp")


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    if bot_module.BOT_TOKEN:
        bot = bot_module.make_bot()
        task = asyncio.create_task(bot_module.dp.start_polling(bot))
    else:
        print("BOT_TOKEN не задан: бот не запущен, работает только веб-часть")
    yield
    if task:
        task.cancel()


app = FastAPI(lifespan=lifespan)


@app.get("/health")
async def health():
    return {"ok": True}


# Платёжный вебхук (заготовка): сюда подключается Platega
@app.post("/webhook/platega")
async def platega_webhook(payload: dict):
    print("platega webhook:", payload)
    return {"ok": True}


# Раздаём веб-часть, только если папка существует (иначе сервер не упадёт)
if os.path.isdir(WEBAPP_DIR):
    app.mount("/", StaticFiles(directory=WEBAPP_DIR, html=True), name="web")
