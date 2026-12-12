import hashlib
import hmac
import json
import threading
import urllib.request
import random
import secrets
import sqlite3
import time
from datetime import datetime, timedelta
from functools import wraps
from pathlib import Path

from PIL import Image, ImageOps
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)

import config

BASE = Path(__file__).parent
DB = BASE / "state.db"
KEY_FILE = BASE / "secret.key"
UPLOADS = BASE / "static" / "uploads"
MAX_DESCR = 1300
Image.MAX_IMAGE_PIXELS = 30_000_000

app = Flask(__name__)
if not KEY_FILE.exists():
    KEY_FILE.write_text(secrets.token_hex(32))
app.secret_key = KEY_FILE.read_text().strip()
app.config.update(SESSION_COOKIE_SAMESITE="Lax",
                  PERMANENT_SESSION_LIFETIME=timedelta(days=30),
                  MAX_CONTENT_LENGTH=8 * 1024 * 1024)

# Деньги храним целым числом во флушках: 1 эщкерик = 100 флушек
F = 100

# код: (название, мин. зарплата, макс. зарплата, лимит мест или None)
RANKS = {
    "glavar":   ("👑 Главарь",          100000, 100000, None),
    "magistr1": ("🔮 Магистр №1",        70000,  70000, 1),
    "magistr2": ("✨ Магистр №2",        47000,  47000, None),
    "general":  ("🎖️ Генерал",           65000,  65000, 2),
    "military": ("⚔️ Военный",           20000,  60000, None),
    "diplomat": ("🕊️ Дипломат",          40000,  40000, None),
    "engineer": ("🔧 Инженер",           35000,  35000, None),
    "merchant": ("💼 Купец",             30000,  30000, None),
    "spy":      ("🕵️ Разведчик",         25000,  45000, None),
    "citizen":  ("🏠 Гражданин",         15000,  15000, None),
    "newbie":   ("🐣 Новобранец",        10000,  10000, None),
}

CATS = {"territory": "🗺️ Территории", "item": "📦 Вещи",
        "weapon": "🗡️ Оружие", "army": "🪖 Военные и техника"}

SHOP = [
    # категория, название, описание, цена, мощность
    ("item", "Флаг государства", "Чтобы все знали, чей ты", 2000, 0),
    ("item", "Золотая корона", "Понты бесценны, но цена есть", 150000, 0),
    ("item", "Дворец", "С троном и вайфаем", 500000, 0),
    ("weapon", "Меч", "Классика", 5000, 5),
    ("weapon", "Арбалет", "Тихо и метко", 12000, 12),
    ("weapon", "Пушка", "Большой бабах", 40000, 45),
    ("army", "Отряд пехоты", "Бойцы за еду и славу", 25000, 30),
    ("army", "Броневик", "Едет и не жалуется", 80000, 110),
    ("army", "Танк «Эщкере»", "Аргумент в любом споре", 200000, 300),
    ("army", "Истребитель", "Сверху виднее", 350000, 550),
    ("army", "Линкор «Флушка»", "Самое мощное, что есть", 700000, 1200),
]

LANDS = [
    # название, цена, оборона, доход в неделю
    ("Деревня Флушкино", 50000, 20, 3000),
    ("Лес Тишины", 90000, 60, 6000),
    ("Порт Эщкерск", 200000, 180, 15000),
    ("Горы Базы", 300000, 350, 22000),
    ("Нефтяные поля", 500000, 600, 40000),
    ("Столичный остров", 1000000, 1500, 90000),
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
 id INTEGER PRIMARY KEY, tg_id INTEGER UNIQUE NOT NULL, name TEXT NOT NULL,
 username TEXT, rank TEXT NOT NULL DEFAULT 'newbie', salary INTEGER NOT NULL,
 balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0),
 is_admin INTEGER NOT NULL DEFAULT 0, last_pay TEXT, last_attack REAL DEFAULT 0);
CREATE TABLE IF NOT EXISTS shop(
 id INTEGER PRIMARY KEY, cat TEXT, name TEXT, descr TEXT,
 price INTEGER, power INTEGER);
CREATE TABLE IF NOT EXISTS inventory(
 user_id INTEGER, shop_id INTEGER, qty INTEGER NOT NULL CHECK(qty>=0),
 PRIMARY KEY(user_id, shop_id));
