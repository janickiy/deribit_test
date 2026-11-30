import json
from decimal import Decimal, InvalidOperation
from functools import partial
from time import time

import aiohttp

from .domain import IndexPrice, Ticker


class DeribitError(Exception):
    """Deribit did not return a usable index quote."""


class DeribitUnavailable(DeribitError):
    """A temporary failure that can be retried."""


class DeribitClient:
    def __init__(self, base_url: str, timeout_seconds: float) -> None:
        """Подготавливает адрес `public/get_index_price` и тайм-аут для запросов.

        Аргументы

        - `base_url` — базовый URL Deribit без пути к методу API,
          например `https://www.deribit.com`.
        - `timeout_seconds` — общий тайм-аут одного HTTP-запроса в секундах.
        """
        self._index_price_url = f"{base_url.rstrip('/')}/api/v2/public/get_index_price"
        self._timeout = aiohttp.ClientTimeout(total=timeout_seconds)

    async def fetch(self, ticker: Ticker) -> IndexPrice:
        """Запрашивает текущую индексную цену у Deribit и возвращает `IndexPrice`.

        Фиксирует время получения в UNIX-секундах по часам приложения.
        При временном сбое выбрасывает `DeribitUnavailable`, при других ошибках — `DeribitError`.

        Аргументы

        - `ticker` — значение `Ticker` для индекса `btc_usd` или `eth_usd`.
        """
        async with aiohttp.ClientSession(timeout=self._timeout) as session:
            try:
                async with session.get(
                    self._index_price_url,
                    params={"index_name": ticker.value},
                    allow_redirects=False,
                ) as response:
                    if response.status == 429 or 500 <= response.status < 600:
                        raise DeribitUnavailable(
                            f"Deribit returned HTTP {response.status}"
                        )
                    if response.status != 200:
                        raise DeribitError(f"Deribit returned HTTP {response.status}")
                    payload = await response.json(
                        loads=partial(json.loads, parse_float=Decimal)
                    )
            except (
                aiohttp.ContentTypeError,
                aiohttp.InvalidURL,
                aiohttp.ClientSSLError,
                InvalidOperation,
                ValueError,
            ) as error:
                raise DeribitError("Could not read the Deribit response") from error
            except (
                aiohttp.ClientConnectionError,
                aiohttp.ClientPayloadError,
                TimeoutError,
            ) as error:
                raise DeribitUnavailable("Deribit connection failed") from error

        return IndexPrice(
            ticker=ticker, price=self._index_price(payload), timestamp=int(time())
        )

    @staticmethod
    def _index_price(payload: object) -> Decimal:
        """Проверяет ответ JSON-RPC и возвращает конечную положительную цену.

        Коды временных сбоев преобразует в `DeribitUnavailable`. Для других
        ошибок и некорректного значения цены выбрасывает `DeribitError`.

        Аргументы

        - `payload` — декодированное тело ответа Deribit. Дробные числа
          представлены как `Decimal`.
        """
        if not isinstance(payload, dict) or payload.get("jsonrpc") != "2.0":
            raise DeribitError("Deribit returned an invalid JSON-RPC response")

        if "error" in payload:
            error = payload["error"]
            if not isinstance(error, dict) or type(error.get("code")) is not int:
                raise DeribitError("Deribit returned an invalid JSON-RPC error")
            code = error["code"]
            message = f"Deribit returned JSON-RPC error {code}"
            if code in {10028, 10040, 10066, 11051}:
                raise DeribitUnavailable(message)
            raise DeribitError(message)

        result = payload.get("result")
        price = result.get("index_price") if isinstance(result, dict) else None
        if type(price) is int:
            price = Decimal(price)
        if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
            raise DeribitError("Deribit returned an invalid index price")
        return price
