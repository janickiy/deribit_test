import re
from datetime import date
from decimal import Decimal
from typing import Annotated, Protocol

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, BeforeValidator, Field

from .config import Settings
from .domain import IndexPrice, Ticker
from .storage import PostgresPriceRepository


class PriceReader(Protocol):
    def history(
        self, ticker: Ticker, *, start: int | None = None, end: int | None = None
    ) -> list[IndexPrice]:
        """Возвращает котировки от новых к старым. При отсутствии записей возвращает
        пустой список.

        Аргументы

        - `ticker` — тикер индекса `btc_usd` или `eth_usd`.
        - `start` — нижняя включительная граница в секундах UNIX. По умолчанию `None`
          снимает нижнее ограничение.
        - `end` — верхняя исключительная граница в секундах UNIX. По умолчанию `None`
          снимает верхнее ограничение.
        """
        ...

    def latest(self, ticker: Ticker) -> IndexPrice | None:
        """Возвращает котировку с самым поздним временем наблюдения.
        При пустой истории возвращает `None`.

        Аргументы

        - `ticker` — тикер индекса `btc_usd` или `eth_usd`.
        """
        ...


class PriceResponse(BaseModel):
    ticker: Ticker
    price: Decimal = Field(
        description="Index price in USD, serialized as a decimal string"
    )
    timestamp: int = Field(description="Observation time in UNIX seconds")


def _parse_iso_date(value: str) -> date:
    """Проверяет формат и преобразует строку в календарную дату.
    При неверном формате или несуществующей дате выбрасывает `ValueError`.

    Аргументы

    - `value` — строка с календарной датой в формате `YYYY-MM-DD`.
    """
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("Expected a calendar date in YYYY-MM-DD format")
    return date.fromisoformat(value)


def create_app(*, repository: PriceReader | None = None) -> FastAPI:
    """Создаёт приложение FastAPI и регистрирует маршруты чтения котировок.

    Аргументы

    - `repository` — хранилище для чтения котировок. При `None` фабрика создаёт
      репозиторий PostgreSQL из настроек процесса.
    """
    if repository is None:
        repository = PostgresPriceRepository(Settings().database_url)
    reader = repository
    app = FastAPI(title="Deribit Index Prices", version="1.0.0")

    @app.get(
        "/prices", response_model=list[PriceResponse], summary="Get all stored prices"
    )
    def get_prices(ticker: Ticker) -> list[IndexPrice]:
        """Возвращает всю историю от новых записей к старым или пустой список.

        Аргументы

        - `ticker` — обязательный query-параметр со значением `btc_usd` или `eth_usd`.
        """
        return reader.history(ticker)

    @app.get(
        "/prices/latest",
        response_model=PriceResponse,
        responses={404: {"description": "No price has been recorded for this ticker"}},
        summary="Get the latest stored price",
    )
    def get_latest_price(ticker: Ticker) -> IndexPrice:
        """Возвращает последнюю сохранённую цену. Если записей ещё нет, отвечает HTTP
        404.

        Аргументы

        - `ticker` — обязательный query-параметр со значением `btc_usd` или `eth_usd`.
        """
        price = reader.latest(ticker)
        if price is None:
            raise HTTPException(
                status_code=404, detail="No price recorded for this ticker"
            )
        return price

    @app.get(
        "/prices/by-date",
        response_model=list[PriceResponse],
        summary="Get stored prices for a UTC date",
    )
    def get_prices_by_date(
        ticker: Ticker,
        on_date: Annotated[
            date,
            BeforeValidator(_parse_iso_date),
            Query(alias="date", description="UTC calendar date in YYYY-MM-DD format"),
        ],
    ) -> list[IndexPrice]:
        """Возвращает котировки от новых к старым за календарные сутки UTC.
        Включает начало указанных суток и исключает начало следующих.

        Аргументы

        - `ticker` — обязательный query-параметр со значением `btc_usd` или `eth_usd`.
        - `on_date` — календарная дата, передаваемая в query-параметре `date` в формате
          `YYYY-MM-DD`.
        """
        seconds_per_day = 24 * 60 * 60
        start = (on_date - date(1970, 1, 1)).days * seconds_per_day
        return reader.history(ticker, start=start, end=start + seconds_per_day)

    return app
