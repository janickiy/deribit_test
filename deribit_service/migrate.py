from .config import Settings
from .storage import apply_migrations


def main() -> None:
    """Применяет ещё не выполненные миграции PostgreSQL к настроенной базе."""
    apply_migrations(Settings().database_url)


if __name__ == "__main__":
    main()
