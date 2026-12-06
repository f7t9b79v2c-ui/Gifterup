import hashlib, hmac, json, secrets, time
from urllib.parse import parse_qsl
from fastapi import FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from aiogram.types import LabeledPrice
from pydantic import BaseModel
import config, db, subs
from bot import bot, notify_withdraw, notify_nft

app = FastAPI()
_rng = secrets.SystemRandom()
_sub_cache: dict[int, tuple[float, dict]] = {}

def validate_init_data(init_data: str) -> dict:
    try:
        data = dict(parse_qsl(init_data, strict_parsing=True))
        got = data.pop("hash")
        check = "\n".join(f"{k}={v}" for k, v in sorted(data.items()))
        secret = hmac.new(b"WebAppData", config.BOT_TOKEN.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(hmac.new(secret, check.encode(), hashlib.sha256).hexdigest(), got):
            raise ValueError
        if time.time() - int(data["auth_date"]) > 86400: raise ValueError
        return json.loads(data["user"])
    except Exception:
        raise HTTPException(401, "bad_init_data")

async def auth(init_data: str, need_sub=True) -> dict:
    u = validate_init_data(init_data)
    await db.upsert_user(u["id"], u.get("username"), u.get("first_name"))
    if need_sub:
        ts, st = _sub_cache.get(u["id"], (0, {}))
        if time.time() - ts > 20:
            st = await subs.check_all(bot, u["id"]); _sub_cache[u["id"]] = (time.time(), st)
        if not all(st.values()): raise HTTPException(403, "not_subscribed")
    return await db.get_user(u["id"])

def public_cases():
    return [{"id": k, "title": c["title"], "emoji": c["emoji"], "price": c["price"], "rtp": round(config.rtp(c) * 100, 1),
             "items": [{k2: i[k2] for k2 in ("key", "name", "emoji", "value", "weight", "type")} for i in c["items"]]}
            for k, c in config.CASES.items()]

@app.get("/api/state")
async def state(x_init_data: str = Header("")):
    user = await auth(x_init_data)
    done = await db.claimed_tasks(user["id"])
    return {"user": {"id": user["id"], "balance": user["balance"]},
            "tasks": [{"id": c["id"], "title": c["title"], "url": c["url"], "reward": c["reward"], "done": c["id"] in done} for c in config.CHANNELS],
            "cases": public_cases(), "inventory": await db.inventory(user["id"]),
            "packs": config.STARS_PACKS, "support": config.SUPPORT_URL, "nft_receiver": config.NFT_RECEIVER,
            "min_withdraw": config.MIN_WITHDRAW_VALUE}

@app.get("/api/channels")
async def channels(x_init_data: str = Header("")):
    await auth(x_init_data, need_sub=False)
    return [{"title": c["title"], "url": c["url"]} for c in config.CHANNELS]

class TaskReq(BaseModel): task_id: str
@app.post("/api/tasks/claim")
async def claim(r: TaskReq, x_init_data: str = Header("")):
    user = await auth(x_init_data, need_sub=False)
    ch = next((c for c in config.CHANNELS if c["id"] == r.task_id), None)
    if not ch: raise HTTPException(404, "no_task")
    if not await subs.is_member(bot, ch["chat"], user["id"]): raise HTTPException(400, "not_subscribed")
    if not await db.claim_task(user["id"], ch["id"], ch["reward"]): raise HTTPException(400, "already_claimed")
    return {"reward": ch["reward"]}

class CaseReq(BaseModel): case: str
@app.post("/api/open")
async def open_case(r: CaseReq, x_init_data: str = Header("")):
    user = await auth(x_init_data)
    case = config.CASES.get(r.case)
    if not case: raise HTTPException(404, "no_case")
    items = case["items"]
    prize = _rng.choices(items, weights=[i["weight"] for i in items])[0]  # выбор только на сервере
    res = await db.open_case(user["id"], r.case, case["price"], prize)
    if res is None: raise HTTPException(400, "no_funds")
    reel = [_rng.choice(items) for _ in range(50)]; reel[40] = prize
    u = await db.get_user(user["id"])
    return {"prize": prize, "reel": [{"emoji": i["emoji"], "name": i["name"]} for i in reel], "win_index": 40, "balance": u["balance"]}

class InvReq(BaseModel): id: int
@app.post("/api/inventory/sell")
async def sell(r: InvReq, x_init_data: str = Header("")):
    user = await auth(x_init_data)
    coins = await db.sell_item(user["id"], r.id, config.SELL_RATIO)
    if coins is None: raise HTTPException(400, "not_available")
    return {"coins": coins}

@app.post("/api/inventory/withdraw")
async def withdraw(r: InvReq, x_init_data: str = Header("")):
    user = await auth(x_init_data)
    inv = next((i for i in await db.inventory(user["id"]) if i["id"] == r.id), None)
    if not inv or inv["value"] < config.MIN_WITHDRAW_VALUE: raise HTTPException(400, "not_available")
    item = await db.request_withdraw(user["id"], r.id)
    if not item: raise HTTPException(400, "not_available")
    await notify_withdraw(user, item)
    return {"ok": True}

class StarsReq(BaseModel): amount: int
@app.post("/api/stars/invoice")
async def invoice(r: StarsReq, x_init_data: str = Header("")):
    user = await auth(x_init_data)
    if r.amount not in config.STARS_PACKS: raise HTTPException(400, "bad_amount")
    link = await bot.create_invoice_link(
        title=f"{r.amount * config.STARS_TO_COINS} монет GiftUp", description="Пополнение игрового баланса",
        payload=f"topup:{user['id']}:{r.amount}", currency="XTR", provider_token="",
        prices=[LabeledPrice(label="Монеты", amount=r.amount)])
    return {"link": link}

class NftReq(BaseModel): comment: str = ""
@app.post("/api/nft/request")
async def nft(r: NftReq, x_init_data: str = Header("")):
    user = await auth(x_init_data)
    pid = await db.create_nft_request(user["id"], r.comment or "-")
    await notify_nft(user, pid, r.comment or "-")
    return {"id": pid}

app.mount("/", StaticFiles(directory="webapp", html=True), name="web")
