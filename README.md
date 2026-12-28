# MK Family: ИИ-гид по ресторанам и заказам

Гость пишет обычной фразой на русском или казахском: «Нас двое, хотим азиатское, не острое, до 7 000 ₸».
Бот подбирает ресторан группы MK Family в Актобе и набор блюд под бюджет, объясняет выбор, предлагает одно
дополнение, оформляет заказ и передаёт его оператору. Один и тот же бот отвечает в WhatsApp и в веб-чате.

Это прототип для хакатона: оплата имитируется, заказ на кухню не уходит.

## Кейс → решение

| Что просит кейс | Как сделано |
|---|---|
| Понимать свободный текст, казахский русской раскладкой, смесь языков | Правила и словари, а сложные фразы разбирает Gemini |
| Не выдумывать блюда, цены и рестораны | Модель не пишет ответ: она понимает фразу и настроение гостя. Каждую строку с ценой создаёт `Menu.line()` из `data/menu.json` |
| Укладываться в бюджет и число гостей | Подбор в коде: порции, дети, ограничения по питанию, остаток на напитки и салаты |
| Честно говорить о составе | Если состав неизвестен или есть аллергия, бот не обещает безопасность и передаёт вопрос оператору |
| Реальное время и доставка | Часы каждого филиала, не меньше 60 минут, пороги 7 000 и 15 000 ₸ |
| Работать без ИИ | Нет ключа, лимит или тайм-аут: бот отвечает по правилам |

Подробно: [архитектура](docs/ARCHITECTURE.md), [критерии и статусы](docs/criteria.md), [30 проверок](docs/CHECKS.md).

## Запуск

Нужен Python 3.12 или новее. Ключи не обязательны: без них работает веб-чат по правилам.

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements-dev.txt
copy .env.example .env
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

На macOS и Linux вместо `.venv\Scripts\python` пишите `.venv/bin/python`, вместо `copy` пишите `cp`.

Откройте http://localhost:8000. Адрес http://localhost:8000/?test=1 помечает заказы как тестовые.

В Docker:

```bash
docker build -t mk-family-bot .
docker run --rm -p 8000:8000 --env-file .env mk-family-bot
```

### Настройки `.env`

| Переменная | Зачем |
|---|---|
| `LLM_API_KEY` | Ключ Gemini для сложных фраз и настроения гостя |
| `LLM_SPARE_MODEL` | Запасная модель, когда у основной закончился дневной лимит (500 запросов на бесплатном тарифе) |
| `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_APP_SECRET`, `WHATSAPP_VERIFY_TOKEN` | WhatsApp Cloud API, тестовый номер Meta |
| `D360_API_KEY` | WhatsApp через песочницу 360dialog |
| `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN` | WhatsApp через Twilio Sandbox, см. `docs/DEPLOY.md` |
| `DATABASE_URL` | Пусто: файл SQLite. На сервере: адрес Postgres |

Размещение на Render по шагам: [docs/DEPLOY.md](docs/DEPLOY.md).

### WhatsApp

1. В Meta for Developers создайте приложение с продуктом WhatsApp, возьмите тестовый номер и добавьте получателя.
2. Заполните четыре переменные `WHATSAPP_*` и запустите сервис на адресе с HTTPS.
3. В настройках webhook укажите `https://ваш-адрес/webhook/whatsapp`, тот же `WHATSAPP_VERIFY_TOKEN` и подпишитесь
   на поле `messages`.

### WhatsApp через песочницу 360dialog

Официальная бесплатная песочница, компания и аккаунт Meta не нужны. С телефона отправьте `START` на
[wa.me/551146733492](https://wa.me/551146733492?text=START), полученный ключ запишите в `D360_API_KEY`. Адрес для входящих
сервис настроит сам. Лимит песочницы 25 ответов на один телефон. Подробно: [docs/DEPLOY.md](docs/DEPLOY.md).

## Проверка

Понимание незнакомых фраз и один полный заказ на запущенном сервере:

```powershell
.venv\Scripts\python -X utf8 -m tests.heldout heldout4.json
.venv\Scripts\python -m tests.smoke http://localhost:8000
```

Результаты наборов до и после правок: [критерии и статусы](docs/criteria.md).

```powershell
.venv\Scripts\python -m pytest
.venv\Scripts\python -m ruff check .
.venv\Scripts\python -m mypy
```

Тесты не ходят в сеть и не вызывают модель.

## Личные данные и безопасность

- Ключи только в `.env`. Хук `.githooks/pre-commit` не пропускает их в коммит: `git config core.hooksPath .githooks`.
- Телефоны и адреса не отправляются в модель, в журналах телефоны скрыты.
- Подпись каждого запроса от Meta проверяется, повторная доставка не создаёт второй заказ.
- На бесплатном тарифе Google может использовать тексты запросов для улучшения своих продуктов.

## Что взято готовым

- Каркас сервиса (Dockerfile, настройки ruff и mypy, типы ошибок слоя ИИ) и правила работы (`AGENTS.md`,
  `.claude/hooks/guard.py`, `.githooks/pre-commit`) взяты из набора hackathon-kit, подготовленного до хакатона.
- Меню `data/menu.json` собрано с открытых страниц aktobefood.kz.
- Шрифт Golos Text загружается с Google Fonts.
- Код писали с помощью ИИ-ассистентов Claude Code и Codex.
