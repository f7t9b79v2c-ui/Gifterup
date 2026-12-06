import asyncio
import hashlib
import hmac
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from urllib.parse import parse_qsl

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    LabeledPrice,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("gifterup")

# ───────────────────────── настройки ─────────────────────────
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_IDS = {int(x) for x in re.findall(r"\d+", os.getenv("ADMIN_IDS", ""))}
DB_PATH = os.getenv("DB_PATH", "bot.db")
WEBAPP_URL = os.getenv("WEBAPP_URL") or (
    "https://" + os.environ["RAILWAY_PUBLIC_DOMAIN"]
    if os.getenv("RAILWAY_PUBLIC_DOMAIN")
    else ""
)

MIN_DEPOSIT, MAX_DEPOSIT = 10, 10000
MIN_WITHDRAW = 100
UPGRADE_EDGE = 0.90  # шанс апгрейда = 0.9 * цена_исходного / цена_цели
TASK_REWARD = int(os.getenv("TASK_REWARD", "5"))  # награда за подписку на канал, ★
REF_NEED = 5  # друзей с Telegram Premium для вывода NFT
BOT_USERNAME = ""


def _load_channels():
    out = []
    for i in range(1, 11):
        chat = os.getenv(f"CHANNEL{i}_CHAT", "").strip()
        if not chat:
            continue
        url = os.getenv(f"CHANNEL{i}_URL", "").strip()
        if not url and chat.startswith("@"):
            url = "https://t.me/" + chat[1:]
        out.append({"id": f"c{i}", "chat": chat, "url": url,
                    "title": os.getenv(f"CHANNEL{i}_TITLE", "").strip() or chat})
    return out


CHANNELS = _load_channels()

# ───────────────────────── каталог ─────────────────────────
ITEMS = {
    "bear": {"name": "Мишка", "emoji": "🧸", "value": 15},
    "heart": {"name": "Сердце", "emoji": "❤️", "value": 25},
    "rose": {"name": "Роза", "emoji": "🌹", "value": 50},
    "cake": {"name": "Торт", "emoji": "🎂", "value": 75},
    "gift": {"name": "Подарок", "emoji": "🎁", "value": 100},
    "cup": {"name": "Кубок", "emoji": "🏆", "value": 250},
    "ring": {"name": "Кольцо", "emoji": "💍", "value": 500},
    "rocket": {"name": "Ракета", "emoji": "🚀", "value": 1000},
    "diamond": {"name": "Алмаз", "emoji": "💎", "value": 2500},
    # NFT: нельзя продать и улучшить, вывод только за приглашённых друзей с Premium
    "nft_crystal": {"name": "NFT Кристалл", "emoji": "🔷", "value": 800, "nft": True},
    "nft_star": {"name": "NFT Звезда", "emoji": "🌟", "value": 1500, "nft": True},
    "nft_unicorn": {"name": "NFT Единорог", "emoji": "🦄", "value": 3000, "nft": True},
}

# drops: предмет -> вес (сумма весов = 100, это и есть шанс в %)
CASES = [
    {
        "id": "start", "name": "Стартовый", "emoji": "📦", "price": 50,
        "drops": {"bear": 30, "heart": 30, "rose": 22, "cake": 11, "gift": 5, "cup": 2},
    },
    {
        "id": "gold", "name": "Золотой", "emoji": "🪙", "price": 200,
        "drops": {"heart": 8, "rose": 20, "cake": 20, "gift": 22, "cup": 18, "ring": 10, "rocket": 2},
    },
    {
        "id": "premium", "name": "Премиум", "emoji": "👑", "price": 1000,
        "drops": {"gift": 6, "cup": 22, "ring": 30, "rocket": 30, "diamond": 12},
    },
]
CASE_BY_ID = {c["id"]: c for c in CASES}

