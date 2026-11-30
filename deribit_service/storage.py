from importlib.resources import files

import psycopg
from psycopg import sql

from deribit_service.domain import IndexPrice, Ticker


class PostgresPriceRepository:
    def __init__(self, database_url: str) -> None:
        """Сохранить строку подключения для выполнения запросов."""
        self._database_url = database_url

    def save(self, quote: IndexPrice) -> bool:
        """Вернуть True при записи первой котировки тикера за минуту наблюдения."""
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
        """Вернуть котировки от новых к старым в диапазоне UNIX-секунд [start, end)."""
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
        """Вернуть самое позднее наблюдение по тикеру или None."""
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
        """Открыть отдельное соединение PostgreSQL для операции хранилища."""
        return psycopg.connect(self._database_url, connect_timeout=5)


def apply_migrations(database_url: str) -> None:
    """Применить новые SQL-миграции по порядку в одной транзакции."""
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
