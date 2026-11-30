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
    """Создаёт приложение Celery для поминутного сбора цен в UTC.

    Регистрирует отдельный запуск для каждого тикера и настраивает до двух
    повторов при временных ошибках Deribit или операционных ошибках PostgreSQL.

    Аргументы

    - `settings` — настройки брокера, базы данных и клиента Deribit.
      По умолчанию `Settings()` читает переменные окружения.
    """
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
        """Запрашивает текущую индексную цену у Deribit и сохраняет её в PostgreSQL.

        Возвращает `True` после вставки или `False`, если за ту же минуту UTC
        уже сохранена цена этого тикера.

        Аргументы

        - `ticker` — строковый идентификатор индекса `btc_usd` или `eth_usd`.
        """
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
    """Загружает настройки и передаёт аргументы командной строки в Celery CLI.

    Возвращает код завершения, если Celery его передаёт.
    """
    return create_celery().start(sys.argv[1:])


if __name__ == "__main__":
    raise SystemExit(main())
