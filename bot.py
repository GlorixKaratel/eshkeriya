"""Telegram-бот для входа. Запускается сам вместе с app.py."""
import time

import config
from app import background_tick, connect, now, tg_api as call


def pending(code):
    con = connect()
    try:
        return bool(con.execute(
            "SELECT 1 FROM logins WHERE code=? AND tg_id IS NULL AND created>?",
            (code, now() - 600)).fetchone())
    finally:
        con.close()


def handle(upd):
    msg = upd.get("message")
    if msg and msg.get("text", "").startswith("/start"):
        chat = msg["chat"]["id"]
        code = msg["text"][6:].strip()
        if chat != msg["from"]["id"]:
            return
        if not code or not pending(code):
            call("sendMessage", chat_id=chat,
                 text="Привет! 👋 Открой сайт, нажми «Войти» и приходи по ссылке оттуда.")
            return
        call("sendMessage", chat_id=chat,
             text="Войти на сайт эщкериков? 🏛️\nЖми «Да», только если ты САМ сейчас "
                  "открыл сайт. Если ссылку тебе кто-то прислал — не жми!",
             reply_markup={"inline_keyboard": [[
                 {"text": "✅ Да, это я", "callback_data": code}]]})
    cb = upd.get("callback_query")
    if cb:
        user = cb["from"]
        con = connect()
        try:
            with con:
                ok = con.execute(
                    "UPDATE logins SET tg_id=?, name=?, username=? "
                    "WHERE code=? AND tg_id IS NULL AND created>?",
                    (user["id"], user.get("first_name", "Аноним"), user.get("username"),
                     cb.get("data"), now() - 600)).rowcount
        finally:
            con.close()
        call("answerCallbackQuery", callback_query_id=cb["id"],
             text="Готово! Вернись на сайт ✅" if ok else "Ссылка устарела 😕")


def main():
    if not config.BOT_TOKEN:
        raise SystemExit("Задай BOT_TOKEN (в Render: Environment)")
    offset = 0
    while True:
        try:
            name = call("getMe")["username"]
            break
        except Exception as e:
            print("Не могу подключиться к Telegram:", type(e).__name__)
            time.sleep(5)
    con = connect()
    try:
        with con:
            con.execute("INSERT INTO settings(key,value) VALUES('bot',?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (name,))
    finally:
        con.close()
    print(f"Бот @{name} запущен 🤖")
    while True:
        try:
            for upd in call("getUpdates", offset=offset, timeout=30):
                offset = upd["update_id"] + 1
                try:
                    handle(upd)
                except Exception as e:
                    print("Ошибка обработки:", type(e).__name__)
            background_tick()  # автоочистка чата, даже если на сайт никто не заходит
        except Exception as e:
            print("Нет связи с Telegram:", type(e).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
