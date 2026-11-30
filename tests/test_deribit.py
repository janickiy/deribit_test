import asyncio
from collections.abc import Awaitable, Callable
from decimal import Decimal
from time import time

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from deribit_service.deribit import DeribitClient, DeribitError, DeribitUnavailable
from deribit_service.domain import IndexPrice, Ticker


async def fetch_from(
    handler: Callable[[web.Request], Awaitable[web.Response]],
    ticker: Ticker = Ticker.BTC_USD,
    *,
    timeout: float = 2.0,
) -> IndexPrice:
    """Запускает локальный сервер и запрашивает у него цену через клиент Deribit.

    Аргументы

    - `handler` — асинхронный обработчик запроса цены на тестовом сервере.
    - `ticker` — тикер индекса, цену которого запрашивает клиент.
    - `timeout` — предельная длительность запроса в секундах.
    """
    app = web.Application()
    app.router.add_get("/api/v2/public/get_index_price", handler)
    async with TestServer(app) as server:
        client = DeribitClient(str(server.make_url("/")), timeout)
        return await client.fetch(ticker)


def test_fetch_reads_index_price_without_float_rounding():
    """Проверяет, что клиент читает индексную цену без округления.

    Сверяет тикер и проверяет, что время наблюдения попадает в интервал запроса.
    """

    async def handler(request: web.Request) -> web.Response:
        """Отдаёт точную цену индекса ETH/USD и отдельную расчётную цену.

        Аргументы

        - `request` — запрос aiohttp. При отличном от `eth_usd` значении `index_name`
          ответ имеет код `400`.
        """
        if request.query.get("index_name") != "eth_usd":
            return web.Response(status=400)
        return web.Response(
            text='{"jsonrpc":"2.0","result":{"index_price":2050.123456789012345678,'
            '"estimated_delivery_price":2052.28},"usOut":1000000,"testnet":false}',
            content_type="application/json",
        )

    start = int(time())
    quote = asyncio.run(fetch_from(handler, Ticker.ETH_USD))

    assert quote.ticker is Ticker.ETH_USD
    assert quote.price == Decimal("2050.123456789012345678")
    assert start <= quote.timestamp <= int(time())


@pytest.mark.parametrize("status", [429, 503])
def test_fetch_reports_transient_http_errors(status: int):
    """Проверяет, что клиент распознаёт выбранную ошибку HTTP как временную.

    Аргументы

    - `status` — код `429` или `503`, который возвращает тестовый сервер.
    """

    async def handler(request: web.Request) -> web.Response:
        """Возвращает заданный код ошибки HTTP.

        Аргументы

        - `request` — запрос aiohttp, на который обработчик отвечает фиксированным
          кодом.
        """
        return web.Response(status=status)

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler))


def test_fetch_reports_timeout():
    """Проверяет временный сбой, когда сервер отвечает позже таймаута клиента."""

    async def handler(request: web.Request) -> web.Response:
        """Задерживает корректный ответ до истечения таймаута клиента.

        Аргументы

        - `request` — запрос aiohttp, на который обработчик отдаёт фиксированный ответ с
          задержкой.
        """
        await asyncio.sleep(0.05)
        return web.json_response({"jsonrpc": "2.0", "result": {"index_price": 10}})

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler, timeout=0.01))


@pytest.mark.parametrize("code", [10028, 10040, 10066, 11051])
def test_fetch_reports_transient_json_rpc_errors(code: int):
    """Проверяет, что клиент распознаёт выбранную ошибку JSON-RPC как временную.

    Аргументы

    - `code` — код временной ошибки Deribit, который передаёт тестовый сервер.
    """

    async def handler(request: web.Request) -> web.Response:
        """Возвращает ошибку JSON-RPC с заданным кодом.

        Аргументы

        - `request` — запрос aiohttp, на который обработчик отдаёт фиксированную ошибку
          JSON-RPC.
        """
        return web.json_response(
            {"jsonrpc": "2.0", "error": {"code": code, "message": "upstream error"}}
        )

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler))


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, "{}"),
        (200, "not JSON"),
        (200, '{"jsonrpc":"2.0","error":{"code":11050,"message":"bad_request"}}'),
        (200, '{"jsonrpc":"2.0","result":{"estimated_delivery_price":100}}'),
        (200, '{"jsonrpc":"2.0","result":{"index_price":true}}'),
        (200, '{"jsonrpc":"2.0","result":{"index_price":"100"}}'),
        (200, '{"jsonrpc":"2.0","result":{"index_price":-1}}'),
    ],
)
def test_fetch_rejects_unusable_responses(status: int, body: str):
    """Проверяет, что клиент считает непригодные ответы ошибками без повтора.

    Аргументы

    - `status` — HTTP-код ответа тестового сервера.
    - `body` — текст ответа, который сервер отдаёт для проверки разбора и валидации.
    """

    async def handler(request: web.Request) -> web.Response:
        """Отдаёт заданное тело ответа и код HTTP.

        Аргументы

        - `request` — запрос aiohttp, на который обработчик отдаёт фиксированное тело и
          код.
        """
        return web.Response(status=status, text=body, content_type="application/json")

    with pytest.raises(DeribitError) as error:
        asyncio.run(fetch_from(handler))
    assert not isinstance(error.value, DeribitUnavailable)
