"""Telegram-бот для входа. Запускается сам вместе с app.py."""
import time

import config
from app import connect, tg_api as call


def pending(code):
    con = connect()
    row = con.execute("SELECT 1 FROM logins WHERE code=? AND tg_id IS NULL AND created>?",
                      (code, time.time() - 600)).fetchone()
    con.close()
    return bool(row)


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
        with con:
            ok = con.execute(
                "UPDATE logins SET tg_id=?, name=?, username=? "
                "WHERE code=? AND tg_id IS NULL AND created>?",
                (user["id"], user.get("first_name", "Аноним"), user.get("username"),
                 cb.get("data"), time.time() - 600)).rowcount
        con.close()
        call("answerCallbackQuery", callback_query_id=cb["id"],
             text="Готово! Вернись на сайт ✅" if ok else "Ссылка устарела 😕")


def main():
    if not config.BOT_TOKEN:
        raise SystemExit("Впиши BOT_TOKEN в config.py")
    offset = 0
    while True:
        try:
            name = call("getMe")["username"]
            break
        except Exception as e:
            print("Не могу подключиться к Telegram:", type(e).__name__)
            time.sleep(5)
    con = connect()
    with con:
        con.execute("INSERT OR REPLACE INTO settings VALUES('bot',?)", (name,))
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
        except Exception as e:
            print("Нет связи с Telegram:", type(e).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()
