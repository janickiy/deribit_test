from collections.abc import AsyncIterator
from decimal import Decimal

import pytest
from httpx import ASGITransport, AsyncClient

from deribit_service.api import create_app
from deribit_service.domain import IndexPrice, Ticker

pytestmark = pytest.mark.anyio


class InMemoryPriceReader:
    def __init__(self, *prices: IndexPrice) -> None:
        """Подготавливает тестовые цены в порядке от новых к старым."""
        self._prices = sorted(prices, key=lambda price: price.timestamp, reverse=True)

    def history(
        self, ticker: Ticker, *, start: int | None = None, end: int | None = None
    ) -> list[IndexPrice]:
        """Возвращает цены тикера с учётом заданных границ времени."""
        return [
            price
            for price in self._prices
            if price.ticker == ticker
            and (start is None or price.timestamp >= start)
            and (end is None or price.timestamp < end)
        ]

    def latest(self, ticker: Ticker) -> IndexPrice | None:
        """Возвращает самое свежее наблюдение по тикеру, если оно есть."""
        return next((price for price in self._prices if price.ticker == ticker), None)


@pytest.fixture
def anyio_backend() -> str:
    """Выбирает asyncio для асинхронных тестов API."""
    return "asyncio"


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    """Создаёт HTTP-клиент с наблюдениями по двум тикерам на границах суток."""
    reader = InMemoryPriceReader(
        IndexPrice(Ticker.BTC_USD, Decimal("93400.11"), 1735689599),
        IndexPrice(Ticker.BTC_USD, Decimal("93401.22"), 1735689600),
        IndexPrice(Ticker.BTC_USD, Decimal("93402.33"), 1735775999),
        IndexPrice(Ticker.BTC_USD, Decimal("93403.00000000001"), 1735776000),
        IndexPrice(Ticker.ETH_USD, Decimal("3321.56"), 1735776000),
    )
    transport = ASGITransport(app=create_app(repository=reader))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


@pytest.fixture
async def empty_client() -> AsyncIterator[AsyncClient]:
    """Создаёт HTTP-клиент для API с пустым хранилищем."""
    transport = ASGITransport(app=create_app(repository=InMemoryPriceReader()))
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def test_get_all_prices_for_one_ticker(client: AsyncClient) -> None:
    """Проверяет полную историю тикера, порядок и точность цен в ответе."""
    response = await client.get("/prices", params={"ticker": "btc_usd"})

    assert response.status_code == 200
    assert response.json() == [
        {"ticker": "btc_usd", "price": "93403.00000000001", "timestamp": 1735776000},
        {"ticker": "btc_usd", "price": "93402.33", "timestamp": 1735775999},
        {"ticker": "btc_usd", "price": "93401.22", "timestamp": 1735689600},
        {"ticker": "btc_usd", "price": "93400.11", "timestamp": 1735689599},
    ]


async def test_get_latest_price(client: AsyncClient) -> None:
    """Проверяет ответ с последней ценой запрошенного тикера."""
    response = await client.get("/prices/latest", params={"ticker": "eth_usd"})

    assert response.status_code == 200
    assert response.json() == {
        "ticker": "eth_usd",
        "price": "3321.56",
        "timestamp": 1735776000,
    }


async def test_filter_prices_by_utc_date(client: AsyncClient) -> None:
    """Проверяет включение начала суток UTC и исключение начала следующего дня."""
    response = await client.get(
        "/prices/by-date", params={"ticker": "btc_usd", "date": "2025-01-01"}
    )

    assert response.status_code == 200
    assert response.json() == [
        {"ticker": "btc_usd", "price": "93402.33", "timestamp": 1735775999},
        {"ticker": "btc_usd", "price": "93401.22", "timestamp": 1735689600},
    ]


async def test_latest_price_returns_404_when_missing(empty_client: AsyncClient) -> None:
    """Проверяет ответ 404, пока цена для тикера отсутствует."""
    response = await empty_client.get("/prices/latest", params={"ticker": "eth_usd"})

    assert response.status_code == 404


@pytest.mark.parametrize(
    ("path", "params"),
    [("/prices", {}), ("/prices/by-date", {"date": "9999-12-31"})],
)
async def test_history_returns_empty_list_when_missing(
    empty_client: AsyncClient, path: str, params: dict[str, str]
) -> None:
    """Проверяет пустой список в истории без наблюдений."""
    response = await empty_client.get(path, params={"ticker": "eth_usd", **params})

    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.parametrize("path", ["/prices", "/prices/latest", "/prices/by-date"])
@pytest.mark.parametrize("ticker", [None, "sol_usd"])
async def test_all_routes_require_a_supported_ticker(
    client: AsyncClient, path: str, ticker: str | None
) -> None:
    """Проверяет, что каждый метод требует поддерживаемый тикер."""
    params = {"date": "2025-01-01"}
    if ticker is not None:
        params["ticker"] = ticker

    response = await client.get(path, params=params)

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [
        ["query", "ticker"]
    ]


@pytest.mark.parametrize("date", [None, "2025-02-29", "2025-1-1", "1735689600"])
async def test_date_filter_requires_a_valid_iso_date(
    client: AsyncClient, date: str | None
) -> None:
    """Проверяет обязательность и календарный формат параметра date."""
    params = {"ticker": "btc_usd"}
    if date is not None:
        params["date"] = date

    response = await client.get("/prices/by-date", params=params)

    assert response.status_code == 422
    assert [error["loc"] for error in response.json()["detail"]] == [["query", "date"]]