FREE_CASES = [
    {"id": "free_sub", "name": "Бесплатный", "emoji": "🎈", "cooldown": 86400,
     "hint": "раз в 24 часа", "drops": {"bear": 60, "heart": 30, "rose": 9, "cake": 1}},
    {"id": "free_nft", "name": "NFT-кейс", "emoji": "💠", "cooldown": None,
     "hint": "один раз", "drops": {"nft_crystal": 70, "nft_star": 25, "nft_unicorn": 5}},
]
FREE_BY_ID = {c["id"]: c for c in FREE_CASES}
RNG = secrets.SystemRandom()


def case_rtp(case) -> float:
    total = sum(case["drops"].values())
    ev = sum(ITEMS[k]["value"] * w for k, w in case["drops"].items()) / total
    return round(ev / case["price"] * 100, 1)


# ───────────────────────── база данных ─────────────────────────
class Fail(Exception):
    """Понятная пользователю ошибка."""


_dir = os.path.dirname(DB_PATH)
if _dir:
    os.makedirs(_dir, exist_ok=True)
_lock = threading.Lock()
_db = sqlite3.connect(DB_PATH, check_same_thread=False, isolation_level=None)
_db.row_factory = sqlite3.Row
_db.executescript(
    """
    CREATE TABLE IF NOT EXISTS g_users(
        id INTEGER PRIMARY KEY, name TEXT, balance INTEGER NOT NULL DEFAULT 0, created INTEGER);
    CREATE TABLE IF NOT EXISTS g_items(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, key TEXT,
        status TEXT, created INTEGER);
    CREATE TABLE IF NOT EXISTS g_payments(
        charge_id TEXT PRIMARY KEY, user_id INTEGER, amount INTEGER, created INTEGER);
    CREATE TABLE IF NOT EXISTS g_withdrawals(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, amount INTEGER,
        item_id INTEGER, item_key TEXT, status TEXT, created INTEGER);
    CREATE TABLE IF NOT EXISTS g_referrals(
        invitee INTEGER PRIMARY KEY, inviter INTEGER, premium INTEGER NOT NULL DEFAULT 0, created INTEGER);
    CREATE TABLE IF NOT EXISTS g_tasks_done(
        user_id INTEGER, task_id TEXT, created INTEGER, PRIMARY KEY(user_id, task_id));
    CREATE TABLE IF NOT EXISTS g_free_opens(
        user_id INTEGER, case_id TEXT, last INTEGER, PRIMARY KEY(user_id, case_id));
    """
)


@contextmanager
def tx():
    with _lock:
        _db.execute("BEGIN IMMEDIATE")
        try:
            yield _db
            _db.execute("COMMIT")
        except BaseException:
            _db.execute("ROLLBACK")
            raise


def _touch(db, uid, name):
    db.execute(
        "INSERT INTO g_users(id,name,balance,created) VALUES(?,?,0,?) "
        "ON CONFLICT(id) DO UPDATE SET name=excluded.name",
        (uid, name, int(time.time())),
    )


def _balance(db, uid) -> int:
    return db.execute("SELECT balance FROM g_users WHERE id=?", (uid,)).fetchone()[0]


def _ref_count(db, uid) -> int:
    return db.execute(
        "SELECT COUNT(*) FROM g_referrals WHERE inviter=? AND premium=1", (uid,)
    ).fetchone()[0]


def _fmt_wait(sec: int) -> str:
    h, m = sec // 3600, (sec % 3600) // 60
    return f"{h} ч {m} мин" if h else f"{max(m, 1)} мин"


