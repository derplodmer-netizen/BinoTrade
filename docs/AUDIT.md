# Аудит KAIRO VISION PRODUCTION → BinoTrade

Дата аудита: 30.11.2026. Аудит сделан по коду архива `KAIRO_VISION_PRODUCTION.zip` (124 файла, около 11 тыс. строк Python/JS).

## 1. Архитектура исходного проекта

Модульный монолит на FastAPI + aiogram 3 + SQLAlchemy 2 (async). Mini App написан на чистом JS (`webapp/app.js`, 2,2 тыс. строк), без сборки.
Хранение: SQLite по умолчанию, PostgreSQL как опция. Миграции самописные (`app/migrations.py`), Alembic нет.
Торговый движок `app/services/engine.py` работает в процессе API, торгует сериями с мартингейлом ("колени", множитель от ×2.15) и стратегиями FOCUS…DIAMOND.

## 2. Binodex: реально используемые методы API

Все пути взяты из официального `broker-web` (коммит `b571ff8`), это указано в docstring `client.py`. Публичные эндпоинты проверены на живом API 03.11.2026 (фикстура `tests/fixtures/binodex_live_2026-11-03.json`).

| Метод | Путь | Токен | Проверен на живом API |
|---|---|---|---|
| Отправка OTP | `POST /broker/user-auth/email/send-code` | client_id/secret | нет (нужна почта владельца) |
| Вход по OTP (регистрация нового email с `partner_code`) | `POST /broker/user-auth/email/login` | client_id/secret | нет |
| Обновление токена | `POST /broker/user-auth/refresh` | refresh_token | нет |
| Профиль и балансы DEMO/REAL, `min_trade_amount` | `GET /broker/user` | Bearer | нет |
| Каталог бинарных пар (OTC и рыночные) | `GET /broker/pairs/binary` | нет | **да**: 137 пар, 115 OTC |
| Свечи (`5s`, `1m`; массив `[t_ms,o,h,l,c]`, `start_time` обязателен) | `GET /broker/chart` | нет | **да** |
| Открытие сделки `{asset_id, amount, action: up/down, duration (сек), is_demo}` | `POST /broker/user/trades` | Bearer | только 401 без токена (эндпоинт существует) |
| История сделок `status=open/closed, is_demo, limit, offset` | `GET /broker/user/trades` | Bearer | только 401 без токена |
| Сводка депозитов (lifetime `deposits.count`) | `GET /broker/user/payments/summary` | Bearer | нет |
| Сессия платёжного виджета | `POST /broker/widget-sessions` | Bearer | только 401 без токена |
| Пополнение DEMO до 10 000 | `POST /broker/user/demo/topup` | Bearer | нет |

**Чего в API нет** (по коду broker-web и TEST_REPORT): досрочного закрытия сделки, webhook'ов (результат получается опросом истории), отзыва токена при выходе, серверного потока тиков (Socket.IO работает только в браузере), подтверждённой поддержки `Idempotency-Key` на эндпоинте сделок.

## 3. Механизмы, которые переносятся

