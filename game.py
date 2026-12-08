import hashlib, hmac, json, os, random, sqlite3, threading
from urllib.parse import parse_qsl

TOKEN = os.getenv("BOT_TOKEN", "")
ADMINS = [int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x.isdigit()]
RTP = 0.85  # доля стоимости кейса, которая в среднем возвращается игроку
# Новые предметы только добавляются в конец: индексы старых не меняются.
# (название, значок, стоимость в ⭐, NFT?)
TIERS = [("Леденец", "🍬", 3, 0), ("Монета", "🪙", 8, 0), ("Мишка", "🧸", 20, 0), ("Букет", "💐", 45, 0),
         ("Кубок", "🏆", 100, 0), ("Бриллиант", "💎", 250, 0), ("Корона", "👑", 600, 0), ("Слиток", "🥇", 2000, 0),
         ("Роза", "🌹", 6, 0), ("Шоколад", "🍫", 15, 0), ("Торт", "🎂", 30, 0), ("Ракета", "🚀", 70, 0),
         ("Кольцо", "💍", 160, 0), ("Шампанское", "🍾", 350, 0),
         ("Eternal Rose", "🥀", 500, 1), ("Precious Peach", "🍑", 800, 1), ("Heart Locket", "💝", 1200, 1),
         ("Astral Shard", "💠", 1800, 1), ("Heroic Helmet", "🪖", 2800, 1), ("Plush Pepe", "🐸", 4000, 1),
         ("Durov's Cap", "🧢", 6000, 1)]
CASES = [("mini", "Мини", 5, "🍬"), ("start", "Стартовый", 10, "🎁"), ("fun", "Весёлый", 25, "🎈"),
         ("gold", "Золотой", 50, "✨"), ("royal", "Королевский", 100, "👑"), ("elite", "Элитный", 250, "💎"),
         ("mythic", "Мифический", 500, "🔮"), ("legend", "Легендарный", 1000, "🏆"), ("nft", "NFT-кейс", 2000, "🐸")]
TASKS = [  # (id, название, награда ⭐, ссылка t.me/…)
    ("sub", "Подписаться на канал", 10, "kPo4wVFR442MzRi")]
SELL = 9  # продажа предмета: стоимость * 9 / 10
rng = random.SystemRandom()


def make_table(price):
    ids = [i for i, t in enumerate(TIERS) if price * 0.1 <= t[2] <= price * 15]
    lo, hi = 0.0, 8.0
    for _ in range(60):
        p = (lo + hi) / 2
        w = [TIERS[i][2] ** -p for i in ids]
        ev = sum(a * TIERS[i][2] for a, i in zip(w, ids)) / sum(w)
        lo, hi = (p, hi) if ev > price * RTP else (lo, p)
    s = sum(w)
    return [(i, a / s) for i, a in zip(ids, w)]


TABLES = {c[0]: make_table(c[2]) for c in CASES}

DB_PATH = os.getenv("DB_PATH", "cases.sqlite3")
if os.path.dirname(DB_PATH):
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
db = sqlite3.connect(DB_PATH, check_same_thread=False)
lock = threading.Lock()
db.executescript("""
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS items(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, tier INTEGER, status TEXT DEFAULT 'own');
CREATE TABLE IF NOT EXISTS tasks_done(user_id INTEGER, task TEXT, PRIMARY KEY(user_id, task));
CREATE TABLE IF NOT EXISTS payments(charge TEXT PRIMARY KEY, user_id INTEGER, amount INTEGER);
""")


def auth(init):
    d = dict(parse_qsl(init, keep_blank_values=True))
    h = d.pop("hash", "")
    chk = "\n".join(f"{k}={v}" for k, v in sorted(d.items()))
    key = hmac.new(b"WebAppData", TOKEN.encode(), hashlib.sha256).digest()
    if not hmac.compare_digest(hmac.new(key, chk.encode(), hashlib.sha256).hexdigest(), h):
        raise ValueError("bad init")
    return json.loads(d["user"])["id"]


def balance(uid):
    db.execute("INSERT OR IGNORE INTO users(id) VALUES(?)", (uid,))
    return db.execute("SELECT balance FROM users WHERE id=?", (uid,)).fetchone()[0]


