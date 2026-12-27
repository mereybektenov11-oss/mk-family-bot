# Размещение на Render

Один бесплатный веб-сервис и одна бесплатная база Postgres, описаны в `render.yaml`.

## Что учесть заранее
- Без посетителей бесплатный сервис засыпает через 15 минут, просыпается около минуты. Первое сообщение после паузы ждёт.
- Бесплатная база живёт 30 дней, резервных копий нет. Для показа и проверки этого хватает.
- Файлы внутри сервиса пропадают при каждом перезапуске, поэтому заказы хранятся в Postgres.

## Шаги
1. Render → Account Settings → Git Deployment Credentials → подключить GitHub и дать доступ только к репозиторию `mk-family-bot`.
2. New → Blueprint → выбрать репозиторий, ветка `main`. Render сам найдёт `render.yaml`.
3. Render спросит шесть значений. Их нужно скопировать из локального `.env`, строка в строку, без кавычек и пробелов:
   `LLM_API_KEY`, `WHATSAPP_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `DASHBOARD_PASSWORD`.
   `DATABASE_URL` Render подставит сам.
4. Проверить, что у сервиса и базы стоит план Free, и нажать Apply (в части версий кнопка называется Deploy Blueprint).
5. Дождаться статуса Live и скопировать адрес вида `https://mk-family-bot-xxxx.onrender.com`.

## Проверка
```
python -m tests.smoke https://АДРЕС
```
Скрипт будит сервис, оформляет один тестовый заказ и печатает переписку. `/health` показывает, подключены ли модель и WhatsApp.

## WhatsApp
Meta for Developers → приложение → WhatsApp → Configuration:
1. Callback URL: `https://АДРЕС/webhook/whatsapp`, Verify token: значение `WHATSAPP_VERIFY_TOKEN` из `.env`. Сервис в этот момент не должен спать: сначала открыть `/health`.
2. Подписаться на поле `messages`.
3. Подписать приложение на аккаунт WhatsApp Business (`subscribed_apps`).
4. С тестового номера можно писать только тем, кто добавлен в список получателей (API Setup → To).

## WhatsApp через Twilio Sandbox
Запасной путь, если аккаунт Meta ограничен. Это песочница Twilio, а не Cloud API: общий номер `+1 415 523 8886`.

1. Зарегистрироваться на twilio.com и открыть Messaging → Try it out → Send a WhatsApp message.
2. С телефона отправить на номер песочницы `join <код из консоли>`. Писать боту могут только те, кто это сделал. Подписка действует 3 дня, потом `join` повторить.
3. В Render → сервис → Environment добавить `TWILIO_ACCOUNT_SID` и `TWILIO_AUTH_TOKEN` (Account Info в консоли Twilio). Уже созданный Blueprint сам их не спросит.
4. В настройках песочницы, поле «When a message comes in»: `https://АДРЕС/webhook/twilio`, метод POST.

Ограничения: одно сообщение в 3 секунды, в пробном аккаунте около 100 сообщений WhatsApp, кнопок нет (только текст).

## Обновления
Новый коммит в `main` выкатывается, когда прошли проверки GitHub. Перед показом автообновление лучше выключить: Settings → Auto-Deploy → Off.
Откат: Events → нужная версия → Rollback.
