# Развёртывание BinoTrade на Railway

## Простой вариант: один сервис (рекомендуется)
Backend сам отдаёт Mini App, всё на одном домене.
1. Сервис из репозитория → Settings → **Root Directory: пусто** (корень репозитория). Railway возьмёт корневые `Dockerfile` и `railway.json`.
2. Variables: `WEBAPP_URL=https://<домен сервиса>/` и `WEBHOOK_URL=https://<домен сервиса>` (один и тот же домен), `WEBHOOK_SECRET` обязателен.
3. @BotFather → Configure Mini App → URL = `WEBAPP_URL`.
Отдельный сервис `web` и `API_ORIGIN` в этом варианте не нужны. Ниже описан вариант с двумя сервисами.


Минимальная схема — **3 сервиса**: PostgreSQL, `api` (backend + исполнитель сделок + бот), `web` (Mini App).
Redis и отдельный `worker` — по желанию.

## 1. Проект
1. railway.com → New Project → **Deploy from GitHub repo** (загрузите папку `BinoTrade` в свой приватный репозиторий).
2. Сервис из репозитория назовите `api`, в Settings → **Root Directory** укажите `backend`. Railway возьмёт `backend/railway.json` и `Dockerfile`.

## 2. PostgreSQL
New → Database → **PostgreSQL**. В Variables сервиса `api` добавьте `DATABASE_URL=${{Postgres.DATABASE_URL}}`.
Формат `postgres://` преобразуется в `postgresql+asyncpg://` автоматически.

## 3. Redis (необязательно)
New → Database → Redis → в `api`: `REDIS_URL=${{Redis.REDIS_URL}}`. Нужен, только если `api` масштабируется на несколько реплик (общие rate limits).

## 4. Переменные `api`
Скопируйте `.env.example` в Variables (Raw Editor) и заполните. Обязательно:
- `BOT_TOKEN`, `OWNER_TELEGRAM_ID`, `WEBHOOK_SECRET` (случайная строка), `JWT_SECRET` (≥ 32 символов);
- `WEBAPP_URL` и `WEBHOOK_URL` — после шага 7, когда появятся домены;
- для Binodex: `BINODEX_CLIENT_ID`, `BINODEX_CLIENT_SECRET`, `BINODEX_TOKEN_KEY`;
- реферальный доступ: `BINODEX_REF_LINK` (ваша ссылка Binodex) и `ACCESS_REQUIRES_REFERRAL=true` (по умолчанию). Чтобы новые e-mail, зарегистрированные через вход по коду, тоже закреплялись за вами, задайте `BINODEX_PARTNER_CODE`;
- для теста без брокера: `MOCK_MODE=true`.

Генерация секретов:
```
python -c "import secrets;print(secrets.token_urlsafe(48))"                                   # JWT_SECRET, WEBHOOK_SECRET
python -c "from cryptography.fernet import Fernet;print(Fernet.generate_key().decode())"     # BINODEX_TOKEN_KEY
```
Сохраните `BINODEX_TOKEN_KEY` в менеджере паролей: без него все пользователи будут вынуждены подключать Binodex заново.

## 5. Deploy backend
Deploy запускается сам. `start.sh` выполняет `alembic upgrade head`, затем `uvicorn`. Healthcheck: `/api/v1/health/ready`.
Если сервер не стартует с `unsafe configuration: …` — в логах указано, какая переменная не так.

## 6. Deploy frontend
New → GitHub Repo (тот же) → сервис `web`, Root Directory `frontend`.
Variables: только `API_ORIGIN=https://<домен api>` — **без слеша в конце**. Mini App обращается к `/api/...` на своём домене, а nginx пересылает запросы на backend, поэтому CORS не нужен. `VITE_API_URL` оставьте пустым.
Если `API_ORIGIN` не задан, сервис `web` не запустится и напишет об этом в логах.

## 7. Домены
У каждого сервиса: Settings → Networking → **Generate Domain** (или свой домен). Затем в `api`:
`WEBAPP_URL=https://<домен web>/`, `WEBHOOK_URL=https://<домен api>` → Redeploy `api`.

## 8. Telegram webhook
Ставится автоматически при старте `api` (`setWebhook` с `WEBHOOK_SECRET`). Проверка:
`https://api.telegram.org/bot<BOT_TOKEN>/getWebhookInfo` — url должен быть `https://<api>/telegram/webhook/user`, без `last_error_message`.