def get_state(uid, name, premium=False):
    now = int(time.time())
    with tx() as db:
        _touch(db, uid, name)
        if premium:
            db.execute("UPDATE g_referrals SET premium=1 WHERE invitee=?", (uid,))
        bal = _balance(db, uid)
        done = {r[0] for r in db.execute("SELECT task_id FROM g_tasks_done WHERE user_id=?", (uid,))}
        opens = {r["case_id"]: r["last"] for r in db.execute(
            "SELECT case_id,last FROM g_free_opens WHERE user_id=?", (uid,))}
        refs = _ref_count(db, uid)
        items = [
            dict(r)
            for r in db.execute(
                "SELECT id,key,status FROM g_items WHERE user_id=? "
                "AND status IN ('owned','pending') ORDER BY id DESC",
                (uid,),
            )
        ]
        wds = [
            dict(r)
            for r in db.execute(
                "SELECT id,kind,amount,item_key,status,created FROM g_withdrawals "
                "WHERE user_id=? ORDER BY id DESC LIMIT 10",
                (uid,),
            )
        ]
    return {
        "user": {"id": uid, "name": name, "balance": bal},
        "items": items,
        "withdrawals": wds,
        "catalog": ITEMS,
        "min_withdraw": MIN_WITHDRAW,
        "min_deposit": MIN_DEPOSIT,
        "task_reward": TASK_REWARD,
        "tasks": [
            {"id": c["id"], "title": c["title"], "url": c["url"], "done": c["id"] in done}
            for c in CHANNELS
        ],
        "referrals": {"count": refs, "need": REF_NEED,
                      "link": f"https://t.me/{BOT_USERNAME}?start=ref_{uid}" if BOT_USERNAME else ""},
        "free": [_free_view(c, opens.get(c["id"]), now) for c in FREE_CASES],
        "cases": [
            {
                "id": c["id"], "name": c["name"], "emoji": c["emoji"], "price": c["price"],
                "rtp": case_rtp(c),
                "drops": [{"key": k, "chance": w} for k, w in c["drops"].items()],
            }
            for c in CASES
        ],
    }


def _free_view(c, last, now):
    if last is None:
        state, left = "ready", 0
    elif c["cooldown"] is None:
        state, left = "used", 0
    else:
        left = max(0, last + c["cooldown"] - now)
        state = "wait" if left else "ready"
    return {"id": c["id"], "name": c["name"], "emoji": c["emoji"], "hint": c["hint"],
            "state": state, "left": left, "free": True,
            "drops": [{"key": k, "chance": w} for k, w in c["drops"].items()]}


def open_free(uid, name, case_id):
    case = FREE_BY_ID.get(case_id)
    if not case:
        raise Fail("Кейс не найден")
    now = int(time.time())
    with tx() as db:
        _touch(db, uid, name)
        row = db.execute(
            "SELECT last FROM g_free_opens WHERE user_id=? AND case_id=?", (uid, case_id)
        ).fetchone()
        if row:
            if case["cooldown"] is None:
                raise Fail("Этот кейс можно открыть только один раз")
            left = row["last"] + case["cooldown"] - now
            if left > 0:
                raise Fail(f"Следующее открытие через {_fmt_wait(left)}")
        key = RNG.choices(list(case["drops"]), weights=list(case["drops"].values()))[0]
        iid = db.execute(
            "INSERT INTO g_items(user_id,key,status,created) VALUES(?,?,'owned',?)",
            (uid, key, now),
        ).lastrowid
        db.execute(
            "INSERT INTO g_free_opens(user_id,case_id,last) VALUES(?,?,?) "
            "ON CONFLICT(user_id,case_id) DO UPDATE SET last=excluded.last",
            (uid, case_id, now),
        )
    return {"item": {"id": iid, "key": key}}


def claim_task(uid, name, task_id):
    with tx() as db:
        _touch(db, uid, name)
        cur = db.execute(
            "INSERT OR IGNORE INTO g_tasks_done(user_id,task_id,created) VALUES(?,?,?)",
            (uid, task_id, int(time.time())),
        )
        if cur.rowcount == 0:
            raise Fail("Награда за это задание уже получена")
        db.execute("UPDATE g_users SET balance=balance+? WHERE id=?", (TASK_REWARD, uid))
        bal = _balance(db, uid)
    return {"balance": bal, "got": TASK_REWARD}


