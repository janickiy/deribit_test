from decimal import Decimal

import pytest

from deribit_service.config import Settings
from deribit_service.deribit import DeribitClient, DeribitError, DeribitUnavailable
from deribit_service.domain import IndexPrice, Ticker
from deribit_service.storage import PostgresPriceRepository
from deribit_service.worker import create_celery


def test_beat_schedules_each_ticker_for_independent_minute_collection(monkeypatch):
    """Выполняет задачи из расписания Celery и проверяет, что для каждого тикера есть
    отдельная поминутная задача, которая сохраняет котировку.

    Аргументы

    - `monkeypatch` — фикстура pytest для временной подмены запроса к Deribit и записи в
      PostgreSQL.
    """

    async def fetch(client: DeribitClient, ticker: Ticker) -> IndexPrice:
        """Подменяет запрос к Deribit и возвращает наблюдение с фиксированной ценой и
        временем.

        Аргументы

        - `client` — экземпляр клиента Deribit, чей метод подменён.
        - `ticker` — тикер, который записывается в возвращаемое наблюдение.
        """
        return IndexPrice(ticker, Decimal("524.12"), 1_780_000_001)

    saved = []

    def save(repository: PostgresPriceRepository, quote: IndexPrice) -> bool:
        """Сохраняет наблюдение в тестовом списке и возвращает признак успешной записи.

        Аргументы

        - `repository` — экземпляр репозитория, чей метод временно подменён.
        - `quote` — наблюдение, переданное задачей Celery на сохранение.
        """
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
    """Запускает задачу со сбоем Deribit и сравнивает фактическое число обращений с
    ожидаемым.

    Аргументы

    - `monkeypatch` — фикстура pytest для подмены обращения к Deribit.
    - `error` — класс исключения, которое выбрасывается при каждой попытке получить
      цену.
    - `attempts` — ожидаемое число обращений, включая первую попытку.
    """
    tickers = []

    async def fetch(client: DeribitClient, ticker: Ticker) -> IndexPrice:
        """Записывает тикер для подсчёта попыток и выбрасывает исключение, заданное
        сценарием теста.

        Аргументы

        - `client` — экземпляр клиента Deribit, чей метод подменён.
        - `ticker` — тикер, по которому имитируется сбой запроса.
        """
        tickers.append(ticker)
        raise error("upstream error")

    monkeypatch.setattr(DeribitClient, "fetch", fetch)
    app = create_celery(Settings(celery_broker_url="memory://"))
    task = app.tasks["deribit.collect_index_price"]

    result = task.apply(args=("eth_usd",))

    assert result.failed()
    assert isinstance(result.result, error)
    assert tickers == [Ticker.ETH_USD] * attempts
