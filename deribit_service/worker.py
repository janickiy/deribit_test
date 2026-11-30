import asyncio
import sys

from celery import Celery
from celery.schedules import crontab
from psycopg import OperationalError

from .config import Settings
from .deribit import DeribitClient, DeribitUnavailable
from .domain import Ticker
from .storage import PostgresPriceRepository


def create_celery(settings: Settings | None = None) -> Celery:
    """Создаёт приложение Celery с поминутным расписанием сбора цен в UTC."""
    settings = settings if settings is not None else Settings()
    app = Celery("deribit", broker=settings.celery_broker_url, set_as_current=False)

    @app.task(
        name="deribit.collect_index_price",
        shared=False,
        autoretry_for=(DeribitUnavailable, OperationalError),
        max_retries=2,
        retry_backoff=3,
        retry_backoff_max=10,
        time_limit=25,
    )
    def collect_index_price(ticker: str) -> bool:
        """Получает цену тикера и сообщает, добавилась ли запись в PostgreSQL."""
        client = DeribitClient(
            settings.deribit_base_url, settings.deribit_timeout_seconds
        )
        quote = asyncio.run(client.fetch(Ticker(ticker)))
        return PostgresPriceRepository(settings.database_url).save(quote)

    app.conf.update(
        timezone="UTC",
        task_ignore_result=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        broker_connection_retry_on_startup=True,
        beat_schedule={
            f"collect-{ticker.value}": {
                "task": collect_index_price.name,
                "schedule": crontab(minute="*", app=app),
                "args": (ticker.value,),
                "options": {"expires": 55},
            }
            for ticker in Ticker
        },
    )
    return app


def main() -> int | None:
    """Запускает Celery с аргументами командной строки."""
    return create_celery().start(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
