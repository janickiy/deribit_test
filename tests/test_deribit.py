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
    app = web.Application()
    app.router.add_get("/api/v2/public/get_index_price", handler)
    async with TestServer(app) as server:
        client = DeribitClient(str(server.make_url("/")), timeout)
        return await client.fetch(ticker)


def test_fetch_reads_index_price_without_float_rounding():
    async def handler(request: web.Request) -> web.Response:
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
    async def handler(request: web.Request) -> web.Response:
        return web.Response(status=status)

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler))


def test_fetch_reports_timeout():
    async def handler(request: web.Request) -> web.Response:
        await asyncio.sleep(0.05)
        return web.json_response({"jsonrpc": "2.0", "result": {"index_price": 10}})

    with pytest.raises(DeribitUnavailable):
        asyncio.run(fetch_from(handler, timeout=0.01))


@pytest.mark.parametrize("code", [10028, 10040, 10066, 11051])
def test_fetch_reports_transient_json_rpc_errors(code: int):
    async def handler(request: web.Request) -> web.Response:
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
    async def handler(request: web.Request) -> web.Response:
        return web.Response(status=status, text=body, content_type="application/json")

    with pytest.raises(DeribitError) as error:
        asyncio.run(fetch_from(handler))
    assert not isinstance(error.value, DeribitUnavailable)