| Компонент | Файл | Что делает | Решение |
|---|---|---|---|
| HTTP-клиент | `brokers/binodex/client.py` | все методы выше, разбор ошибок, ни токенов, ни тел запросов в логах | перенесён **без изменений** |
| Типы ответов | `brokers/binodex/types.py` | строгий разбор полей, `BinaryPair.allows_expiry` (минимум 15 с) | перенесён **без изменений** |
| Ошибки | `brokers/binodex/errors.py` | 401 ≠ 403, `trading_not_enabled` (403 `{field: trading}`) | перенесён **без изменений** |
| Шифрование токенов | `brokers/binodex/crypto.py` | Fernet/MultiFernet, ротация ключей | перенесён **без изменений** |
| Брокер | `brokers/binodex/broker.py` | журнал заявок **до** отправки, сверка с историей при потерянном ответе, одна заявка в полёте на пользователя, kill switch при несовпадении счёта DEMO/REAL | перенесён; изменены только импорты БД и добавлен параметр экспирации/рыночных пар |
| Маркет-данные | `brokers/binodex/market.py` | каталог по `asset_id`, опрос свечей 5s, свежесть по монотонным часам | перенесён; каталог теперь хранит и рыночные пары (торговля ими — за флагом) |
| Защита REAL | `brokers/binodex/real_guard.py` | серверный выключатель, принятие условий, лимит ставки, дневной лимит убытка | перенесён; проверка серии мартингейла заменена проверкой фиксированной ставки × число сделок |
| Аккаунты | `services/broker_accounts.py` | OTP-вход, проверка токена через `/broker/user`, хранение только в зашифрованном виде, refresh с блокировкой, `relink_required` | перенесён в `brokers/binodex/accounts.py`, изменены только импорты |
| initData | `api/auth.py` | HMAC-проверка подписи Telegram, TTL | перенесён в `core/telegram_auth.py`, добавлена защита от будущего `auth_date` |
| Фейковый Binodex для тестов | `tests/binodex_fake.py` | повторяет пути и ответы broker-web | перенесён без изменений |

## 4. Что меняется и почему

1. **Мартингейл.** Движок Kairo по умолчанию удваивает ставку после проигрыша (колени, множитель ≥ 2.15). Новое ТЗ запрещает мартингейл по умолчанию. Движок BinoTrade написан заново: фиксированная ставка, лимиты сессии и дня, RiskManager перед каждой сделкой. Мартингейл не реализован совсем.
2. **Экспирация.** Kairo торговал 10→15 с. BinoTrade: 60/120/180/300 с. Все 115 OTC-пар живого каталога допускают 15–3600 с, рыночные — 60–3600 с, значит все четыре значения поддерживаются. Проверка остаётся на уровне пары (`allows_expiry`), сделка с неподходящей экспирацией не отправляется.
3. **Рыночные (Official) пары.** Kairo торговал только OTC. Каталог BinoTrade показывает обе группы. Сигналы строятся по обеим. **Открытие сделок на рыночных парах выключено по умолчанию** (`BINODEX_ALLOW_MARKET_PAIRS=false`): через Broker API это не проверялось.
4. **Деньги.** В Kairo — целые центы (это не float, они точны). В новых таблицах BinoTrade — `Numeric(18,2)` и `Decimal`. Журнал заявок Binodex сохраняет центы, как в оригинале, перевод на границе адаптера.
5. **Миграции.** Самописные миграции заменены Alembic, база только PostgreSQL в production.
6. **Админ.** В Kairo один `ADMIN_TELEGRAM_ID`. В BinoTrade `OWNER_TELEGRAM_ID` + роли ADMIN/SUPPORT в БД. Для совместимости `ADMIN_TELEGRAM_ID` читается как запасное имя.
7. **Frontend.** Чистый JS заменён React/TS/Vite/Tailwind. Встроенный платёжный виджет (`vendor/binodex-pay.js`, официальный pay-sdk) перенесён в `frontend/public/vendor/`.

## 5. Функции по ТЗ: поддерживается ли Binodex

| Функция ТЗ | Статус |
|---|---|
| OPTIONS: каталог, выплаты, OTC/Official, крипто-пары (тип `cryptocurrency`) | поддерживается API |
| OPTIONS: Signal Mode | реализуется на свечах Binodex |
| OPTIONS: Auto Trade DEMO | поддерживается API (нужно разрешение на торговлю от Binodex: иначе 403 `{field: trading}`) |
| OPTIONS: Auto Trade REAL | поддерживается API, выключено по умолчанию, тройная защита |
| FUTURES: исполнение, SL/TP, размер позиции | **API Binodex не поддерживает** (только бинарные опционы). Реализованы сигналы по базовым котировкам (индексы, крипто) и интерфейс адаптера |
| FOREX: исполнение, SL/TP | **API Binodex не поддерживает**. Реализованы сигналы по рыночным валютным парам Binodex и интерфейс адаптера |
| Бонус за депозит | частично: `payments/summary` даёт только **количество** завершённых депозитов, без суммы. Бонус выдаётся за каждый новый подтверждённый депозит по счётчику, один раз на номер депозита |
| Партнёрская привязка | `is_partner_client` приходит в профиле при входе; обязательность включается `BINODEX_REQUIRE_PARTNER_CLIENT` |
| `app/brokers/binodex/partner_api.py` | **в архиве нет**. Партнёрского API, кроме `partner_code` при входе и `is_partner_client`, в коде нет |