def state(uid):
    with lock:
        bal = balance(uid)
        items = [{"id": i, "tier": t} for i, t in db.execute(
            "SELECT id,tier FROM items WHERE user_id=? AND status='own' ORDER BY id DESC", (uid,))]
    cases = [{"id": c[0], "name": c[1], "price": c[2], "icon": c[3],
              "drops": [{"t": t, "p": p} for t, p in TABLES[c[0]]]} for c in CASES]
    with lock:
        done = {r[0] for r in db.execute("SELECT task FROM tasks_done WHERE user_id=?", (uid,))}
    tasks = [{"id": t[0], "title": t[1], "reward": t[2], "link": t[3], "done": t[0] in done} for t in TASKS]
    return {"tasks": tasks, "balance": bal, "items": items, "cases": cases, "tiers": TIERS}


def open_case(uid, cid):
    case = next((c for c in CASES if c[0] == cid), None)
    if not case:
        raise ValueError("Такого кейса нет")
    with lock:
        if balance(uid) < case[2]:
            raise ValueError("Не хватает ⭐, пополни баланс")
        tab = TABLES[cid]
        tier = rng.choices([t for t, _ in tab], [p for _, p in tab])[0]
        db.execute("UPDATE users SET balance=balance-? WHERE id=?", (case[2], uid))
        iid = db.execute("INSERT INTO items(user_id,tier) VALUES(?,?)", (uid, tier)).lastrowid
        db.commit()
    return {"id": iid, "tier": tier}


def upgrade(uid, iid, target):
    if not isinstance(target, int) or not 0 <= target < len(TIERS):
        raise ValueError("Цель не найдена")
    with lock:
        r = db.execute("SELECT tier FROM items WHERE id=? AND user_id=? AND status='own'", (iid, uid)).fetchone()
        if not r or TIERS[target][2] <= TIERS[r[0]][2]:
            raise ValueError("Так улучшить нельзя")
        chance = 0.9 * TIERS[r[0]][2] / TIERS[target][2]
        if chance < 0.03:
            raise ValueError("Слишком высокая цель")
        win = rng.random() < chance
        db.execute("UPDATE items SET status='gone' WHERE id=?", (iid,))
        new = db.execute("INSERT INTO items(user_id,tier) VALUES(?,?)", (uid, target)).lastrowid if win else None
        db.commit()
    return {"win": win, "chance": chance, "id": new, "tier": target}


def withdraw(uid, iid):
    with lock:
        r = db.execute("SELECT tier FROM items WHERE id=? AND user_id=? AND status='own'", (iid, uid)).fetchone()
        if not r:
            raise ValueError("Предмет не найден")
        db.execute("UPDATE items SET status='wd' WHERE id=?", (iid,))
        db.commit()
    return r[0]


def credit(uid, amount, charge):
    with lock:
        if db.execute("SELECT 1 FROM payments WHERE charge=?", (charge,)).fetchone():
            return
        balance(uid)
        db.execute("INSERT INTO payments VALUES(?,?,?)", (charge, uid, amount))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))
        db.commit()


def sell(uid, iid):
    with lock:
        r = db.execute("SELECT tier FROM items WHERE id=? AND user_id=? AND status='own'", (iid, uid)).fetchone()
        if not r:
            raise ValueError("Предмет не найден")
        price = TIERS[r[0]][2] * SELL // 10
        db.execute("UPDATE items SET status='sold' WHERE id=?", (iid,))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (price, uid))
        db.commit()
        return {"price": price, "balance": balance(uid)}


def give(uid, tier):
    """Ручное внесение предмета (например, NFT) админом."""
    if not 0 <= tier < len(TIERS):
        raise ValueError("Нет такого предмета")
    with lock:
        balance(uid)
        iid = db.execute("INSERT INTO items(user_id,tier) VALUES(?,?)", (uid, tier)).lastrowid
        db.commit()
    return iid


def claim(uid, tid):
    t = next((x for x in TASKS if x[0] == tid), None)
    if not t:
        raise ValueError("Задания нет")
    with lock:
        if db.execute("SELECT 1 FROM tasks_done WHERE user_id=? AND task=?", (uid, tid)).fetchone():
            raise ValueError("Награда уже получена")
        balance(uid)
        db.execute("INSERT INTO tasks_done VALUES(?,?)", (uid, tid))
        db.execute("UPDATE users SET balance=balance+? WHERE id=?", (t[2], uid))
        db.commit()
        return {"reward": t[2], "balance": balance(uid)}
