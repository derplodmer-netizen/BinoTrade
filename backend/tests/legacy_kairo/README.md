# Тесты Binodex из KAIRO VISION PRODUCTION (справочно)

Оригинальные тесты интеграции Binodex (204 теста в отчёте Kairo) сохранены без изменений. Они импортируют
модули по старой структуре Kairo (`app.db`, `app.services.engine`, `app.services.broker_accounts`, SQLite) и
стратегию с мартингейлом, которой в BinoTrade нет, поэтому **из pytest исключены** (см. `tests/conftest.py`).

Что из них уже перенесено в BinoTrade:
- фейковый сервер Binodex — `tests/binodex_fake.py` (без изменений);
- разбор типов и фикстура живого API — `tests/test_signals_and_binodex.py`;
- шифрование и ротация ключей — там же;
- правила журнала, сверки, неизвестного состояния, DEMO/REAL — переписаны под новый движок в `tests/test_engine.py`.

Что нужно адаптировать при первом запуске с установленными зависимостями: проверки `BrokerAccountService`
(вход по коду, refresh, relink) и `BinoDexBroker` (журнал, потерянные ответы, account mismatch) против
PostgreSQL BinoTrade. Логика этих модулей перенесена почти без изменений, поэтому тесты переносятся заменой
импортов и фикстуры базы.
