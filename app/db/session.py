from sqlite3 import Connection

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import sessionmaker

from app.core.config import settings


def _enable_sqlite_foreign_keys(connection: Connection, _record: object) -> None:
    autocommit = connection.autocommit
    # SQLite only accepts changes to this setting outside a transaction.
    connection.autocommit = True
    try:
        connection.execute("PRAGMA foreign_keys=ON").close()
    finally:
        connection.autocommit = autocommit


def create_database_engine(database_url: str) -> Engine:
    database_engine = create_engine(database_url, pool_pre_ping=True)
    if database_engine.dialect.name == "sqlite":
        event.listen(database_engine, "connect", _enable_sqlite_foreign_keys)
    return database_engine


engine = create_database_engine(settings.DATABASE_URL)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
