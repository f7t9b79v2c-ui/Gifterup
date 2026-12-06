import asyncio, time, aiosqlite
from contextlib import asynccontextmanager
from config import DB_PATH

_db: aiosqlite.Connection | None = None
_lock = asyncio.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT, first_name TEXT, balance INTEGER NOT NULL DEFAULT 0, created INTEGER);
CREATE TABLE IF NOT EXISTS tasks_done(user_id INTEGER, task_id TEXT, created INTEGER, PRIMARY KEY(user_id, task_id));
CREATE TABLE IF NOT EXISTS payments(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, amount INTEGER DEFAULT 0, status TEXT, charge_id TEXT UNIQUE, comment TEXT, created INTEGER);
CREATE TABLE IF NOT EXISTS inventory(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, key TEXT, name TEXT, emoji TEXT, value INTEGER, status TEXT DEFAULT 'owned', created INTEGER);
CREATE TABLE IF NOT EXISTS spins(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, case_key TEXT, price INTEGER, item_key TEXT, value INTEGER, created INTEGER);
"""

async def init():
    global _db
    _db = await aiosqlite.connect(DB_PATH)
    _db.row_factory = aiosqlite.Row
    await _db.executescript(SCHEMA)
    await _db.commit()

@asynccontextmanager
async def tx():
    async with _lock:
        try:
            yield _db
            await _db.commit()
        except Exception:
            await _db.rollback()
            raise

async def _one(q, a=()):
    async with _lock:
        cur = await _db.execute(q, a); r = await cur.fetchone()
        return dict(r) if r else None

async def _all(q, a=()):
    async with _lock:
        cur = await _db.execute(q, a); return [dict(r) for r in await cur.fetchall()]

async def change_balance(c, uid, delta) -> bool:
    cur = await c.execute("UPDATE users SET balance=balance+? WHERE id=? AND balance+?>=0", (delta, uid, delta))
    return cur.rowcount == 1

async def upsert_user(uid, username, first_name):
    async with tx() as c:
        await c.execute("INSERT INTO users(id,username,first_name,created) VALUES(?,?,?,?) "
                        "ON CONFLICT(id) DO UPDATE SET username=excluded.username, first_name=excluded.first_name",
                        (uid, username, first_name, int(time.time())))

async def get_user(uid): return await _one("SELECT * FROM users WHERE id=?", (uid,))

async def claimed_tasks(uid):
    return {r["task_id"] for r in await _all("SELECT task_id FROM tasks_done WHERE user_id=?", (uid,))}

async def claim_task(uid, task_id, reward) -> bool:
    """Защита от повторного получения: PRIMARY KEY (user_id, task_id)."""
    async with tx() as c:
        cur = await c.execute("INSERT OR IGNORE INTO tasks_done(user_id,task_id,created) VALUES(?,?,?)", (uid, task_id, int(time.time())))
        if cur.rowcount != 1: return False
        await change_balance(c, uid, reward)
        return True

async def credit_stars(uid, stars, charge_id, coins) -> bool:
    async with tx() as c:
        cur = await c.execute("INSERT OR IGNORE INTO payments(user_id,kind,amount,status,charge_id,created) VALUES(?,?,?,?,?,?)",
                              (uid, "stars", stars, "paid", charge_id, int(time.time())))
        if cur.rowcount != 1: return False
        await change_balance(c, uid, coins)
        return True

async def open_case(uid, case_key, price, prize):
    async with tx() as c:
        if not await change_balance(c, uid, -price): return None
        inv = None
        if prize["type"] == "coins":
            await change_balance(c, uid, prize["value"])
        else:
            cur = await c.execute("INSERT INTO inventory(user_id,key,name,emoji,value,created) VALUES(?,?,?,?,?,?)",
                                  (uid, prize["key"], prize["name"], prize["emoji"], prize["value"], int(time.time())))
            inv = cur.lastrowid
        await c.execute("INSERT INTO spins(user_id,case_key,price,item_key,value,created) VALUES(?,?,?,?,?,?)",
                        (uid, case_key, price, prize["key"], prize["value"], int(time.time())))
        return {"inv": inv}

async def inventory(uid):
    return await _all("SELECT id,name,emoji,value,status FROM inventory WHERE user_id=? AND status IN('owned','withdraw_pending') ORDER BY id DESC", (uid,))

async def sell_item(uid, inv_id, ratio) -> int | None:
    async with tx() as c:
        cur = await c.execute("SELECT value FROM inventory WHERE id=? AND user_id=? AND status='owned'", (inv_id, uid))
        row = await cur.fetchone()
        if not row: return None
        upd = await c.execute("UPDATE inventory SET status='sold' WHERE id=? AND status='owned'", (inv_id,))
        if upd.rowcount != 1: return None
        coins = int(row["value"] * ratio)
        await change_balance(c, uid, coins)
        return coins

async def request_withdraw(uid, inv_id):
    async with tx() as c:
        cur = await c.execute("UPDATE inventory SET status='withdraw_pending' WHERE id=? AND user_id=? AND status='owned'", (inv_id, uid))
        if cur.rowcount != 1: return None
    return await _one("SELECT * FROM inventory WHERE id=?", (inv_id,))

async def resolve_withdraw(inv_id, ok: bool):
    async with tx() as c:
        cur = await c.execute("UPDATE inventory SET status=? WHERE id=? AND status='withdraw_pending'", ("withdrawn" if ok else "owned", inv_id))
        if cur.rowcount != 1: return None
    return await _one("SELECT * FROM inventory WHERE id=?", (inv_id,))

async def create_nft_request(uid, comment) -> int:
    async with tx() as c:
        cur = await c.execute("INSERT INTO payments(user_id,kind,status,comment,created) VALUES(?,?,?,?,?)",
                              (uid, "nft", "pending", comment[:300], int(time.time())))
        return cur.lastrowid

async def approve_nft(pid, amount):
    async with tx() as c:
        cur = await c.execute("SELECT user_id FROM payments WHERE id=? AND kind='nft' AND status='pending'", (pid,))
        row = await cur.fetchone()
        if not row: return None
        await c.execute("UPDATE payments SET status='approved', amount=? WHERE id=?", (amount, pid))
        await change_balance(c, row["user_id"], amount)
        return row["user_id"]

async def reject_nft(pid):
    async with tx() as c:
        cur = await c.execute("SELECT user_id FROM payments WHERE id=? AND kind='nft' AND status='pending'", (pid,))
        row = await cur.fetchone()
        if not row: return None
        await c.execute("UPDATE payments SET status='rejected' WHERE id=?", (pid,))
        return row["user_id"]

async def pending_nft(): return await _all("SELECT * FROM payments WHERE kind='nft' AND status='pending' ORDER BY id")

async def stats():
    return await _one("SELECT (SELECT COUNT(*) FROM users) u, (SELECT COALESCE(SUM(amount),0) FROM payments WHERE kind='stars') stars, "
                      "(SELECT COUNT(*) FROM spins) spins, (SELECT COALESCE(SUM(price-value),0) FROM spins) profit")
