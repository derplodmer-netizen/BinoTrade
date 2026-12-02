# Переменные окружения BinoTrade

Образец — `.env.example`. **Секрет** — хранить как пароль: только в Railway Variables или локальном `.env`, никогда в Git.
Значения ENV — **верхние пределы**: админ-панель может сделать лимиты строже и выключить функции, но не ослабить лимиты и не включить то, что запрещено здесь.

## Совместимость с KAIRO VISION PRODUCTION

| Было в Kairo | В BinoTrade | Почему |
|---|---|---|
| `ADMIN_TELEGRAM_ID` | `OWNER_TELEGRAM_ID` (старое имя читается) | роли OWNER/ADMIN/SUPPORT |
| `BRAND_NAME` | `APP_NAME` (старое имя читается) | название в одном месте |
| `MIN_PAYOUT`, `BINODEX_MIN_PAYOUT` | `MIN_ASSET_PAYOUT` (старые имена читаются) | один порог для всех режимов |
| `BINODEX_EXPIRY_SEC`, `TRADE_EXPIRY_SEC` | `DEFAULT_EXPIRY` (+ `ALLOWED_EXPIRIES`) | экспирации 1–5 минут |
| `MIN_MULTIPLIER`, `MAX_MULTIPLIER`, `DEFAULT_MULTIPLIER`, `MAX_KNEES` | удалены | мартингейл запрещён ТЗ |
| `MARKET_PROVIDER`, `DERIV_APP_ID`, `KAIRO_DEMO_ACCOUNT`, `DEMO_START_BALANCE` | удалены | встроенный демо-счёт на котировках Deriv заменён `MOCK_MODE` |
| `DOMAIN`, `HOST`, `PORT` | удалены (`PORT` задаёт Railway) | HTTPS и порт даёт Railway |
| `BINODEX_WS_URL` | удалена | в Kairo помечена «не используется»; сервер работает по REST |
| `CHANNEL_URL`, `CHANNEL_PROMO_DELAY_SEC`, `REGISTER_URL`, `REGISTER_LABEL` | удалены | не входят в ТЗ BinoTrade |
| остальные `BINODEX_*`, `BOT_TOKEN`, `WEBAPP_URL`, `DATABASE_URL`, `DEBUG`, `LOG_LEVEL`, `SUPPORT_USERNAME`, `INIT_DATA_TTL_SEC`, `DEV_USER_ID`, `WELCOME_TOKENS`, `REFERRAL_TOKENS`, `MIN_STAKE`, `MAX_STAKE` | без изменений | — |

## Telegram

| Переменная | Обяз. | Секрет | По умолчанию | Назначение |
|---|---|---|---|---|
| `BOT_TOKEN` | да | **да** | — | Токен бота от @BotFather |
| `ADMIN_BOT_TOKEN` | нет | **да** | пусто | Отдельный админ-бот; пусто — админ-команды в основном боте |
| `OWNER_TELEGRAM_ID` | да | нет | `0` | Telegram ID владельца (единственный OWNER) |
| `WEBAPP_URL` | да | нет | — | HTTPS-адрес Mini App со слешем в конце |
| `WEBHOOK_URL` | да | нет | — | HTTPS-адрес backend; пути `/telegram/webhook/user` и `/admin` добавляются сами |
| `WEBHOOK_SECRET` | да | **да** | — | Секрет вебхука (заголовок `X-Telegram-Bot-Api-Secret-Token`); без него вебхук отвечает 403 |
| `SUPPORT_USERNAME` | нет | нет | `support` | Аккаунт поддержки без `@` |
| `INIT_DATA_TTL_SEC` | нет | нет | `86400` | Срок действия подписи initData |

## Сервер, база, безопасность

