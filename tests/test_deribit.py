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
    """Запрашивает цену у локального сервера с заданным обработчиком."""
    app = web.Application()
    app.router.add_get("/api/v2/public/get_index_price", handler)
    async with TestServer(app) as server:
        client = DeribitClient(str(server.make_url("/")), timeout)
        return await client.fetch(ticker)


def test_fetch_reads_index_price_without_float_rounding():
    """Проверяет точность индексной цены, тикер и время наблюдения."""

    async def handler(request: web.Request) -> web.Response:
        """Отдаёт точную цену индекса ETH/USD и отдельную расчётную цену."""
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
    """Проверяет, что ответы 429 и 503 допускают повтор запроса."""

    async def handler(request: web.Request) -> web.Response:
        """Возвращает заданный код ошибки HTTP."""
        return web.Response(status=status)

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler))


def test_fetch_reports_timeout():
    """Проверяет, что истечение таймаута считается временным сбоем."""

    async def handler(request: web.Request) -> web.Response:
        """Задерживает корректный ответ до истечения таймаута клиента."""
        await asyncio.sleep(0.05)
        return web.json_response({"jsonrpc": "2.0", "result": {"index_price": 10}})

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler, timeout=0.01))


@pytest.mark.parametrize("code", [10028, 10040, 10066, 11051])
def test_fetch_reports_transient_json_rpc_errors(code: int):
    """Проверяет обработку временных ошибок Deribit в ответах JSON-RPC."""

    async def handler(request: web.Request) -> web.Response:
        """Возвращает ошибку JSON-RPC с заданным кодом."""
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
    """Проверяет, что некорректные ответы считаются ошибками без повтора."""

    async def handler(request: web.Request) -> web.Response:
        """Отдаёт заданное тело ответа и код HTTP."""
        return web.Response(status=status, text=body, content_type="application/json")

    with pytest.raises(DeribitError) as error:
        asyncio.run(fetch_from(handler))
    assert not isinstance(error.value, DeribitUnavailable)