def register_referral(invitee, inviter, premium, name):
    """Возвращает (inviter, число друзей с Premium) если реферал засчитан, иначе None."""
    with tx() as db:
        known = db.execute("SELECT 1 FROM g_users WHERE id=?", (invitee,)).fetchone()
        _touch(db, invitee, name)
        if known or inviter == invitee:
            return None
        if not db.execute("SELECT 1 FROM g_users WHERE id=?", (inviter,)).fetchone():
            return None
        db.execute(
            "INSERT OR IGNORE INTO g_referrals(invitee,inviter,premium,created) VALUES(?,?,?,?)",
            (invitee, inviter, 1 if premium else 0, int(time.time())),
        )
        return (inviter, _ref_count(db, inviter)) if premium else None


def touch_user(uid, name):
    with tx() as db:
        _touch(db, uid, name)


def open_case(uid, name, case_id):
    case = CASE_BY_ID.get(case_id)
    if not case:
        raise Fail("Кейс не найден")
    with tx() as db:
        _touch(db, uid, name)
        cur = db.execute(
            "UPDATE g_users SET balance=balance-? WHERE id=? AND balance>=?",
            (case["price"], uid, case["price"]),
        )
        if cur.rowcount == 0:
            raise Fail("Не хватает Stars. Пополни баланс в кошельке.")
        key = RNG.choices(list(case["drops"]), weights=list(case["drops"].values()))[0]
        iid = db.execute(
            "INSERT INTO g_items(user_id,key,status,created) VALUES(?,?,'owned',?)",
            (uid, key, int(time.time())),
        ).lastrowid
        bal = _balance(db, uid)
    return {"item": {"id": iid, "key": key}, "balance": bal}


def _owned(db, uid, item_id):
    row = db.execute(
        "SELECT key FROM g_items WHERE id=? AND user_id=? AND status='owned'", (item_id, uid)
    ).fetchone()
    if not row:
        raise Fail("Предмет не найден или уже недоступен")
    return row["key"]


def sell_item(uid, name, item_id):
    with tx() as db:
        _touch(db, uid, name)
        key = _owned(db, uid, item_id)
        if ITEMS[key].get("nft"):
            raise Fail("NFT нельзя продать, его можно только вывести")
        value = ITEMS[key]["value"]
        db.execute("UPDATE g_items SET status='sold' WHERE id=?", (item_id,))
        db.execute("UPDATE g_users SET balance=balance+? WHERE id=?", (value, uid))
        bal = _balance(db, uid)
    return {"balance": bal, "got": value}


def upgrade(uid, name, item_id, target):
    if target not in ITEMS:
        raise Fail("Цель не найдена")
    with tx() as db:
        _touch(db, uid, name)
        src = _owned(db, uid, item_id)
        if ITEMS[src].get("nft") or ITEMS[target].get("nft"):
            raise Fail("NFT нельзя улучшать")
        sv, tv = ITEMS[src]["value"], ITEMS[target]["value"]
        if tv <= sv:
            raise Fail("Цель должна быть дороже исходного предмета")
        chance = UPGRADE_EDGE * sv / tv
        if chance < 0.01:
            raise Fail("Слишком маленький шанс. Выбери цель поближе.")
        db.execute("UPDATE g_items SET status='used' WHERE id=?", (item_id,))
        win = RNG.random() < chance
        new_item = None
        if win:
            iid = db.execute(
                "INSERT INTO g_items(user_id,key,status,created) VALUES(?,?,'owned',?)",
                (uid, target, int(time.time())),
            ).lastrowid
            new_item = {"id": iid, "key": target}
    return {"success": win, "chance": round(chance * 100, 1), "item": new_item, "lost": src}


def credit_payment(uid, charge_id, amount) -> bool:
    with tx() as db:
        _touch(db, uid, str(uid))
        cur = db.execute(
            "INSERT OR IGNORE INTO g_payments(charge_id,user_id,amount,created) VALUES(?,?,?,?)",
            (charge_id, uid, amount, int(time.time())),
        )
        if cur.rowcount == 0:
            return False
        db.execute("UPDATE g_users SET balance=balance+? WHERE id=?", (amount, uid))
    return True


