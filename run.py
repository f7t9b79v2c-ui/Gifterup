import asyncio, uvicorn
from aiogram.types import MenuButtonWebApp, WebAppInfo
import config, db
from bot import bot, dp
from server import app

async def main():
    await db.init()
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="GiftUp", web_app=WebAppInfo(url=config.WEBAPP_URL)))
    srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=config.PORT))
    await asyncio.gather(srv.serve(), dp.start_polling(bot))

if __name__ == "__main__":
    asyncio.run(main())