## 6. ENV

**Существующие и сохранённые без переименования:** `BOT_TOKEN`, `WEBAPP_URL`, `SUPPORT_USERNAME`, `DEBUG`, `LOG_LEVEL`, `DATABASE_URL`, `INIT_DATA_TTL_SEC`, `DEV_USER_ID`, `WELCOME_TOKENS`, `REFERRAL_TOKENS`, `MAX_STAKE`, `MIN_STAKE`, `BINODEX_CLIENT_ID`, `BINODEX_CLIENT_SECRET`, `BINODEX_API_URL`, `BINODEX_TOKEN_KEY`, `BINODEX_PLATFORM_URL`, `BINODEX_PARTNER_CODE`, `BINODEX_MODE`, `BINODEX_REAL_TRADING`, `BINODEX_REAL_USERS`, `BINODEX_REAL_MAX_STAKE`, `BINODEX_REAL_DAILY_LOSS`, `BINODEX_EXPIRY_SEC`, `BINODEX_MIN_PAYOUT`, `BINODEX_PAIRS_REFRESH_SEC`, `BINODEX_WATCHLIST_SIZE`, `BINODEX_POLL_SEC`.

**Переименованы с совместимостью:** `ADMIN_TELEGRAM_ID` → `OWNER_TELEGRAM_ID` (старое имя читается, если новое пустое); `BRAND_NAME` → `APP_NAME` (то же); `MIN_PAYOUT` → `MIN_ASSET_PAYOUT` (то же).

**Убраны, потому что функциональность исключена:** `MIN_MULTIPLIER`, `MAX_MULTIPLIER`, `DEFAULT_MULTIPLIER`, `MAX_KNEES` (мартингейл), `MARKET_PROVIDER`, `DERIV_APP_ID`, `KAIRO_DEMO_ACCOUNT`, `DEMO_START_BALANCE` (встроенный демо-счёт на котировках Deriv заменён MockBrokerAdapter), `DOMAIN` (HTTPS даёт Railway), `BINODEX_WS_URL` (в Kairo помечен «не используется»), `CHANNEL_URL`, `REGISTER_URL`, `TRADE_EXPIRY_SEC`.

**Новые, технически необходимые:** `OWNER_TELEGRAM_ID`, `WEBHOOK_URL`, `WEBHOOK_SECRET`, `ADMIN_BOT_TOKEN` (опционально), `REDIS_URL` (опционально), `JWT_SECRET`, `APP_ENCRYPTION_KEY`, `RATE_LIMIT`, `MOCK_MODE`, `AUTO_TRADING_ENABLED`, `REAL_TRADING_ENABLED`, `SIGNAL_MODE_ENABLED`, `MIN_ASSET_PAYOUT`, `DEFAULT_EXPIRY`, `MAX_SESSION_LOSS`, `MAX_DAILY_LOSS`, `MAX_TRADES_PER_SESSION`, `MAX_SESSION_DURATION`, `SIGNAL_DECISION_WINDOW`, `SIGNAL_TOKEN_COST`, `AUTO_TRADE_TOKEN_COST`, `DEPOSIT_BONUS_TOKENS`, `BINODEX_REQUIRE_PARTNER_CLIENT`, `BINODEX_ALLOW_MARKET_PAIRS`, `CORS_ORIGINS`.

