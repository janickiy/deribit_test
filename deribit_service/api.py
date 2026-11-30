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
        """Вернуть котировки от новых к старым в диапазоне UNIX-секунд [start, end)."""
        ...

    def latest(self, ticker: Ticker) -> IndexPrice | None:
        """Вернуть последнее наблюдение по тикеру или None."""
        ...


class PriceResponse(BaseModel):
    ticker: Ticker
    price: Decimal = Field(
        description="Index price in USD, serialized as a decimal string"
    )
    timestamp: int = Field(description="Observation time in UNIX seconds")


def _parse_iso_date(value: str) -> date:
    """Проверить формат YYYY-MM-DD и разобрать календарную дату."""
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value) is None:
        raise ValueError("Expected a calendar date in YYYY-MM-DD format")
    return date.fromisoformat(value)


def create_app(*, repository: PriceReader | None = None) -> FastAPI:
    """Создать приложение с указанным хранилищем и PostgreSQL по умолчанию."""
    if repository is None:
        repository = PostgresPriceRepository(Settings().database_url)
    reader = repository
    app = FastAPI(title="Deribit Index Prices", version="1.0.0")

    @app.get(
        "/prices", response_model=list[PriceResponse], summary="Get all stored prices"
    )
    def get_prices(ticker: Ticker) -> list[IndexPrice]:
        """Вернуть всю историю тикера, начиная с последней записи."""
        return reader.history(ticker)

    @app.get(
        "/prices/latest",
        response_model=PriceResponse,
        responses={404: {"description": "No price has been recorded for this ticker"}},
        summary="Get the latest stored price",
    )
    def get_latest_price(ticker: Ticker) -> IndexPrice:
        """Вернуть последнюю цену тикера или ответить 404, если записей нет."""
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
        """Вернуть котировки тикера за указанные календарные сутки UTC."""
        seconds_per_day = 24 * 60 * 60
        start = (on_date - date(1970, 1, 1)).days * seconds_per_day
        return reader.history(ticker, start=start, end=start + seconds_per_day)

    return app
