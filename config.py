import os
from dotenv import load_dotenv
load_dotenv()

BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
WEBAPP_URL = os.environ["WEBAPP_URL"]
DB_PATH = os.getenv("DB_PATH", "giftup.db")
PORT = int(os.getenv("PORT", "8000"))

SUPPORT_URL = "https://t.me/barsikhdidh"
NFT_RECEIVER = "@siktils"

CHANNELS = [  # reward — приветственный бонус в монетах
    {"id": "ch1", "chat": os.getenv("CHANNEL1_CHAT", "@sitiksil"), "url": "https://t.me/sitiksil", "title": "Канал 1", "reward": 50},
    {"id": "ch2", "chat": os.getenv("CHANNEL2_CHAT", ""), "url": "https://t.me/kPo4wVFR442MzRi", "title": "Канал 2", "reward": 50},
]

STARS_PACKS = [50, 100, 250, 500, 1000]   # 1 Star = 1 монета
STARS_TO_COINS = 1
SELL_RATIO = 1.0        # доля стоимости при обмене приза на баланс
MIN_WITHDRAW_VALUE = 50 # минимальная стоимость приза для вывода

# type "coins" — зачисляется сразу; "gift" — попадает в инвентарь.
# RTP = sum(weight*value)/sum(weight)/price — считается автоматически и показывается игрокам.
CASES = {
    "starter": {"title": "Starter Box", "emoji": "📦", "price": 25, "items": [
        {"key": "c5",   "name": "5 монет",   "emoji": "🪙", "value": 5,    "weight": 420, "type": "coins"},
        {"key": "c15",  "name": "15 монет",  "emoji": "🪙", "value": 15,   "weight": 290, "type": "coins"},
        {"key": "c25",  "name": "25 монет",  "emoji": "💰", "value": 25,   "weight": 140, "type": "coins"},
        {"key": "g50",  "name": "Мишка",     "emoji": "🧸", "value": 50,   "weight": 100, "type": "gift"},
        {"key": "g100", "name": "Сердце",    "emoji": "💝", "value": 100,  "weight": 40,  "type": "gift"},
        {"key": "g250", "name": "Кубок",     "emoji": "🏆", "value": 250,  "weight": 8,   "type": "gift"},
        {"key": "g1k",  "name": "Бриллиант", "emoji": "💎", "value": 1000, "weight": 2,   "type": "gift"},
    ]},
    "premium": {"title": "Premium Box", "emoji": "🎁", "price": 100, "items": [
        {"key": "p20",   "name": "20 монет",  "emoji": "🪙", "value": 20,   "weight": 430, "type": "coins"},
        {"key": "p50",   "name": "Ракета",    "emoji": "🚀", "value": 50,   "weight": 300, "type": "gift"},
        {"key": "p100",  "name": "Торт",      "emoji": "🎂", "value": 100,  "weight": 140, "type": "gift"},
        {"key": "p200",  "name": "Кольцо",    "emoji": "💍", "value": 200,  "weight": 90,  "type": "gift"},
        {"key": "p500",  "name": "Корона",    "emoji": "👑", "value": 500,  "weight": 32,  "type": "gift"},
        {"key": "p2000", "name": "Джекпот",   "emoji": "💎", "value": 2000, "weight": 8,   "type": "gift"},
    ]},
}

def rtp(case: dict) -> float:
    tw = sum(i["weight"] for i in case["items"])
    return sum(i["weight"] * i["value"] for i in case["items"]) / tw / case["price"]