| Переменная | Обяз. | Секрет | По умолчанию | Назначение |
|---|---|---|---|---|
| `DATABASE_URL` | да | **да** | — | PostgreSQL; `postgres://` от Railway преобразуется автоматически |
| `REDIS_URL` | нет | да | пусто | Общие счётчики rate limit между репликами |
| `JWT_SECRET` | да | **да** | — | Подпись сессий API (≥ 32 символов). Без него сервер не стартует |
| `JWT_TTL_SEC` | нет | нет | `3600` | Срок сессии API |
| `APP_ENCRYPTION_KEY` | нет | **да** | пусто | Ключи Fernet для секретов; пусто — используется `BINODEX_TOKEN_KEY` |
| `RATE_LIMIT` | нет | нет | `60/minute` | Лимит запросов на пользователя и группу маршрутов |
| `CORS_ORIGINS` | нет | нет | origin `WEBAPP_URL` | Разрешённые origin через запятую |
| `DEBUG` | нет | нет | `false` | В production только `false` |
| `DEV_USER_ID` | **нет** | нет | `0` | Только локально: `DEBUG=true` и без `BOT_TOKEN`, иначе сервер не стартует |
| `LOG_LEVEL` | нет | нет | `INFO` | Уровень логов |
| `RUN_WORKER_IN_API` | нет | нет | `true` | Исполнитель сделок в процессе API (один сервис). Защищён advisory lock: два исполнителя одновременно не работают |
| `ROLE` | нет | нет | `api` | `worker` — запуск отдельного процесса-исполнителя |
| `EXPOSE_DOCS` | нет | нет | пусто | `true` — открыть `/api/docs` (OpenAPI) в production |

## Режимы и торговля (верхние пределы)

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `MOCK_MODE` | `false` | Синтетические котировки и результаты, без брокера; всё помечено MOCK. Несовместим с `REAL_TRADING_ENABLED=true` |
| `AUTO_TRADING_ENABLED` | `true` | AUTO TRADE |
| `REAL_TRADING_ENABLED` | `false` | Второй выключатель реальной торговли (нужен вместе с `BINODEX_REAL_TRADING=true`) |
| `SIGNAL_MODE_ENABLED` | `true` | Signal Mode |
| `MIN_ASSET_PAYOUT` | `80` | Минимальная выплата актива, % (ручной выбор, сканер, AUTO TRADE, сигналы) |
| `DEFAULT_EXPIRY` / `ALLOWED_EXPIRIES` | `60` / `15,30,60,120,180,240,300,900` | Экспирации в секундах; каждая ещё проверяется по паре брокера |
| `MIN_STAKE` / `MAX_STAKE` | `1` / `100` | Сумма сделки, USD |
| `MAX_SESSION_LOSS` / `MAX_DAILY_LOSS` | `100` / `200` | Лимиты убытка, USD (только подтверждённые результаты) |
| `MAX_TRADES_PER_SESSION` / `MAX_SESSION_DURATION` | `20` / `3600` | Сделок за сессию / секунд |
| `MAX_BALANCE_SHARE` | `0.05` | Максимальная доля баланса на сделку |
| `MIN_TRADE_INTERVAL_SEC` | `10` | Минимальный интервал между сделками пользователя (у Binodex: 10 сделок за 5 с) |
| `SIGNAL_DECISION_WINDOW` | `10` | Окно решения по сигналу, секунд |

## Токены

| Переменная | По умолчанию | Назначение |
|---|---|---|
| `WELCOME_TOKENS` | `60` | Стартовый бонус (один раз) |
| `REFERRAL_TOKENS` | `50` | Бонус пригласившему, когда приглашённый подключит Binodex |
| `SIGNAL_TOKEN_COST` | `1` | Принятие сигнала (возвращается, если сделка не открылась) |
| `AUTO_TRADE_TOKEN_COST` | `5` | Запуск сессии (возвращается, если не было ни одной сделки и сессию остановил не пользователь) |
| `DEPOSIT_BONUS_TOKENS` | `0` | Бонус за подтверждённый депозит (проверка `GET /broker/user/payments/:id`), `0` — выключено |

## Binodex Broker API

