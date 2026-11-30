import os
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from deribit_service.domain import IndexPrice, Ticker
from deribit_service.storage import PostgresPriceRepository, apply_migrations


@pytest.fixture
def database_url() -> Iterator[str]:
    """Выдаёт параметры подключения к временной схеме и удаляет её после теста."""
    test_url = os.environ.get("TEST_DATABASE_URL")
    if not test_url:
        pytest.skip("Set TEST_DATABASE_URL to exercise PostgreSQL storage")

    schema_name = f"test_prices_{uuid4().hex}"
    schema = sql.Identifier(schema_name)
    with psycopg.connect(test_url, autocommit=True) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            yield make_conninfo(test_url, options=f"-c search_path={schema_name}")
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@pytest.fixture
def repository(database_url: str) -> PostgresPriceRepository:
    """Применяет миграции и создаёт репозиторий в тестовой схеме."""
    apply_migrations(database_url)
    return PostgresPriceRepository(database_url)


def test_history_and_latest_read_only_the_requested_ticker(
    repository: PostgresPriceRepository,
) -> None:
    """Проверяет историю и последнюю цену с учётом выбранного тикера."""
    first = IndexPrice(Ticker.BTC_USD, Decimal("62317.1234567891234567"), 60)
    next_quote = IndexPrice(Ticker.BTC_USD, Decimal("62319.25"), 120)

    assert repository.latest(Ticker.BTC_USD) is None
    repository.save(first)
    repository.save(next_quote)
    repository.save(IndexPrice(Ticker.ETH_USD, Decimal("2937.99"), 130))

    assert repository.history(Ticker.BTC_USD) == [next_quote, first]
    assert repository.latest(Ticker.BTC_USD) == next_quote


def test_history_uses_inclusive_start_and_exclusive_end(
    repository: PostgresPriceRepository,
) -> None:
    """Проверяет каждую границу диапазона времени отдельно и вместе."""
    before = IndexPrice(Ticker.BTC_USD, Decimal("62410"), 59)
    start = IndexPrice(Ticker.BTC_USD, Decimal("62420"), 60)
    end = IndexPrice(Ticker.BTC_USD, Decimal("62430"), 120)
    for quote in (before, start, end):
        repository.save(quote)

    assert repository.history(Ticker.BTC_USD, start=60, end=120) == [start]
    assert repository.history(Ticker.BTC_USD, start=60) == [end, start]
    assert repository.history(Ticker.BTC_USD, end=120) == [start, before]


def test_concurrent_writes_keep_one_observation_per_ticker_and_minute(
    repository: PostgresPriceRepository,
) -> None:
    """Проверяет, что параллельные записи сохраняют одну цену за минуту на тикер."""
    first = IndexPrice(Ticker.BTC_USD, Decimal("62430"), 90)
    second = IndexPrice(Ticker.BTC_USD, Decimal("62431"), 119)

    with ThreadPoolExecutor(max_workers=2) as executor:
        inserted = list(executor.map(repository.save, (first, second)))

    assert sorted(inserted) == [False, True]
    assert repository.history(Ticker.BTC_USD) == [first if inserted[0] else second]
    assert repository.save(IndexPrice(Ticker.ETH_USD, Decimal("2937.99"), 90))
    assert repository.save(IndexPrice(Ticker.BTC_USD, Decimal("62432"), 120))


def test_reapplying_migrations_preserves_prices(
    database_url: str, repository: PostgresPriceRepository
) -> None:
    """Проверяет сохранность наблюдений при повторном запуске миграций."""
    quote = IndexPrice(Ticker.BTC_USD, Decimal("62500"), 12)
    repository.save(quote)

    apply_migrations(database_url)

    assert repository.latest(Ticker.BTC_USD) == quote
