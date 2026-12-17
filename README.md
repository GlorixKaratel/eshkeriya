# 🏛️ Эщкерия

## Neon (PostgreSQL), чтобы эщкерики не пропадали
1. neon.tech -> Sign up -> Create project (регион ближе к Render, например Frankfurt).
2. На панели проекта нажми **Connect**, включи **Connection pooling**, скопируй строку
   вида `postgresql://user:pass@ep-xxx-pooler.eu-central-1.aws.neon.tech/neondb?sslmode=require`
3. Render -> твой сервис -> **Environment** -> **Add Variable**:
   - `DATABASE_URL` = эта строка
   - `BOT_TOKEN` = токен бота
4. **Manual Deploy**. Таблицы, категории, магазин и казна создаются сами при первом запуске.
Без `DATABASE_URL` сайт работает на SQLite (файл state.db), удобно для проверки на компе.
Картинки тоже лежат в базе, не на диске.
Строку с паролем никому не показывай и в GitHub не клади.

## Запуск на компе
`pip install -r requirements.txt` и `python app.py` (сайт на http://localhost:5000).