def request_withdraw(uid, name, kind, amount, item_id):
    with tx() as db:
        _touch(db, uid, name)
        if kind == "stars":
            if amount < MIN_WITHDRAW:
                raise Fail(f"Минимальный вывод: {MIN_WITHDRAW}★")
            cur = db.execute(
                "UPDATE g_users SET balance=balance-? WHERE id=? AND balance>=?",
                (amount, uid, amount),
            )
            if cur.rowcount == 0:
                raise Fail("Не хватает Stars на балансе")
            wid = db.execute(
                "INSERT INTO g_withdrawals(user_id,kind,amount,status,created) "
                "VALUES(?,?,?,'pending',?)",
                (uid, "stars", amount, int(time.time())),
            ).lastrowid
            key = None
        elif kind == "item":
            key = _owned(db, uid, item_id)
            if ITEMS[key].get("nft"):
                have = _ref_count(db, uid)
                if have < REF_NEED:
                    raise Fail(
                        f"Для вывода NFT нужно пригласить {REF_NEED} друзей с Telegram Premium. "
                        f"Сейчас: {have}"
                    )
            amount = ITEMS[key]["value"]
            db.execute("UPDATE g_items SET status='pending' WHERE id=?", (item_id,))
            wid = db.execute(
                "INSERT INTO g_withdrawals(user_id,kind,amount,item_id,item_key,status,created) "
                "VALUES(?,?,?,?,?,'pending',?)",
                (uid, "item", amount, item_id, key, int(time.time())),
            ).lastrowid
        else:
            raise Fail("Неизвестный тип вывода")
        bal = _balance(db, uid)
    return {"id": wid, "kind": kind, "amount": amount, "item_key": key, "balance": bal}


def resolve_withdrawal(wid, ok):
    with tx() as db:
        row = db.execute(
            "SELECT * FROM g_withdrawals WHERE id=? AND status='pending'", (wid,)
        ).fetchone()
        if not row:
            raise Fail("Заявка уже обработана")
        if ok:
            db.execute("UPDATE g_withdrawals SET status='done' WHERE id=?", (wid,))
            if row["kind"] == "item":
                db.execute("UPDATE g_items SET status='withdrawn' WHERE id=?", (row["item_id"],))
        else:
            db.execute("UPDATE g_withdrawals SET status='rejected' WHERE id=?", (wid,))
            if row["kind"] == "stars":
                db.execute(
                    "UPDATE g_users SET balance=balance+? WHERE id=?", (row["amount"], row["user_id"])
                )
            else:
                db.execute("UPDATE g_items SET status='owned' WHERE id=?", (row["item_id"],))
    return dict(row)


def get_stats():
    with tx() as db:
        users = db.execute("SELECT COUNT(*) FROM g_users").fetchone()[0]
        held = db.execute("SELECT COALESCE(SUM(balance),0) FROM g_users").fetchone()[0]
        dep = db.execute("SELECT COALESCE(SUM(amount),0) FROM g_payments").fetchone()[0]
        pend = db.execute("SELECT COUNT(*) FROM g_withdrawals WHERE status='pending'").fetchone()[0]
    return users, held, dep, pend


# ───────────────────────── Telegram-бот ─────────────────────────
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


def item_label(key):
    it = ITEMS.get(key)
    return f"{it['emoji']} {it['name']} ({it['value']}★)" if it else "предмет"


@dp.message(CommandStart())
async def on_start(m: Message, command: CommandObject):
    uname = m.from_user.username or m.from_user.first_name or str(m.from_user.id)
    arg = command.args or ""
    if arg.startswith("ref_") and arg[4:].isdigit():
        res = await asyncio.to_thread(
            register_referral, m.from_user.id, int(arg[4:]), bool(m.from_user.is_premium), uname
        )
        if res:
            try:
                await bot.send_message(res[0], f"👥 Новый друг с Premium. Всего: {res[1]}/{REF_NEED}")
            except Exception:
                pass
    else:
        await asyncio.to_thread(touch_user, m.from_user.id, uname)
    kb = None
    if WEBAPP_URL:
        kb = InlineKeyboardMarkup(
            inline_keyboard=[[InlineKeyboardButton(text="🎁 Открыть Gifterup", web_app=WebAppInfo(url=WEBAPP_URL))]]
        )
    await m.answer(
        "Привет! Здесь можно открывать кейсы, улучшать предметы, "
        "пополнять баланс звёздами и выводить выигрыш.",
        reply_markup=kb,
    )


