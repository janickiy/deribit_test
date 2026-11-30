from .config import Settings
from .storage import apply_migrations


def main() -> None:
    """Загружает настройки и применяет ожидающие SQL-миграции к PostgreSQL.

    Ошибки подключения и выполнения миграций передаёт вызывающему коду.
    """
    apply_migrations(Settings().database_url)


if __name__ == "__main__":
    main()
