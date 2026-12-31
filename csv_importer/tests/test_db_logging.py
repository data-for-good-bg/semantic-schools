"""
Unit tests for csv_importer.db_logging (the DB-backed logging handler).

The tests use a sqlite database file, the handler accepts the DB URL
explicitly via start_logging_session(db_url=...) so no postgres is needed.
"""

import logging

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from csv_importer.db_models import Models, LoggingSession, LoggingRecord
from csv_importer.db_logging import (
    DBLoggingHandler,
    start_logging_session,
    stop_logging_session,
)


@pytest.fixture
def db_url(tmp_path) -> str:
    # In production the tables are created by the alembic migrations; in the
    # tests we create them directly in the sqlite file.
    url = f'sqlite:///{tmp_path}/logging_test.db'
    Models.create_all(create_engine(url))
    return url


@pytest.fixture(autouse=True)
def clean_session_state():
    yield
    stop_logging_session()


def _session_rows(db_url: str):
    engine = create_engine(db_url)
    with Session(engine) as session:
        return session.execute(select(LoggingSession)).all()


def _record_rows(db_url: str):
    engine = create_engine(db_url)
    with Session(engine) as session:
        return session.execute(
            select(LoggingRecord).order_by(LoggingRecord.c.id)
        ).all()


def test_start_and_stop_writes_session_and_records(db_url: str) -> None:
    start_logging_session('import-dzi --path data.csv --year 2024', db_url=db_url)

    logger = logging.getLogger('test_db_logging')
    logger.setLevel(logging.DEBUG)
    logger.warning('something %s', 'happened')
    logger.error('and then an error')

    stop_logging_session()

    sessions = _session_rows(db_url)
    assert len(sessions) == 1
    session = sessions[0]
    assert session.description == 'import-dzi --path data.csv --year 2024'
    assert session.started_at is not None
    assert session.ended_at is not None
    assert session.ended_at >= session.started_at

    records = _record_rows(db_url)
    assert len(records) == 2
    assert [r.level for r in records] == ['WARNING', 'ERROR']
    assert [r.msg for r in records] == ['something happened', 'and then an error']
    for r in records:
        assert r.session_id == session.id
        assert r.logger_name == 'test_db_logging'
        assert r.timestamp is not None


def test_handler_is_added_alongside_existing_handlers(db_url: str) -> None:
    root = logging.getLogger()
    sentinel = logging.NullHandler()
    root.addHandler(sentinel)
    try:
        start_logging_session('cmd', db_url=db_url)
        assert sentinel in root.handlers
        assert any(isinstance(h, DBLoggingHandler) for h in root.handlers)
    finally:
        stop_logging_session()
        root.removeHandler(sentinel)

    assert not any(isinstance(h, DBLoggingHandler) for h in root.handlers)


def test_double_start_raises(db_url: str) -> None:
    start_logging_session('first', db_url=db_url)
    with pytest.raises(RuntimeError):
        start_logging_session('second', db_url=db_url)


def test_stop_without_start_is_noop() -> None:
    stop_logging_session()


def test_emit_does_not_raise_when_db_is_unavailable() -> None:
    # An engine pointing to a non-existent postgres server: connecting fails,
    # but emit must swallow the error.
    engine = create_engine('postgresql://postgres:wrong@localhost:1/nope')
    handler = DBLoggingHandler(engine, session_id=1)
    record = logging.LogRecord(
        name='test', level=logging.INFO, pathname=__file__,
        lineno=1, msg='hello', args=(), exc_info=None,
    )
    handler.emit(record)  # must not raise


def test_records_after_stop_are_not_written(db_url: str) -> None:
    start_logging_session('cmd', db_url=db_url)
    stop_logging_session()

    logging.getLogger('test_db_logging').error('after stop')

    assert _record_rows(db_url) == []


def test_models_create_all_includes_logging_tables(db_url: str) -> None:
    engine = create_engine(db_url)
    Models.create_all(engine)
    with Session(engine) as session:
        assert session.execute(select(LoggingSession)).all() == []
        assert session.execute(select(LoggingRecord)).all() == []
