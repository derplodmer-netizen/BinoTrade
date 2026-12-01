# BinoTrade

Telegram Bot + Telegram Mini App для торговли опционами через Binodex Broker API: сигналы, AUTO TRADE с серверным риск-менеджментом, внутренние токены, обучение, статистика, админ-панель.

> Торговля связана с риском потери средств. Сигналы и автоматизация не гарантируют прибыль. REAL выключен по умолчанию.

## Структура

```
BinoTrade/
├─ backend/                      FastAPI + aiogram + SQLAlchemy 2 + Alembic (модульный монолит)
│  ├─ app/core/                  конфиг, БД, initData + JWT, логирование, правила runtime-настроек
│  ├─ app/brokers/
│  │  ├─ base.py                 контракт BrokerAdapter (+ классы ошибок Kairo)
│  │  ├─ mock.py                 MockBrokerAdapter (MOCK_MODE)
│  │  └─ binodex/                ПЕРЕНЕСЕНО из KAIRO: client, types, errors, crypto (без изменений),
│  │                             broker, market, real_guard, accounts (адаптированы) + adapter, partner_api
│  ├─ app/trading/               TradingEngine, SessionManager, ExecutionManager, OrderReconciliation,
│  │                             AssetScanner, SignalEngine, RiskManager, индикаторы
│  ├─ app/tokens/                ledger-сервис токенов
│  ├─ app/admin/                 роли и права
│  ├─ app/services/              пользователи, сигналы, сессии, обучение, рефералы, статистика, уведомления
│  ├─ app/repositories/          PostgreSQL-реализации хранилищ
│  ├─ app/api/v1/                /auth /users /broker /market /signals /trading /sessions /options /futures
│  │                             /forex /tokens /referrals /education /statistics /activity /admin /health
│  ├─ app/bot/                   пользовательский бот, админ-команды, отправка уведомлений
│  ├─ app/workers/runner.py      исполнитель сделок (advisory lock, один на систему)
│  ├─ alembic/                   миграции
│  └─ tests/                     84 теста без БД + тесты API (нужны зависимости)
├─ frontend/                     React + TypeScript + Vite + Tailwind + TanStack Query + Zustand
├─ docs/AUDIT.md                 аудит KAIRO VISION, документация Broker и Partner API
├─ docs/DEPLOYMENT_RAILWAY.md    развёртывание по шагам
├─ docs/FINAL_REPORT.md          что сделано, что проверено, ограничения
├─ ENV_VARIABLES.md · .env.example · docker-compose.yml
```

## Архитектура в двух словах

- Mini App общается только с backend. initData проверяется на сервере один раз, дальше — короткая JWT-сессия в памяти (не в localStorage).
- Сделки открывает **только исполнитель** (`workers/runner.py`), который держит advisory lock в PostgreSQL. API пишет намерения: сессия `running`, заявка по принятому сигналу `pending`.
- Каждая заявка проходит `RiskManager`, затем пишется в журнал **до** отправки брокеру. Потерянный ответ сверяется по истории брокера, повторно ничего не отправляется.
- Binodex: журнал и сверка `BinoDexBroker` из Kairo — вторая линия защиты от дублей. Engine передаёт свой `client_order_id` как ключ журнала.
- Обновление токенов Binodex защищено блокировкой строки в БД: refresh-токен одноразовый, повторное использование отзывает сессию.
- Токены: баланс меняется только вместе со строкой ledger, у каждого события уникальный ключ идемпотентности.
- Доступ только по реферальной регистрации: продуктовые маршруты API проверяют на сервере, что подключённый аккаунт Binodex закреплён за партнёром. Ссылка — `BINODEX_REF_LINK`.
- FUTURES и FOREX — интерфейс «в скором обновлении»: у Binodex нет API исполнения для этих рынков.

## Локальный запуск

```bash
cp .env.example .env            # JWT_SECRET, BOT_TOKEN, OWNER_TELEGRAM_ID…; для теста MOCK_MODE=true
docker compose up --build       # db, redis, api (:8080), web (:5173)
docker compose exec api python -m app.seed      # стартовый курс обучения
```

Без Docker:
```bash
cd backend && pip install -r requirements-dev.txt
export DATABASE_URL=postgresql+asyncpg://binotrade:binotrade@localhost:5432/binotrade
alembic upgrade head && uvicorn app.main:app --reload --port 8080
cd ../frontend && npm install && npm run dev
```

Mini App работает внутри Telegram. Для проверки в обычном браузере: backend с `DEBUG=true`, `DEV_USER_ID=<id>`, **без** `BOT_TOKEN`; frontend с `VITE_DEV_AUTH=true`. Для настоящего Telegram нужен HTTPS-туннель (например, ngrok или cloudflared) и URL в @BotFather.

Тесты:
```bash
cd backend && python -m pytest          # 84 теста без БД; tests/test_api_security.py — при установленных зависимостях
cd frontend && npm run typecheck && npm run build
```

Развёртывание: `docs/DEPLOYMENT_RAILWAY.md`.