Подробно: `ENV_VARIABLES.md`.

## 7. Что требует проверки на живом аккаунте

Наследуется из TEST_REPORT Kairo (пункты F, G, G2 там не выполнялись) — тестовый отчёт не доказательство работы API:

- вход по OTP, формат `login`, `expires_in`, ротация refresh-токена;
- формат `GET /broker/user/trades`: единицы времени, `source`, `broker_client_id`, знак `profit`;
- выдано ли разрешение на торговлю через API (без него 403 `{field: trading}`);
- приём экспираций 60–300 с на OTC и рыночных парах;
- `payments/summary` на проде;
- открытие сделок на рыночных (не OTC) парах.

## 8. План интеграции

1. Перенести `client/types/errors/crypto` как есть, `broker/market/real_guard/accounts` с минимальной адаптацией импортов.
2. Обернуть `BinoDexBroker` в общий интерфейс `BrokerAdapter`; рядом `MockBrokerAdapter` для MOCK_MODE.
3. Новый `TradingEngine` поверх `BrokerAdapter` + `RiskManager`; журнал и сверка Binodex остаются внутри адаптера (вторая линия защиты от дублей), движок добавляет свои ключи идемпотентности.
4. Перенести фейковый Binodex и тесты; переписать тесты движка под новую логику без мартингейла.

## 9. Уточнения по официальной документации Broker API (получена 30.11.2026)

Источник: `binopartner.com/ru/admin/broker-api-docs` (копия прислана владельцем). Что меняет в плане:

| Факт из документации | Что было в Kairo | Решение в BinoTrade |
|---|---|---|
| **Refresh-токен одноразовый; повторное использование старого считается кражей и отзывает всю цепочку сессии.** Access живёт 7 дней, refresh 90 дней | Блокировка обновления — `asyncio.Lock` **внутри одного процесса** | В BinoTrade API и worker — разные процессы. Два одновременных refresh одним токеном отозвали бы сессию пользователя. Обновление переведено на блокировку строки в PostgreSQL (`SELECT … FOR UPDATE`): второй процесс ждёт и берёт уже новый токен |
| Вход через OAuth 2.0 (authorization code): `binodex.app/oauth/authorize` → `POST /v1/broker/oauth/token` | Не реализован, только email-OTP | Добавлен второй способ привязки. Mini App открывает страницу Binodex во внешнем браузере, `state` подписан и привязан к пользователю, callback на backend меняет код на токены. OTP остаётся основным: он работает внутри Telegram без перехода |
| **iframe-виджет оплаты отключается 1 января 2027** | Используется iframe `mount()` из pay-sdk 0.3.0 | Mini App использует `@binopartner/pay-sdk/elements` (React) c `fallback="iframe"`. Сессия запрашивается через `createSession`, чтобы передать авторизацию BinoTrade. Старый `binodex-pay.js` оставлен только как запасной путь до 01.01.2027 |
| `GET /v1/broker/user/payments/:payment_id` → `{id, type, status, sum, timestamp}`; событие `deposit.credited` можно подделать | Бонус по депозиту не реализован, был только счётчик `payments/summary` | Бонус за депозит: событие из SDK только сообщает серверу payment_id, сервер сам читает платёж у Binodex, начисляет токены только за `type=deposit, status=completed`, один раз на payment_id (уникальный ключ в ledger). Счётчик `payments/summary` — запасной путь |
| Раздел открывается индивидуально (до выдачи — 403), торговля включается отдельно | Обрабатывалось 403 `{field: trading}` | Без изменений: статус «торговля не включена Binodex» показывается в админке и пользователю |
| Лимит запросов по IP; исходящие IP можно внести в «IP без лимитов». Лимит сделок на пользователя **10 за 5 с и 100 за 60 с**, не снимается никогда | Не учитывалось | RiskManager: минимальный интервал между сделками пользователя 10 с, что ниже лимита Binodex. В инструкции Railway добавлен пункт про статические исходящие IP |
| Время везде в ms epoch, суммы в USD | `ts_seconds()` принимал и секунды, и мс | Без изменений, разбор уже покрывает оба варианта |
| Ошибки пополнения демо: `details.code` (`DEMO_BALANCE_LIMIT_EXCEEDED`, `DEMO_TOPUP_COOLDOWN` + `retry_after`, `DEMO_TOPUP_DISABLED`) | Обрабатывалось по коду | Без изменений; кнопка показывается только при `demo.total <= 10` |
| CSP: `frame-src binodex.app binrus.org *.onramper.com`, `connect-src api.binodex.app api.binrus.org` | — | Заголовки CSP фронтенда настроены по этому списку |
| PnL-карточки, снимки графика, ссылки на пополнение — в **Partner API**, отдельная документация | — | Не реализуется, пока нет документации Partner API |

