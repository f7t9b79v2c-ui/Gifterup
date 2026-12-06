from config import CHANNELS

async def is_member(bot, chat, uid) -> bool:
    if not chat: return False
    try:
        m = await bot.get_chat_member(chat, uid)
        return m.status in ("member", "administrator", "creator") or (m.status == "restricted" and getattr(m, "is_member", False))
    except Exception:
        return False

async def check_all(bot, uid) -> dict:
    return {ch["id"]: await is_member(bot, ch["chat"], uid) for ch in CHANNELS}
