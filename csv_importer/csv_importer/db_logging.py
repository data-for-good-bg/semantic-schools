"""
DB-backed logging handler.

This module implements a logging.Handler which writes every log record into
the logging_record table, grouped under a logging_session row. It is used by
the entry points (currently only app.py) to persist an audit trail of what
the application did.

Usage:

    start_logging_session('import-dzi --path data.csv --year 2024 ...')
    ... # the application logs as usual, records go to stderr AND the DB
    stop_logging_session()

The handler uses its own DB engine, separate from the engine returned by
db.get_db_engine(), so that logging never participates in the transactions of
the main application connection. The handler never raises from emit(): if the
database is unavailable the record is dropped (after reporting via
handleError) and the application continues.
"""

import logging
import os

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import create_engine, insert, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .db import DEFAULT_DB_URL
from .db_models import LoggingSession, LoggingRecord


# Module-level state of the currently open logging session, if any.
_engine: Optional[Engine] = None
_handler: Optional['DBLoggingHandler'] = None
_session_id: Optional[int] = None


class DBLoggingHandler(logging.Handler):
    """
    Logging handler which inserts every record as a row in logging_record,
    linked to the given logging session.
    """
    def __init__(self, engine: Engine, session_id: int):
        super().__init__()
        self._engine = engine
        self._session_id = session_id

    def emit(self, record: logging.LogRecord) -> None:
        try:
            with Session(self._engine) as session:
                session.execute(
                    insert(LoggingRecord).values(
                        session_id=self._session_id,
                        level=record.levelname,
                        logger_name=record.name,
                        msg=self.format(record),
                        timestamp=datetime.fromtimestamp(record.created, tz=timezone.utc),
                    )
                )
                session.commit()
        except Exception:
            # Logging to the DB must never crash the application.
            self.handleError(record)


def start_logging_session(description: str, db_url: Optional[str] = None) -> None:
    """
    Opens a new logging session: inserts a row in logging_session and attaches
    a DBLoggingHandler to the root logger, so that all subsequent log records
    are also written to logging_record. The DB handler is added alongside any
    already configured handlers (e.g. the stderr one), it does not replace
    them.

    The db_url defaults to the DB_URL environment variable, same as the
    main application connection.
    """
    global _engine, _handler, _session_id

    if _session_id is not None:
        raise RuntimeError('A logging session is already open, call stop_logging_session() first.')

    if db_url is None:
        db_url = os.environ.get('DB_URL', DEFAULT_DB_URL)

    _engine = create_engine(db_url)
    with Session(_engine) as session:
        result = session.execute(
            insert(LoggingSession)
            .values(started_at=datetime.now(timezone.utc), description=description)
        )
        _session_id = result.inserted_primary_key[0]
        session.commit()

    _handler = DBLoggingHandler(_engine, _session_id)
    logging.getLogger().addHandler(_handler)


def stop_logging_session() -> None:
    """
    Closes the currently open logging session: marks the logging_session row
    as ended, detaches the DB handler from the root logger and disposes the
    handler's engine. Safe to call when no session is open.
    """
    global _engine, _handler, _session_id

    if _session_id is None:
        return

    try:
        with Session(_engine) as session:
            session.execute(
                update(LoggingSession)
                .where(LoggingSession.c.id == _session_id)
                .values(ended_at=datetime.now(timezone.utc))
            )
            session.commit()
    except Exception:
        pass
    finally:
        if _handler is not None:
            logging.getLogger().removeHandler(_handler)
            _handler.close()
        if _engine is not None:
            _engine.dispose()

    _engine = None
    _handler = None
    _session_id = None