CREATE TABLE IF NOT EXISTS lands(
 id INTEGER PRIMARY KEY, name TEXT, price INTEGER, defense INTEGER,
 income INTEGER, owner_id INTEGER);
CREATE TABLE IF NOT EXISTS offers(
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, kind TEXT, cat TEXT,
 shop_id INTEGER, land_id INTEGER, title TEXT, qty INTEGER DEFAULT 1,
 price INTEGER, created TEXT);
CREATE TABLE IF NOT EXISTS log(id INTEGER PRIMARY KEY, at TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS logins(
 code TEXT PRIMARY KEY, tg_id INTEGER, name TEXT, username TEXT, created REAL);
CREATE TABLE IF NOT EXISTS decrees(
 id INTEGER PRIMARY KEY AUTOINCREMENT, author TEXT, title TEXT, descr TEXT,
 image TEXT, created TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
"""


def connect():
    con = sqlite3.connect(DB, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    con = connect()
    with con:
        con.executescript(SCHEMA)
        # обновление старой базы без потери прогресса
        for table, col in (("offers", "descr"), ("offers", "image"), ("shop", "image")):
            if col not in [r["name"] for r in con.execute(f"PRAGMA table_info({table})")]:
                con.execute(f"ALTER TABLE {table} ADD COLUMN {col} TEXT")
        if not con.execute("SELECT 1 FROM shop").fetchone():
            con.executemany(
                "INSERT INTO shop(cat,name,descr,price,power) VALUES(?,?,?,?,?)",
                [(c, n, d, p * F, w) for c, n, d, p, w in SHOP])
            con.executemany(
                "INSERT INTO lands(name,price,defense,income) VALUES(?,?,?,?)",
                [(n, p * F, d, i * F) for n, p, d, i in LANDS])
    con.close()
    UPLOADS.mkdir(parents=True, exist_ok=True)


def db():
    if "db" not in g:
        g.db = connect()
    return g.db


@app.teardown_appcontext
def close_db(_):
    con = g.pop("db", None)
    if con:
        con.close()


def news(text):
    db().execute("INSERT INTO log(at,text) VALUES(?,?)",
                 (datetime.now().strftime("%d.%m %H:%M"), text))


@app.template_filter("money")
def money(v):
    e, f = divmod(int(v), F)
    s = f"{e:,}".replace(",", " ") + " эщк."
    return s + (f" {f} фл." if f else "")


def parse_money(s):
    try:
        v = round(float(str(s).replace(",", ".").replace(" ", "")) * F)
    except (ValueError, OverflowError):
        return None
    return v if 0 < v <= 10**12 else None


def parse_int(s, lo=1, hi=1000):
    try:
        v = int(s)
    except (TypeError, ValueError):
        return None
    return v if lo <= v <= hi else None


def clean_descr():
    """Описание до 1300 символов. None, если длиннее."""
    text = request.form.get("descr", "").replace("\r\n", "\n").strip()
    return text if len(text) <= MAX_DESCR else None


def save_image():
    """Картинка из формы -> имя файла. "" если не прикрепили, None если это не картинка."""
    f = request.files.get("image")
    if not f or not f.filename:
        return ""
    try:
        img = Image.open(f.stream)
        if img.format not in ("JPEG", "PNG", "WEBP", "GIF"):
            return None
        img = ImageOps.exif_transpose(img).convert("RGB")
        img.thumbnail((1400, 1400))
        name = secrets.token_hex(12) + ".jpg"
        img.save(UPLOADS / name, "JPEG", quality=85)
        return name
    except Exception:
        return None


def drop_image(name):
    if name:
        (UPLOADS / name).unlink(missing_ok=True)


def tg_api(method, http_timeout=40, **params):
    req = urllib.request.Request(
        f"https://api.telegram.org/bot{config.BOT_TOKEN}/{method}",
        json.dumps(params).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=http_timeout) as r:
        return json.load(r)["result"]


def notify(uid, text):
    """Уведомление в Telegram. Отправляется только после сохранения сделки."""
    row = db().execute("SELECT tg_id FROM users WHERE id=?", (uid,)).fetchone()
    if row and row["tg_id"] > 0 and config.BOT_TOKEN:
        g.setdefault("notes", []).append((row["tg_id"], text))


def send_notes(notes):
    for chat, text in notes:
        try:
            tg_api("sendMessage", http_timeout=10, chat_id=chat, text=text)
        except Exception:
            pass


def bot_username():
    if config.BOT_USERNAME:
        return config.BOT_USERNAME
    row = db().execute("SELECT value FROM settings WHERE key='bot'").fetchone()
    return row["value"] if row else ""


def week_key():
    y, w, _ = datetime.now().isocalendar()
    return f"{y}-{w:02d}"


def pay_weekly(uid):
    """Ленивая выплата: при первом заходе на новой неделе. Пропущенные не копятся."""
    wk = week_key()
    cur = db().execute(
        "UPDATE users SET last_pay=? WHERE id=? AND (last_pay IS NULL OR last_pay<?)",
        (wk, uid, wk))
    if not cur.rowcount:
        return
    u = db().execute("SELECT salary FROM users WHERE id=?", (uid,)).fetchone()
    land = db().execute("SELECT COALESCE(SUM(income),0) s FROM lands WHERE owner_id=?",
                        (uid,)).fetchone()["s"]
    total = u["salary"] + land
    db().execute("UPDATE users SET balance=balance+? WHERE id=?", (total, uid))
    flash(f"💸 Недельная выплата: +{money(total)}")


@app.before_request
def load_user():
    if request.method == "POST":
        token = session.get("csrf")
        if not token or not hmac.compare_digest(token.encode(),
                                                request.form.get("csrf", "").encode()):
            abort(400)
        # берём блокировку записи сразу, чтобы двойной клик не купил дважды
        db().execute("BEGIN IMMEDIATE")
    g.user = None
    if "uid" in session:
        g.user = db().execute("SELECT * FROM users WHERE id=?",
                              (session["uid"],)).fetchone()
        if g.user and g.user["last_pay"] != week_key():
            pay_weekly(g.user["id"])
            if request.method == "GET":
                db().commit()
            g.user = db().execute("SELECT * FROM users WHERE id=?",
                                  (session["uid"],)).fetchone()


@app.context_processor
def inject():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return dict(user=g.get("user"), boss=is_boss(g.get("user")), MAX_DESCR=MAX_DESCR,
                RANKS=RANKS, CATS=CATS, csrf=session["csrf"])


def login_required(fn):
    @wraps(fn)
    def wrap(*a, **kw):
        if not g.user:
            flash("Гости только смотрят 👀 Войди через Telegram")
            return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrap


def is_boss(u):
    return bool(u) and (bool(u["is_admin"]) or u["rank"] == "glavar")


def boss_required(fn):
    @wraps(fn)
    def wrap(*a, **kw):
        if not is_boss(g.user):
            abort(403)
        return fn(*a, **kw)
    return wrap


def admin_required(fn):
    @wraps(fn)
    def wrap(*a, **kw):
        if not g.user or not g.user["is_admin"]:
            abort(403)
        return fn(*a, **kw)
    return wrap


def done(msg, endpoint, ok=True):
    """Сохранить (или откатить) изменения и вернуться на страницу."""
    db().commit() if ok else db().rollback()
    notes = g.pop("notes", [])
    if ok and notes:
        threading.Thread(target=send_notes, args=(notes,), daemon=True).start()
    flash(msg)
    return redirect(url_for(endpoint))


def take_money(uid, amount):
    return db().execute(
        "UPDATE users SET balance=balance-? WHERE id=? AND balance>=?",
        (amount, uid, amount)).rowcount == 1


def give_money(uid, amount):
    db().execute("UPDATE users SET balance=balance+? WHERE id=?", (amount, uid))


def take_item(uid, shop_id, qty):
    return db().execute(
        "UPDATE inventory SET qty=qty-? WHERE user_id=? AND shop_id=? AND qty>=?",
        (qty, uid, shop_id, qty)).rowcount == 1


def give_item(uid, shop_id, qty):
    db().execute(
        "INSERT INTO inventory VALUES(?,?,?) ON CONFLICT(user_id,shop_id) "
        "DO UPDATE SET qty=qty+excluded.qty", (uid, shop_id, qty))


def power_of(uid):
    return db().execute(
        "SELECT COALESCE(SUM(s.power*i.qty),0) p FROM inventory i "
        "JOIN shop s ON s.id=i.shop_id WHERE i.user_id=?", (uid,)).fetchone()["p"]


# ---------- Вход ----------

def is_owner(tg_id, username):
    """Узнаём главаря по ID или по юзу. Юз срабатывает, только пока админа ещё нет,
    дальше аккаунт привязан к ID, и смена/перехват юза ничего не даст."""
    if config.ADMIN_TG_ID:
        return tg_id == config.ADMIN_TG_ID
    if db().execute("SELECT 1 FROM users WHERE is_admin=1").fetchone():
        return False
    wanted = config.ADMIN_USERNAME.lstrip("@").lower()
    if wanted:
        return (username or "").lower() == wanted
    return not db().execute("SELECT 1 FROM users").fetchone()


def sign_in(tg_id, name, username):
    u = db().execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
    boss = is_owner(tg_id, username)
    if not u:
        rank = "newbie"
        db().execute(
            "INSERT INTO users(tg_id,name,username,rank,salary) VALUES(?,?,?,?,?)",
            (tg_id, name[:40], username, rank, RANKS[rank][1] * F))
        news(f"🎉 {name[:40]} вступил в государство")
    else:
        db().execute("UPDATE users SET name=?, username=? WHERE id=?",
                     (name[:40], username, u["id"]))
    if boss and not (u and u["is_admin"]):
        # last_pay сбрасываем, чтобы главарь сразу получил свою зарплату
        db().execute("UPDATE users SET rank='glavar', salary=?, is_admin=1, "
                     "last_pay=NULL WHERE tg_id=?", (RANKS["glavar"][1] * F, tg_id))
        news(f"👑 {name[:40]} признан Главарём")
    u = db().execute("SELECT * FROM users WHERE tg_id=?", (tg_id,)).fetchone()
    db().commit()
    session.clear()
    session.permanent = True
    session["uid"] = u["id"]
    flash(f"Здарова, {u['name']}! 👋")
    return redirect(url_for("index"))


@app.route("/login")
def login():
    code = session.get("login_code")
    fresh = code and time.time() - session.get("login_at", 0) < 600
    if not fresh:
        code = secrets.token_urlsafe(16)
        session["login_code"] = code
        session["login_at"] = time.time()
        with db():
            db().execute("DELETE FROM logins WHERE created<?", (time.time() - 600,))
            db().execute("INSERT INTO logins(code,created) VALUES(?,?)",
                         (code, time.time()))
    return render_template("login.html", code=code, bot=bot_username(),
                           dev=config.DEV_LOGIN)


@app.post("/login/check")
def login_check():
    code = session.get("login_code")
    row = db().execute("SELECT * FROM logins WHERE code=? AND created>?",
                       (code, time.time() - 600)).fetchone()
    if not row or not row["tg_id"]:
        return done("⏳ Бот ещё не получил твоё подтверждение. Нажми Start в боте и Да",
                    "login", ok=False)
    db().execute("DELETE FROM logins WHERE code=?", (code,))
    return sign_in(row["tg_id"], row["name"], row["username"])


@app.post("/login/dev")
def login_dev():
    if not config.DEV_LOGIN:
        abort(404)
    name = request.form.get("name", "").strip() or "Тестер"
    fake_id = -int(hashlib.sha256(name.encode()).hexdigest()[:12], 16)
    return sign_in(fake_id, name, None)


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("index"))


# ---------- Страницы ----------

@app.route("/")
def index():
    return render_template(
        "index.html",
        offers=db().execute(
            "SELECT o.*, u.name uname FROM offers o JOIN users u ON u.id=o.user_id "
            "ORDER BY o.id DESC LIMIT 5").fetchall(),
        log=db().execute("SELECT * FROM log ORDER BY id DESC LIMIT 12").fetchall())


@app.route("/citizens")
def citizens():
    rows = db().execute("SELECT * FROM users ORDER BY salary DESC, name").fetchall()
    return render_template("citizens.html",
                           people=[(r, power_of(r["id"])) for r in rows])


@app.route("/shop")
def shop():
    return render_template(
        "shop.html", goods=db().execute("SELECT * FROM shop ORDER BY price").fetchall())


@app.post("/shop/buy/<int:sid>")
@login_required
def buy(sid):
    item = db().execute("SELECT * FROM shop WHERE id=?", (sid,)).fetchone()
    qty = parse_int(request.form.get("qty"), 1, 100)
    if not item or not qty:
        return done("Что-то не так с заказом 🤨", "shop", ok=False)
    if not take_money(g.user["id"], item["price"] * qty):
        return done("Не хватает эщкериков 😢", "shop", ok=False)
    give_item(g.user["id"], sid, qty)
    news(f"🛒 {g.user['name']} купил: {item['name']} ×{qty}")
    return done(f"Куплено: {item['name']} ×{qty} ✅", "shop")


@app.route("/lands")
def lands():
    rows = db().execute(
        "SELECT l.*, u.name uname FROM lands l LEFT JOIN users u ON u.id=l.owner_id "
        "ORDER BY l.price").fetchall()
    return render_template("lands.html", lands=rows,
                           power=power_of(g.user["id"]) if g.user else 0)


@app.post("/lands/buy/<int:lid>")
@login_required
def land_buy(lid):
    land = db().execute("SELECT * FROM lands WHERE id=?", (lid,)).fetchone()
    if not land or land["owner_id"]:
        return done("Эта земля уже занята 🚫", "lands", ok=False)
    if not take_money(g.user["id"], land["price"]):
        return done("Не хватает эщкериков 😢", "lands", ok=False)
    db().execute("UPDATE lands SET owner_id=? WHERE id=?", (g.user["id"], lid))
    news(f"🗺️ {g.user['name']} купил территорию {land['name']}")
    return done(f"Теперь {land['name']} твоя 🎉", "lands")


COOLDOWN = 6 * 3600


def lose_army(uid, share):
    """Потери: каждая боевая единица гибнет с вероятностью share."""
    rows = db().execute(
        "SELECT i.shop_id, i.qty FROM inventory i JOIN shop s ON s.id=i.shop_id "
        "WHERE i.user_id=? AND s.power>0", (uid,)).fetchall()
    lost = 0
    for r in rows:
        n = sum(random.random() < share for _ in range(r["qty"]))
        if n:
            take_item(uid, r["shop_id"], n)
            lost += n
    return lost


@app.post("/lands/attack/<int:lid>")
@login_required
def attack(lid):
    land = db().execute("SELECT * FROM lands WHERE id=?", (lid,)).fetchone()
    me = g.user["id"]
    if not land or land["owner_id"] == me:
        return done("Свою землю не атакуют 🙃", "lands", ok=False)
    wait = COOLDOWN - (time.time() - (g.user["last_attack"] or 0))
    if wait > 0:
        return done(f"Армия отдыхает 😴 Ещё {int(wait // 60) + 1} мин.", "lands", ok=False)
    atk = power_of(me)
    if not atk:
        return done("У тебя нет армии и оружия 🤷", "lands", ok=False)
    owner = land["owner_id"]
    defense = land["defense"] + (power_of(owner) // 2 if owner else 0)
    a, d = atk * random.uniform(0.8, 1.2), defense * random.uniform(0.8, 1.2)
    db().execute("UPDATE users SET last_attack=? WHERE id=?", (time.time(), me))
    if a > d:
        lost = lose_army(me, 0.10)
        if owner:
            lose_army(owner, 0.10)
        db().execute("UPDATE lands SET owner_id=? WHERE id=?", (me, lid))
        # объявления о продаже этой земли от старого хозяина больше не действуют
        db().execute("DELETE FROM offers WHERE land_id=?", (lid,))
        if owner:
            notify(owner, f"⚔️ {g.user['name']} отжал у тебя {land['name']}!")
        news(f"⚔️ {g.user['name']} захватил {land['name']}!")
        return done(f"ПОБЕДА 🏆 {land['name']} твоя. Потери: {lost}", "lands")
    lost = lose_army(me, 0.25)
    news(f"🛡️ {g.user['name']} не смог взять {land['name']}")
    return done(f"Поражение 💀 Потери: {lost}", "lands")


# ---------- Рынок между игроками ----------

@app.route("/market")
def market():
    cat = request.args.get("cat")
    sql = ("SELECT o.*, u.name uname FROM offers o JOIN users u ON u.id=o.user_id "
           + ("WHERE o.cat=? " if cat in CATS else "") + "ORDER BY o.id DESC")
    offers = db().execute(sql, (cat,) if cat in CATS else ()).fetchall()
    mine_items, mine_lands = [], []
    if g.user:
        mine_items = db().execute(
            "SELECT s.*, i.qty FROM inventory i JOIN shop s ON s.id=i.shop_id "
            "WHERE i.user_id=? AND i.qty>0", (g.user["id"],)).fetchall()
        mine_lands = db().execute(
            "SELECT * FROM lands WHERE owner_id=? AND id NOT IN "
            "(SELECT land_id FROM offers WHERE land_id IS NOT NULL)",
            (g.user["id"],)).fetchall()
    return render_template(
        "market.html", offers=offers, cat=cat, mine_items=mine_items,
        mine_lands=mine_lands,
        goods=db().execute("SELECT * FROM shop ORDER BY cat, price").fetchall())


@app.post("/market/new")
@login_required
def offer_new():
    """sell: товар/земля замораживаются. buy: замораживаются деньги."""
    me = g.user["id"]
    mode = request.form.get("mode")
    price = parse_money(request.form.get("price"))
    qty = parse_int(request.form.get("qty", "1"))
    if not price or not qty:
        return done("Проверь цену и количество 🤨", "market", ok=False)
    target = request.form.get("target", "")
    kind_t, _, num = target.partition(":")
    num = parse_int(num, 1, 10**9)
    shop_id = land_id = None
    if kind_t == "s" and num:
        item = db().execute("SELECT * FROM shop WHERE id=?", (num,)).fetchone()
        if not item:
            abort(400)
        shop_id, cat, title = num, item["cat"], item["name"]
    elif kind_t == "l" and num and mode == "sell":
        land = db().execute("SELECT * FROM lands WHERE id=? AND owner_id=?",
                            (num, me)).fetchone()
        if not land or db().execute("SELECT 1 FROM offers WHERE land_id=?",
                                    (num,)).fetchone():
            return done("Эту землю выставить нельзя 🚫", "market", ok=False)
        land_id, cat, title, qty = num, "territory", land["name"], 1
    else:
        return done("Выбери, что продаёшь или покупаешь", "market", ok=False)

    descr = clean_descr()
    if descr is None:
        return done("Описание максимум 1300 символов ✂️", "market", ok=False)
    if mode == "sell":
        if shop_id and not take_item(me, shop_id, qty):
            return done("У тебя столько нет 🤷", "market", ok=False)
    elif mode == "buy":
        if not take_money(me, price):
            return done("Не хватает эщкериков на залог 😢", "market", ok=False)
    else:
        abort(400)
    image = save_image()
    if image is None:
        return done("Это не картинка 🖼️", "market", ok=False)
    db().execute(
        "INSERT INTO offers(user_id,kind,cat,shop_id,land_id,title,qty,price,created,"
        "descr,image) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (me, mode, cat, shop_id, land_id, title, qty, price,
         datetime.now().strftime("%d.%m"), descr, image))
    verb = "продаёт" if mode == "sell" else "хочет купить"
    news(f"📢 {g.user['name']} {verb}: {title} ×{qty} за {money(price)}")
    return done("Объявление выставлено 📢", "market")


@app.post("/market/take/<int:oid>")
@login_required
def offer_take(oid):
    o = db().execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()
    me = g.user["id"]
    if not o or o["user_id"] == me:
        return done("Объявление недоступно 🚫", "market", ok=False)
    if o["kind"] == "sell":
        if not take_money(me, o["price"]):
            return done("Не хватает эщкериков 😢", "market", ok=False)
        give_money(o["user_id"], o["price"])
        if o["land_id"]:
            moved = db().execute("UPDATE lands SET owner_id=? WHERE id=? AND owner_id=?",
                                 (me, o["land_id"], o["user_id"])).rowcount
            if not moved:
                return done("Землю уже отжали 😅", "market", ok=False)
        else:
            give_item(me, o["shop_id"], o["qty"])
    else:  # скупка: продаю автору объявления
        if not take_item(me, o["shop_id"], o["qty"]):
            return done("У тебя этого нет 🤷", "market", ok=False)
        give_item(o["user_id"], o["shop_id"], o["qty"])
        give_money(me, o["price"])
    db().execute("DELETE FROM offers WHERE id=?", (oid,))
    drop_image(o["image"])
    notify(o["user_id"], f"🤝 {g.user['name']} закрыл твою сделку: {o['title']} "
                         f"×{o['qty']} за {money(o['price'])}")
    news(f"🤝 Сделка: {o['title']} ×{o['qty']} за {money(o['price'])}")
    return done("Сделка прошла 🤝", "market")


@app.post("/market/cancel/<int:oid>")
@login_required
def offer_cancel(oid):
    o = db().execute("SELECT * FROM offers WHERE id=?", (oid,)).fetchone()
    if not o or (o["user_id"] != g.user["id"] and not g.user["is_admin"]):
        return done("Нельзя 🚫", "market", ok=False)
    if o["kind"] == "buy":
        give_money(o["user_id"], o["price"])
    elif o["shop_id"]:
        give_item(o["user_id"], o["shop_id"], o["qty"])
    db().execute("DELETE FROM offers WHERE id=?", (oid,))
    drop_image(o["image"])
    return done("Объявление снято, залог вернулся ↩️", "market")


# ---------- Профиль и переводы ----------

@app.route("/me")
@login_required
def me():
    uid = g.user["id"]
    return render_template(
        "me.html", power=power_of(uid),
        items=db().execute(
            "SELECT s.*, i.qty FROM inventory i JOIN shop s ON s.id=i.shop_id "
            "WHERE i.user_id=? AND i.qty>0", (uid,)).fetchall(),
        lands=db().execute("SELECT * FROM lands WHERE owner_id=?", (uid,)).fetchall(),
        others=db().execute("SELECT id,name FROM users WHERE id<>? ORDER BY name",
                            (uid,)).fetchall())


@app.post("/transfer")
@login_required
def transfer():
    to = parse_int(request.form.get("to"), 1, 10**9)
    amount = parse_money(request.form.get("amount"))
    u = db().execute("SELECT * FROM users WHERE id=?", (to,)).fetchone()
    if not u or not amount or to == g.user["id"]:
        return done("Проверь получателя и сумму", "me", ok=False)
    if not take_money(g.user["id"], amount):
        return done("Не хватает эщкериков 😢", "me", ok=False)
    give_money(to, amount)
    notify(to, f"💸 {g.user['name']} перевёл тебе {money(amount)}")
    news(f"💸 {g.user['name']} → {u['name']}: {money(amount)}")
    return done("Перевод отправлен ✅", "me")


# ---------- Казна главаря ----------

@app.route("/treasury")
@boss_required
def treasury():
    return render_template(
        "treasury.html",
        people=db().execute("SELECT * FROM users ORDER BY name").fetchall())


@app.post("/treasury/give")
@boss_required
def treasury_give():
    amount = parse_money(request.form.get("amount"))
    target = request.form.get("to", "")
    note = request.form.get("note", "").strip()[:200]
    if target == "all":
        ids = [r["id"] for r in db().execute("SELECT id FROM users")]
    else:
        num = parse_int(target, 1, 10**9)
        ids = [r["id"] for r in db().execute("SELECT id FROM users WHERE id=?", (num,))]
    if not amount or not ids:
        return done("Проверь получателя и сумму 🤨", "treasury", ok=False)
    for uid in ids:
        give_money(uid, amount)
        notify(uid, f"🏛️ Казна выдала тебе {money(amount)}" + (f"\n{note}" if note else ""))
    if target == "all":
        who = "всем жителям"
    else:
        who = db().execute("SELECT name FROM users WHERE id=?", (ids[0],)).fetchone()["name"]
    news(f"🏛️ {g.user['name']} выдал {who}: {money(amount)}" + (f" ({note})" if note else ""))
    return done("Деньги выданы 💰", "treasury")


# ---------- Указы ----------

@app.route("/decrees")
def decrees():
    return render_template(
        "decrees.html",
        decrees=db().execute("SELECT * FROM decrees ORDER BY id DESC").fetchall())


@app.post("/decrees/new")
@boss_required
def decree_new():
    title = request.form.get("title", "").strip()[:80]
    descr = clean_descr()
    if not title or descr is None:
        return done("Нужен заголовок, текст до 1300 символов ✍️", "decrees", ok=False)
    image = save_image()
    if image is None:
        return done("Это не картинка 🖼️", "decrees", ok=False)
    db().execute("INSERT INTO decrees(author,title,descr,image,created) VALUES(?,?,?,?,?)",
                 (g.user["name"], title, descr, image, datetime.now().strftime("%d.%m.%Y")))
    news(f"📜 Новый указ: {title}")
    for r in db().execute("SELECT id FROM users WHERE id<>?", (g.user["id"],)).fetchall():
        notify(r["id"], f"📜 Новый указ: {title}")
    return done("Указ опубликован 📜", "decrees")


@app.post("/decrees/delete/<int:did>")
@boss_required
def decree_delete(did):
    row = db().execute("SELECT image FROM decrees WHERE id=?", (did,)).fetchone()
    if row:
        drop_image(row["image"])
        db().execute("DELETE FROM decrees WHERE id=?", (did,))
    return done("Указ отменён 🗑️", "decrees")


@app.errorhandler(413)
def too_big(_):
    flash("Картинка слишком большая, максимум 8 МБ 🐘")
    return redirect(url_for("index"))


# ---------- Админка ----------

@app.route("/admin")
@admin_required
def admin():
    return render_template(
        "admin.html",
        people=db().execute("SELECT * FROM users ORDER BY name").fetchall())


@app.post("/admin/user/<int:uid>")
@admin_required
def admin_user(uid):
    u = db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    rank = request.form.get("rank")
    if not u or rank not in RANKS:
        abort(400)
    title, lo, hi, limit = RANKS[rank]
    if limit and u["rank"] != rank:
        n = db().execute("SELECT COUNT(*) c FROM users WHERE rank=?", (rank,)).fetchone()["c"]
        if n >= limit:
            return done(f"Мест на «{title}» больше нет", "admin", ok=False)
    wanted = parse_money(request.form.get("salary")) or lo * F
    salary = min(max(wanted, lo * F), hi * F)
    db().execute("UPDATE users SET rank=?, salary=? WHERE id=?", (rank, salary, uid))
    if rank != u["rank"]:
        news(f"📜 {u['name']} теперь {title}")
    bonus = request.form.get("bonus", "").strip()
    if bonus:
        sign = -1 if bonus.startswith("-") else 1
        v = parse_money(bonus.lstrip("+-"))
        if v:
            db().execute("UPDATE users SET balance=MAX(0,balance+?) WHERE id=?",
                         (sign * v, uid))
            news(f"🏛️ Казна: {u['name']} {'получил' if sign > 0 else 'оштрафован на'} {money(v)}")
    return done(f"{u['name']}: сохранено ✅", "admin")


@app.post("/admin/item")
@admin_required
def admin_item():
    cat = request.form.get("cat")
    name = request.form.get("name", "").strip()[:40]
    price = parse_money(request.form.get("price"))
    power = parse_int(request.form.get("power", "0"), 0, 100000)
    descr = clean_descr()
    if (cat not in CATS or cat == "territory" or not name or not price
            or power is None or descr is None):
        return done("Заполни товар нормально (описание до 1300) 🤨", "admin", ok=False)
    image = save_image()
    if image is None:
        return done("Это не картинка 🖼️", "admin", ok=False)
    db().execute("INSERT INTO shop(cat,name,descr,price,power,image) VALUES(?,?,?,?,?,?)",
                 (cat, name, descr, price, power, image))
    news(f"🆕 В магазине новинка: {name}")
    return done("Товар добавлен ✅", "admin")


init_db()

if __name__ == "__main__":
    if config.BOT_TOKEN:
        import bot
        threading.Thread(target=bot.main, daemon=True).start()
    # host="0.0.0.0" — чтобы друзья из той же Wi-Fi сети могли зайти
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