@dp.pre_checkout_query()
async def on_pre_checkout(q: PreCheckoutQuery):
    await q.answer(ok=True)


@dp.message(F.successful_payment)
async def on_paid(m: Message):
    sp = m.successful_payment
    if sp.currency != "XTR" or not sp.invoice_payload.startswith("dep:"):
        return
    fresh = await asyncio.to_thread(credit_payment, m.from_user.id, sp.telegram_payment_charge_id, sp.total_amount)
    if fresh:
        await m.answer(f"✅ Баланс пополнен на {sp.total_amount}★")


@dp.message(Command("stats"))
async def on_stats(m: Message):
    if m.from_user.id not in ADMIN_IDS:
        return
    users, held, dep, pend = await asyncio.to_thread(get_stats)
    await m.answer(
        f"Пользователей: {users}\nПополнено всего: {dep}★\n"
        f"На балансах: {held}★\nЗаявок на вывод: {pend}"
    )


@dp.callback_query(F.data.startswith("wd:"))
async def on_withdraw_decision(cb: CallbackQuery):
    if cb.from_user.id not in ADMIN_IDS:
        return await cb.answer("Нет доступа", show_alert=True)
    _, act, wid = cb.data.split(":")
    ok = act == "ok"
    try:
        row = await asyncio.to_thread(resolve_withdrawal, int(wid), ok)
    except Fail as e:
        return await cb.answer(str(e), show_alert=True)
    mark = "\n\n✅ Выполнено" if ok else "\n\n❌ Отклонено, возврат сделан"
    await cb.message.edit_text((cb.message.text or "") + mark, reply_markup=None)
    what = f"{row['amount']}★" if row["kind"] == "stars" else item_label(row["item_key"])
    try:
        await bot.send_message(
            row["user_id"],
            f"✅ Вывод #{row['id']} выполнен: {what}" if ok
            else f"❌ Вывод #{row['id']} отклонён, {what} возвращён на твой аккаунт",
        )
    except Exception:
        log.exception("notify user failed")
    await cb.answer()


async def notify_admins(text, markup=None):
    for admin in ADMIN_IDS:
        try:
            await bot.send_message(admin, text, reply_markup=markup)
        except Exception:
            log.exception("notify admin %s failed", admin)


# ───────────────────────── веб-API ─────────────────────────
@asynccontextmanager
async def lifespan(app: FastAPI):
    global BOT_USERNAME
    BOT_USERNAME = (await bot.get_me()).username
    await bot.delete_webhook()
    task = asyncio.create_task(
        dp.start_polling(
            bot, allowed_updates=dp.resolve_used_update_types(), handle_signals=False
        )
    )
    yield
    task.cancel()
    try:
        await bot.session.close()
    except Exception:
        pass


app = FastAPI(lifespan=lifespan)


def verify_init_data(raw: str):
    try:
        if not raw:
            raise ValueError
        data = dict(parse_qsl(raw, keep_blank_values=True))
        got = data.pop("hash", "")
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
        calc = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(calc, got):
            raise ValueError
        if time.time() - int(data["auth_date"]) > 86400:
            raise ValueError
        user = json.loads(data["user"])
        return (int(user["id"]), user.get("username") or user.get("first_name") or str(user["id"]),
                bool(user.get("is_premium")))
    except Exception:
        raise HTTPException(401, "Открой приложение через бота в Telegram")


