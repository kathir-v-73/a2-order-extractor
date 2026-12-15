"""Database engine, session management, startup initialisation, and mysqldump backup CLI."""

from __future__ import annotations

import logging
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from backend.app.config import Settings, get_settings
from backend.app.models import Base

logger = logging.getLogger(__name__)


def build_engine(database_url: str | None = None) -> Engine:
    """Create a SQLAlchemy 2 engine with MySQL pooling or SQLite FK enforcement."""
    url = database_url or get_settings().effective_database_url()
    if url.startswith("sqlite"):
        engine = create_engine(url, connect_args={"check_same_thread": False})

        @event.listens_for(engine, "connect")
        def _enable_sqlite_fk(dbapi_conn, _conn_record):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        return engine

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_recycle=1800,
    )


_engine: Engine | None = None
_SessionLocal: sessionmaker[Session] | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        _engine = build_engine()
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    global _SessionLocal
    if _SessionLocal is None:
        _SessionLocal = sessionmaker(bind=get_engine(), autoflush=False, expire_on_commit=False)
    return _SessionLocal


def reset_engine_cache() -> None:
    """Reset cached engine/sessionmaker (used in tests)."""
    global _engine, _SessionLocal
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _SessionLocal = None


def get_db() -> Iterator[Session]:
    """FastAPI dependency yielding a database session."""
    session = get_session_factory()()
    try:
        yield session
    finally:
        session.close()


@contextmanager
def session_scope() -> Iterator[Session]:
    """Transactional context manager for background workers and CLI scripts."""
    session = get_session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def create_database_if_absent(settings: Settings | None = None) -> None:
    """Ensure the target MySQL database exists with utf8mb4_unicode_ci collation."""
    cfg = settings or get_settings()
    url = cfg.effective_database_url()
    if url.startswith("sqlite"):
        return

    import pymysql

    conn = pymysql.connect(
        host=cfg.mysql_host,
        port=cfg.mysql_port,
        user=cfg.mysql_user,
        password=cfg.mysql_password,
        charset="utf8mb4",
        autocommit=True,
    )
    try:
        safe_db = cfg.mysql_db.replace("`", "")
        with conn.cursor() as cur:
            cur.execute(
                f"CREATE DATABASE IF NOT EXISTS `{safe_db}` "
                "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
            )
    finally:
        conn.close()


def run_alembic_upgrade() -> None:
    """Run Alembic upgrade head programmatically."""
    from alembic import command
    from alembic.config import Config

    root = Path(__file__).resolve().parent.parent.parent
    alembic_cfg = Config(str(root / "alembic.ini"))
    alembic_cfg.set_main_option("sqlalchemy.url", get_settings().effective_database_url())
    command.upgrade(alembic_cfg, "head")


def init_db(create_tables_for_sqlite: bool = False) -> None:
    """Initialise database on startup: create DB if absent, optional Alembic migrate, seed."""
    cfg = get_settings()
    url = cfg.effective_database_url()
    if url.startswith("sqlite"):
        if create_tables_for_sqlite:
            Base.metadata.create_all(bind=get_engine())
    else:
        create_database_if_absent(cfg)
        if cfg.auto_migrate:
            run_alembic_upgrade()


def check_db_health() -> bool:
    """Return True if a simple SELECT 1 succeeds against the configured database."""
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:
        logger.warning("Database health check failed: %s", exc)
        return False


def run_backup(output_dir: Path | None = None) -> Path:
    """Run mysqldump into a timestamped SQL file."""
    cfg = get_settings()
    dest_dir = output_dir or Path("backups")
    dest_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    out_file = dest_dir / f"{cfg.mysql_db}_{ts}.sql"

    cmd = [
        "mysqldump",
        f"--host={cfg.mysql_host}",
        f"--port={cfg.mysql_port}",
        f"--user={cfg.mysql_user}",
        "--default-character-set=utf8mb4",
        "--single-transaction",
        cfg.mysql_db,
    ]
    env = None
    if cfg.mysql_password:
        import os

        env = os.environ.copy()
        env["MYSQL_PWD"] = cfg.mysql_password

    with out_file.open("wb") as fh:
        subprocess.run(cmd, stdout=fh, check=True, env=env)
    return out_file


if __name__ == "__main__":
    if len(sys.argv) >= 2 and sys.argv[1] == "backup":
        path = run_backup()
        print(f"Backup written to {path}")
    else:
        print("Usage: python -m backend.app.db backup", file=sys.stderr)
        sys.exit(1)