| Переменная | Обяз. | Секрет | По умолчанию | Назначение |
|---|---|---|---|---|
| `BINODEX_CLIENT_ID` | для Binodex | нет | — | Клиент Broker API |
| `BINODEX_CLIENT_SECRET` | для Binodex | **да** | — | Секрет клиента (показывается один раз в кабинете) |
| `BINODEX_API_URL` | нет | нет | `https://api.binodex.app/v1` | Адрес API |
| `BINODEX_PLATFORM_URL` | нет | нет | `https://binodex.app` | Платформа (OAuth, запасной iframe оплаты) |
| `BINODEX_TOKEN_KEY` | для Binodex | **да** | — | Fernet-ключ токенов пользователей; ротация `NEW,OLD`. Потеря ключа = все переподключаются |
| `BINODEX_PARTNER_CODE` | нет | нет | пусто | `partner_code` при входе по коду (закрепление новых пользователей) |
| `BINODEX_REF_LINK` | да* | нет | пусто | **Реферальная ссылка Binodex** (из кабинета или Partner API `/ref`). Пользователи регистрируются по ней; показывается в боте и в Mini App. *Обязательна при `ACCESS_REQUIRES_REFERRAL=true`, иначе сервер не стартует |
| `ACCESS_REQUIRES_REFERRAL` | нет | нет | `true` | **Доступ только по реферальной регистрации.** Приложение открывается, лишь когда подключённый аккаунт Binodex закреплён за партнёром (`is_partner_client` при входе или Partner API). Аккаунты не по ссылке не подключаются. Исключения: OWNER/ADMIN/SUPPORT и `MOCK_MODE` |
| `BINODEX_REQUIRE_PARTNER_CLIENT` | нет | нет | `false` | Устаревший выключатель того же правила для подключения; при `ACCESS_REQUIRES_REFERRAL=true` уже действует |
| `BINODEX_OAUTH_REDIRECT_URI` | нет | нет | пусто | `https://<api>/api/v1/broker/binodex/oauth/callback`; добавить в redirect_uris клиента |
| `BINODEX_MODE` | нет | нет | `demo` | Устаревший выключатель, принимается только `demo` |
| `BINODEX_REAL_TRADING` | нет | нет | `false` | Реальная торговля через API (нужен доступ к торговле от Binodex) |
| `BINODEX_REAL_USERS` | нет | нет | пусто | Telegram ID с доступом к REAL; пусто — все, кто принял условия |
| `BINODEX_REAL_MAX_STAKE` / `BINODEX_REAL_DAILY_LOSS` | нет | нет | `0` | Дополнительные лимиты REAL, USD (`0` — нет) |
| `BINODEX_PAIRS_REFRESH_SEC` / `BINODEX_WATCHLIST_SIZE` / `BINODEX_POLL_SEC` | нет | нет | `60` / `6` / `2.5` | Каталог и опрос котировок |
| `BINODEX_ALLOW_MARKET_PAIRS` | нет | нет | `false` | Торговля на рыночных (не OTC) парах; через Broker API не проверялась |

## Binodex Partner API (необязательно, только чтение)

| Переменная | Секрет | По умолчанию | Назначение |
|---|---|---|---|
| `BINODEX_PARTNER_API_KEY` | **да** | пусто | Статистика партнёра, проверка закрепления, позиции, ссылки на сделку, снимки графика |
| `BINODEX_PARTNER_API_URL` | нет | `https://api.binopartner.com/v1` | Адрес Partner API |

## Frontend (сборка Mini App)

| Переменная | Где | Назначение |
|---|---|---|
| `VITE_API_URL` | build arg фронтенда | Обычно **пусто**: запросы идут через nginx того же домена. Задавайте, только если фронтенд должен ходить на API напрямую |
| `API_ORIGIN` | runtime фронтенда, **обязательно** | Адрес backend без слеша в конце, например `https://binotrade-api.up.railway.app`. nginx пересылает на него `/api/*` |
| `VITE_DEV_AUTH` | только локально | `true` — вход без Telegram против backend с `DEBUG=true` + `DEV_USER_ID` |