async def run(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except Fail as e:
        raise HTTPException(400, str(e))


class OpenReq(BaseModel):
    case_id: str


class ItemReq(BaseModel):
    item_id: int


class UpReq(BaseModel):
    item_id: int
    target: str


class DepReq(BaseModel):
    amount: int


class WdReq(BaseModel):
    kind: str
    amount: int = 0
    item_id: int = 0


@app.get("/")
async def index():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "index.html")
    return FileResponse(path, headers={"Cache-Control": "no-cache"})


@app.get("/health")
async def health():
    return {"ok": True}


@app.get("/api/state")
async def api_state(x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    return await run(get_state, uid, name, prem)


@app.post("/api/open")
async def api_open(req: OpenReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    return await run(open_case, uid, name, req.case_id)


def _chat_id(chat: str):
    return int(chat) if chat.lstrip("-").isdigit() else chat


async def is_member(uid: int, chat: str):
    try:
        cm = await bot.get_chat_member(chat_id=_chat_id(chat), user_id=uid)
        return cm.status in ("member", "administrator", "creator") or (
            cm.status == "restricted" and getattr(cm, "is_member", False)
        )
    except Exception:
        log.exception("get_chat_member failed for %s", chat)
        return None


async def require_subscriptions(uid: int):
    missing = []
    for ch in CHANNELS:
        r = await is_member(uid, ch["chat"])
        if r is None:
            raise HTTPException(400, f"Бот не может проверить подписку на «{ch['title']}». Сообщи администратору.")
        if not r:
            missing.append(ch["title"])
    if missing:
        raise HTTPException(400, "Сначала подпишись: " + ", ".join(missing))


class TaskReq(BaseModel):
    task_id: str


@app.post("/api/task/claim")
async def api_task_claim(req: TaskReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    ch = next((c for c in CHANNELS if c["id"] == req.task_id), None)
    if not ch:
        raise HTTPException(400, "Задание не найдено")
    r = await is_member(uid, ch["chat"])
    if r is None:
        raise HTTPException(400, "Бот не может проверить эту подписку. Сообщи администратору.")
    if not r:
        raise HTTPException(400, "Подписка не найдена. Подпишись на канал и нажми «Проверить»")
    return await run(claim_task, uid, name, req.task_id)


@app.post("/api/free/open")
async def api_free_open(req: OpenReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    await require_subscriptions(uid)
    return await run(open_free, uid, name, req.case_id)


@app.post("/api/sell")
async def api_sell(req: ItemReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    return await run(sell_item, uid, name, req.item_id)


@app.post("/api/upgrade")
async def api_upgrade(req: UpReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    return await run(upgrade, uid, name, req.item_id, req.target)


@app.post("/api/deposit")
async def api_deposit(req: DepReq, x_init_data: str = Header(default="")):
    uid, _, _ = verify_init_data(x_init_data)
    if not MIN_DEPOSIT <= req.amount <= MAX_DEPOSIT:
        raise HTTPException(400, f"Сумма от {MIN_DEPOSIT} до {MAX_DEPOSIT}★")
    link = await bot.create_invoice_link(
        title="Пополнение баланса",
        description=f"Пополнение баланса на {req.amount}★",
        payload=f"dep:{uid}:{req.amount}",
        currency="XTR",
        prices=[LabeledPrice(label="Пополнение", amount=req.amount)],
    )
    return {"link": link}


@app.post("/api/withdraw")
async def api_withdraw(req: WdReq, x_init_data: str = Header(default="")):
    uid, name, prem = verify_init_data(x_init_data)
    res = await run(request_withdraw, uid, name, req.kind, req.amount, req.item_id)
    what = f"{res['amount']}★" if res["kind"] == "stars" else item_label(res["item_key"])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[
            InlineKeyboardButton(text="✅ Выполнено", callback_data=f"wd:ok:{res['id']}"),
            InlineKeyboardButton(text="❌ Отклонить", callback_data=f"wd:no:{res['id']}"),
        ]]
    )
    await notify_admins(f"💸 Заявка на вывод #{res['id']}\nОт: {name} (id {uid})\nЧто: {what}", kb)
    return {"id": res["id"], "balance": res["balance"]}
