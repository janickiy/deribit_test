from decimal import Decimal

import pytest

from deribit_service.config import Settings
from deribit_service.deribit import DeribitClient, DeribitError, DeribitUnavailable
from deribit_service.domain import IndexPrice, Ticker
from deribit_service.storage import PostgresPriceRepository
from deribit_service.worker import create_celery


def test_beat_schedules_each_ticker_for_independent_minute_collection(monkeypatch):
    """Проверяет отдельное расписание и сохранение цены для каждого тикера."""

    async def fetch(client: DeribitClient, ticker: Ticker) -> IndexPrice:
        """Возвращает фиксированное наблюдение для переданного тикера."""
        return IndexPrice(ticker, Decimal("524.12"), 1_780_000_001)

    saved = []

    def save(repository: PostgresPriceRepository, quote: IndexPrice) -> bool:
        """Собирает записанные наблюдения в памяти для проверки."""
        saved.append(quote)
        return True

    monkeypatch.setattr(DeribitClient, "fetch", fetch)
    monkeypatch.setattr(PostgresPriceRepository, "save", save)
    app = create_celery(Settings(celery_broker_url="memory://"))
    entries = tuple(app.conf.beat_schedule.values())

    assert app.conf.timezone == "UTC"
    assert len(entries) == 2
    for entry in entries:
        assert entry["schedule"].minute == set(range(60))
        assert 0 < entry["options"]["expires"] < 60
        assert app.tasks[entry["task"]].apply(args=entry["args"]).successful()

    assert set(saved) == {
        IndexPrice(Ticker.BTC_USD, Decimal("524.12"), 1_780_000_001),
        IndexPrice(Ticker.ETH_USD, Decimal("524.12"), 1_780_000_001),
    }


@pytest.mark.parametrize(
    ("error", "attempts"), [(DeribitUnavailable, 3), (DeribitError, 1)]
)
def test_collection_retries_only_transient_failures(monkeypatch, error, attempts: int):
    """Проверяет число попыток сбора цены при временном и постоянном сбое."""
    tickers = []

    async def fetch(client: DeribitClient, ticker: Ticker) -> IndexPrice:
        """Запоминает попытку и воспроизводит заданную ошибку Deribit."""
        tickers.append(ticker)
        raise error("upstream error")

    monkeypatch.setattr(DeribitClient, "fetch", fetch)
    app = create_celery(Settings(celery_broker_url="memory://"))
    task = app.tasks["deribit.collect_index_price"]

    result = task.apply(args=("eth_usd",))

    assert result.failed()
    assert isinstance(result.result, error)
    assert tickers == [Ticker.ETH_USD] * attempts