## 9. Mini App
@BotFather → `/mybots` → бот → **Bot Settings → Configure Mini App → Enable Mini App** → URL = `WEBAPP_URL`.
Кнопка меню ставится автоматически. Для ссылок вида `t.me/<bot>?startapp=ref_…` Mini App должен быть включён.

Binodex (кабинет Broker API → клиент):
- **origins**: `https://<домен web>` (нужно для платёжной формы);
- **redirect_uris** (если включаете OAuth): `https://<домен api>/api/v1/broker/binodex/oauth/callback`, и то же значение в `BINODEX_OAUTH_REDIRECT_URI`;
- **IP без лимитов**: Railway по умолчанию выходит в интернет с меняющихся адресов. Лимит Binodex считается по IP, поэтому при росте пользователей включите Static Outbound IPs (Railway Pro) и внесите адрес в кабинет. Лимит сделок 10 за 5 с на пользователя не снимается никогда.

## 10. Проверка
1. `/start` в боте → приветствие. Новый пользователь видит кнопки «Регистрация в Binodex» (ваша ссылка) и «Подключить аккаунт».
1a. Подключение аккаунта, зарегистрированного **не** по ссылке, отклоняется; по ссылке — приложение открывается полностью.
2. «Открыть BinoTrade» → вход без ошибок, вкладки OPTIONS / FUTURES / FOREX / EDUCATION.
3. Профиль → подключение Binodex по коду из письма → балансы DEMO/REAL раздельно.
4. OPTIONS → «Проанализировать рынок» → сигнал или список причин, почему сигнала нет.
5. AUTO TRADE на **DEMO** с минимальной ставкой и 1–2 сделками → отчёт о сессии приходит в бот.
6. Админ-панель (кнопка роли в профиле или `/panel`) → Система: БД OK, Worker OK, каталог Binodex свежий.
7. Стартовый курс обучения: `railway run --service api python -m app.seed` (один раз).

Перед REAL: пройдите на своём аккаунте проверки из `docs/FINAL_REPORT.md` («Что проверить на живом Binodex»), затем `BINODEX_REAL_TRADING=true`, `REAL_TRADING_ENABLED=true`, `BINODEX_REAL_USERS=<ваш ID>`.

## 11. Отдельный worker (по желанию)
Если `api` нужно масштабировать: в `api` поставьте `RUN_WORKER_IN_API=false`; создайте сервис `worker` (Root `backend`, те же Variables) с `ROLE=worker` и без публичного домена. Исполнитель берёт advisory lock в PostgreSQL: даже при ошибочной настройке два процесса не будут отправлять сделки одновременно.

## Troubleshooting
| Симптом | Причина / решение |
|---|---|
| `unsafe configuration` при старте | нет `JWT_SECRET` / `BINODEX_TOKEN_KEY`, `DEV_USER_ID` вместе с `BOT_TOKEN`, `BINODEX_MODE` не `demo` |
| Бот молчит | `getWebhookInfo`: неверный `WEBHOOK_URL`, пустой `WEBHOOK_SECRET` (вебхук отвечает 403) |
| Mini App: «Авторизация Telegram не пройдена» | `BOT_TOKEN` api не совпадает с ботом, который открыл приложение; неправильные часы не влияют — проверка по подписи |
| «Сервер BinoTrade недоступен (HTTP 502/503/404)» в Mini App | сервис `api` не запущен (логи: `unsafe configuration`) или неверный `API_ORIGIN` у `web` |
| CORS-ошибки | только если задан `VITE_API_URL`: тогда `WEBAPP_URL` api должен совпадать с доменом web |
| Платёжная форма не открывается | домен web не добавлен в origins клиента Binodex; `API_ORIGIN` не задан (CSP) |
| «Торговля через API ещё не включена Binodex» | доступ к торговле выдаёт команда Binodex (403 `{field: trading}`) |
| Сессия остановлена «Брокер не подтвердил сделку» | ответ потерян; сверка идёт каждые 30 с, повторно сделка не отправляется |
| Worker «не жив» в админке | исполнитель не запущен: `RUN_WORKER_IN_API=false` без сервиса `worker`, или ошибка в логах |
