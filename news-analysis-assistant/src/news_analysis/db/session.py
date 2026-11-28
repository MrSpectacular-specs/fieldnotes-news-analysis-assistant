"""Database engine, session factory, and Alembic migration runner."""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _sqlalchemy_url(database_url: str) -> str:
    if database_url.startswith("postgres://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    return database_url


def create_engine_for_url(database_url: str) -> Engine:
    """Create an engine for SQLite or PostgreSQL with safe connection checks."""
    connect_args: dict[str, object] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False

    engine = create_engine(
        _sqlalchemy_url(database_url),
        connect_args=connect_args,
        future=True,
        pool_pre_ping=True,
    )

    if database_url.startswith("sqlite"):
        @event.listens_for(engine, "connect")
        def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

    return engine


def create_session_factory(engine: Engine) -> sessionmaker[Session]:
    """Build a SQLAlchemy sessionmaker bound to the provided engine."""
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False, class_=Session)


def run_migrations(database_url: str) -> None:
    """Apply Alembic migrations to head without losing existing data."""
    root = _project_root()
    alembic_cfg = Config(str(root / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(root / "alembic"))
    # Alembic stores this value through ConfigParser; escape URL-encoded `%xx`
    # credentials before interpolation so hosted database URLs remain valid.
    alembic_cfg.set_main_option("sqlalchemy.url", _sqlalchemy_url(database_url).replace("%", "%%"))
    command.upgrade(alembic_cfg, "head")