Эндпоинтов каталога, свечей и сделок в присланном документе нет: их контракт по-прежнему взят из официального broker-web и проверен на живом API только для публичной части.

## 10. Partner API (документация получена 30.11.2026)

Источник: `binopartner.com/ru/admin/api-docs`. Базовый адрес `https://api.binopartner.com/v1`, ключ партнёра `Authorization: Bearer <key>`, **только чтение**, 300 запросов в минуту с IP. Сумм денег не отдаёт (кроме баланса трейдера и PnL-карточки).

| Возможность | Как используется в BinoTrade |
|---|---|
| `GET /partner-api/stats/overall`, `/stats/today` | Админка: блок «Партнёрская статистика» (клики, регистрации, FTD, депозиты) |
| `GET /partner-api/stats/trader/{id}` (404 `USER_NOT_FOUND`, если трейдер не ваш) | Серверная проверка, что привязанный аккаунт закреплён за партнёром (дополняет `is_partner_client` из входа). Счётчик депозитов для запасной проверки бонуса |
| `GET /partner-api/trader/{id}/positions` — бинарные **и фьючерсные** позиции | Админка/поддержка: просмотр открытых позиций пользователя. **Важно:** на платформе Binodex фьючерсы и форекс есть, но Partner API только читает, а в Broker API открытие таких позиций не описано. Исполнение фьючерсов и форекса по-прежнему не реализуется — нужен ответ Binodex, есть ли для этого API |
| PnL-карточка `GET /partner-api/pnl-card/binary/{trade_id}` (нужны включённые «денежные» данные, иначе 403 `API_MONEY_DISABLED`; 20 карточек в минуту) | Отчёт о сессии в боте: по кнопке «Карточка сделки» бот скачивает картинку на сервере и отправляет её пользователю. Ключ не попадает в браузер. Включается, только если задан `BINODEX_PARTNER_API_KEY` |
| Снимки графика `https://binodex.app/og/<pair>?key=…` (200 в минуту на ключ) | Картинка графика в Telegram-сообщении с сигналом. Скачивается сервером: ключ в адресе, публиковать нельзя |
| Ссылка на пополнение `?deposit=crypto/card` и ссылка на сделку `?pair=EUR_USD-OTC&expiry=60&amount=50&account=demo` поверх реферальной ссылки из `/partner-api/ref` | Signal Mode: кнопка «Открыть в Binodex» с уже настроенной сделкой. Это ручное исполнение самим пользователем на платформе. Работает, даже если торговля через Broker API ещё не включена |
| Ошибки `{code, message, reason}`, ответ `{code, message, data}` | Отдельный клиент `app/brokers/binodex/partner_api.py`, в ТЗ этот файл ожидался — теперь он появится, на основе документации |

Новые ENV: `BINODEX_PARTNER_API_KEY` (секрет, опционально), `BINODEX_PARTNER_API_URL` (по умолчанию `https://api.binopartner.com/v1`).
