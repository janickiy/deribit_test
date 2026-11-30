# Deribit Index Prices

Сервис каждую минуту запрашивает индексы `btc_usd` и `eth_usd` на Deribit и сохраняет цену, тикер и время наблюдения в PostgreSQL. FastAPI отдаёт историю, последнюю цену и снимки за указанный день. Для публичного метода Deribit ключ API не нужен. [Документация `public/get_index_price`](https://docs.deribit.com/api-reference/market-data/public-get_index_price)

## Запуск через Docker Compose

Понадобятся Docker Engine или Docker Desktop и плагин Docker Compose. В каталоге проекта выполните:

```bash
cp .env.example .env
docker compose up --build -d
docker compose ps
```

Compose запускает два контейнера. В `app` работают FastAPI, Celery Worker, Celery Beat и локальный Redis. `db` запускает PostgreSQL 17. Приложение применяет миграции при старте после того, как PostgreSQL готов принимать подключения. В обычном режиме первая запись появится после ближайшей минутной отметки UTC, если Deribit доступен.

API слушает `127.0.0.1:8000` на хосте. Интерактивная документация открывается по адресу [Swagger UI](http://127.0.0.1:8000/docs). Измените `APP_BIND` и `APP_PORT` в `.env`, если нужен другой интерфейс или порт. `POSTGRES_PASSWORD` из примера предназначен для локального запуска. Перед развёртыванием на отдельном сервере задайте собственный пароль до первого запуска базы.

```bash
docker compose logs -f app
docker compose down
```

Котировки хранятся в именованном томе `postgres_data` и сохраняются после `docker compose down`. PostgreSQL и Redis доступны внутри развёртывания. Для доступа к PostgreSQL из командной строки можно выполнить `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'`.

## HTTP API

Все три метода требуют query-параметр `ticker` со значением `btc_usd` или `eth_usd`. Ответы со списками отсортированы по убыванию `timestamp`.

| Метод | Назначение | Дополнительные параметры |
| --- | --- | --- |
| `GET /prices` | Вся сохранённая история по тикеру | — |
| `GET /prices/latest` | Последняя сохранённая цена по тикеру | — |
| `GET /prices/by-date` | Все сохранённые цены по тикеру за день UTC | Обязательный `date` в формате `YYYY-MM-DD` |

```bash
curl 'http://127.0.0.1:8000/prices?ticker=btc_usd'
curl 'http://127.0.0.1:8000/prices/latest?ticker=eth_usd'
curl "http://127.0.0.1:8000/prices/by-date?ticker=btc_usd&date=$(date -u +%F)"
```

Пример одного наблюдения:

```json
{
  "ticker": "btc_usd",
  "price": "58321.45",
  "timestamp": 1767225600
}
```

`timestamp` — целое число секунд UNIX. `price` — десятичная строка, которую клиент может разобрать с полной точностью. Запрос за дату включает её начало в `00:00:00 UTC` и исключает начало следующего дня. Пустая история возвращает `200` и `[]`. Если последней цены ещё нет, `/prices/latest` возвращает `404`. Отсутствующий или недопустимый параметр даёт `422`.

## Запуск без Docker

Понадобятся Python 3.11 или новее, PostgreSQL 14 или новее с пустой базой и Redis. Роль PostgreSQL должна иметь права на создание таблиц и индексов при применении миграций.

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'

export DATABASE_URL='postgresql://deribit:password@127.0.0.1:5432/deribit'
export CELERY_BROKER_URL='redis://127.0.0.1:6379/0'
python -m deribit_service.migrate
```

Запустите следующие команды в трёх терминалах с той же виртуальной средой и настройками:

```bash
uvicorn deribit_service.api:create_app --factory
python -m deribit_service.worker worker --loglevel=INFO --concurrency=2
python -m deribit_service.worker beat --loglevel=INFO
```

| Переменная | Значение по умолчанию |
| --- | --- |
| `DATABASE_URL` | Стандартные настройки libpq, включая `PGHOST`, `PGDATABASE`, `PGUSER`, `PGPASSWORD` |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6379/0` |
| `DERIBIT_BASE_URL` | `https://www.deribit.com` |
| `DERIBIT_TIMEOUT_SECONDS` | `8` секунд, допускаются значения больше 0 и не больше 15 |

## Тесты

```bash
python -m pytest
python -m ruff check .
```

Юнит-тесты проверяют API, разбор ответов Deribit и настройку задач Celery. Для тестов хранилища укажите адрес тестовой базы PostgreSQL. Каждый тест создаёт и удаляет отдельную схему. Без `TEST_DATABASE_URL` тесты хранилища пропускаются.

```bash
TEST_DATABASE_URL='postgresql://deribit:password@127.0.0.1:5432/deribit_test' python -m pytest
```

## Design decisions

- **Python, FastAPI и Celery.** FastAPI описывает HTTP-контракт и валидирует query-параметры. Celery Beat публикует две независимые задачи в начале каждой минуты UTC, а Worker выполняет их. Сбой запроса одного индекса не блокирует другой. Aiohttp задаёт таймаут запросов, а Celery ограничивает повторные попытки при временных сбоях.
- **Модель наблюдения.** Клиент читает `result.index_price` и фиксирует время сразу после получения цены. PostgreSQL хранит цену в `NUMERIC`, время в `BIGINT`. Уникальный индекс на тикер и минуту наблюдения сохраняет первую записанную цену этой минуты даже при одновременных запусках или повторной доставке. Индекс `(ticker, timestamp)` поддерживает поиск последнего наблюдения и чтение диапазона. При недоступности Deribit в истории возможны пропуски, поскольку метод возвращает текущую цену.
- **Границы кода.** `domain.py` содержит тикеры и модель наблюдения, `deribit.py` реализует клиент биржи, `storage.py` отвечает за SQL и миграции. Фабрики в `api.py` и `worker.py` создают компоненты из настроек процесса. API работает через интерфейс чтения хранилища, что позволяет тестировать HTTP-контракт без PostgreSQL.
- **Два контейнера.** Supervisor управляет процессами приложения. Redis принимает соединения только внутри `app` и хранит краткоживущую очередь в памяти. Источник сохранённой истории — PostgreSQL с постоянным томом. При раздельном развёртывании API, Worker, Beat и Redis можно запускать независимо. Для каждого расписания нужна одна копия Beat.
