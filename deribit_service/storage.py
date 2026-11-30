from importlib.resources import files

import psycopg
from psycopg import sql

from deribit_service.domain import IndexPrice, Ticker


class PostgresPriceRepository:
    def __init__(self, database_url: str) -> None:
        """Сохраняет настройки подключения для последующих операций с котировками.

        Аргументы

        - `database_url` — строка подключения к PostgreSQL. При пустой строке
          используются настройки libpq.
        """
        self._database_url = database_url

    def save(self, quote: IndexPrice) -> bool:
        """Записывает котировку, если у тикера ещё нет записи за минуту наблюдения.
        Возвращает `True` при вставке и `False`, если запись за эту минуту уже есть.

        Аргументы

        - `quote` — наблюдение с тикером, ценой индекса в USD и временем в секундах
          UNIX.
        """
        with self._connect() as connection:
            result = connection.execute(
                """
                INSERT INTO index_prices (ticker, price, timestamp)
                VALUES (%s, %s, %s)
                ON CONFLICT DO NOTHING
                """,
                (quote.ticker.value, quote.price, quote.timestamp),
            )
            return result.rowcount == 1

    def history(
        self,
        ticker: Ticker,
        *,
        start: int | None = None,
        end: int | None = None,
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
        conditions = [sql.SQL("ticker = %s")]
        values: list[str | int] = [ticker.value]
        if start is not None:
            conditions.append(sql.SQL("timestamp >= %s"))
            values.append(start)
        if end is not None:
            conditions.append(sql.SQL("timestamp < %s"))
            values.append(end)

        query = sql.SQL("""
            SELECT price, timestamp FROM index_prices
            WHERE {}
            ORDER BY timestamp DESC
        """).format(sql.SQL(" AND ").join(conditions))
        with self._connect() as connection:
            rows = connection.execute(query, values)
            return [IndexPrice(ticker, price, timestamp) for price, timestamp in rows]

    def latest(self, ticker: Ticker) -> IndexPrice | None:
        """Возвращает котировку с самым поздним временем наблюдения.
        При пустой истории возвращает `None`.

        Аргументы

        - `ticker` — тикер индекса `btc_usd` или `eth_usd`.
        """
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT price, timestamp FROM index_prices
                WHERE ticker = %s
                ORDER BY timestamp DESC
                LIMIT 1
                """,
                (ticker.value,),
            ).fetchone()

        if row is None:
            return None
        price, timestamp = row
        return IndexPrice(ticker, price, timestamp)

    def _connect(self) -> psycopg.Connection:
        """Открывает отдельное соединение PostgreSQL с таймаутом подключения в пять секунд."""
        return psycopg.connect(self._database_url, connect_timeout=5)


def apply_migrations(database_url: str) -> None:
    """Применяет новые SQL-миграции по порядку в одной транзакции.
    Сохраняет применённые версии. Параллельно запущенные миграции одной схемы выполняются по очереди.

    Аргументы

    - `database_url` — строка подключения к PostgreSQL. При пустой строке используются
      настройки libpq.
    """
    migrations = files("deribit_service").joinpath("sql")
    sql_files = sorted(
        (entry for entry in migrations.iterdir() if entry.name.endswith(".sql")),
        key=lambda entry: entry.name,
    )

    with psycopg.connect(database_url, connect_timeout=5) as connection:
        connection.execute("""
            SELECT pg_advisory_xact_lock(
                hashtext(current_schema()), hashtext('deribit_service.migrations')
            )
        """)
        connection.execute("""
            CREATE TABLE IF NOT EXISTS deribit_schema_migrations (
                version text PRIMARY KEY
            )
        """)
        applied = {
            version
            for (version,) in connection.execute(
                "SELECT version FROM deribit_schema_migrations"
            )
        }
        for migration in sql_files:
            if migration.name in applied:
                continue
            connection.execute(migration.read_text(encoding="utf-8"))
            connection.execute(
                "INSERT INTO deribit_schema_migrations (version) VALUES (%s)",
                (migration.name,),
            )
