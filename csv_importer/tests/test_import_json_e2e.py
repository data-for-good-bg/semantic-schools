"""
End-to-end import tests for JSON input files.

Skipped unless DB_URL is set, e.g.:

    DB_URL=postgresql://postgres:data-for-good@localhost/eddata_e2e \
        uv run pytest tests/test_import_json_e2e.py -v

The test session migrates the database (alembic upgrade head), initializes
the Subject table (init-db) and inserts the region/municipality/place
records which the fixture files in tests/data/json/ refer to. Each test
imports one fixture file under its own year (2090..2096) so the imported
examinations do not collide; everything imported is deleted on teardown.
"""

import os
import subprocess
import sys

from collections import OrderedDict
from decimal import Decimal
from pathlib import Path

import pytest

from sqlalchemy import select, delete
from sqlalchemy.orm import Session

import csv_importer
from csv_importer.db import get_db_engine
from csv_importer.db_actions import insert_or_update_object
from csv_importer.db_manage import init_db
from csv_importer.db_models import (
    Examination, ExaminationScore, Municipality, Place, Region, School,
    EXAM_TYPE_MANDATORY, EXAM_TYPE_ELECTIVE, EXAM_TYPE_NOT_APPLICABLE,
    MONTH_JUNE, MONTH_SEPTEMBER,
)
from csv_importer.import_csv import import_file


DB_URL = os.environ.get('DB_URL')

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason='DB_URL must be set',
)


DATA_DIR = Path(__file__).parent / 'data' / 'json'

# one distinct year per fixture, so the imported examinations do not collide
YEAR_JUNE_MANDATORY = 2090
YEAR_SEPTEMBER = 2091
YEAR_ELECTIVE = 2092
YEAR_NVO = 2093
YEAR_TWO_ROW_HEADER = 2094
YEAR_THREE_ROW_HEADER = 2095
YEAR_LEGACY = 2096
TEST_YEARS = [
    YEAR_JUNE_MANDATORY, YEAR_SEPTEMBER, YEAR_ELECTIVE, YEAR_NVO,
    YEAR_TWO_ROW_HEADER, YEAR_THREE_ROW_HEADER, YEAR_LEGACY,
]

# school ids used by the fixture files
SCHOOL_BANSKO = '102010'
SCHOOL_PG = '102015'
SCHOOL_RUO = '3400'  # filled by the dzi-2017 РУО special case
SCHOOL_FOREIGN = '1400001'
TEST_SCHOOL_IDS = [SCHOOL_BANSKO, SCHOOL_PG, SCHOOL_RUO, SCHOOL_FOREIGN]

DZI = 'ДЗИ'
NVO = 'НВО'


@pytest.fixture(scope='session', autouse=True)
def e2e_db():
    # migrate the database to the expected alembic version
    alembic_ini_dir = Path(csv_importer.__file__).parent
    env = os.environ.copy()
    env['DB_URL'] = DB_URL
    subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', 'head'],
        cwd=alembic_ini_dir, env=env, check=True,
        capture_output=True,
    )

    init_db()

    # insert the administrative units the fixture files refer to
    db = get_db_engine()
    with Session(db) as session:
        for table, id_col, values in [
            (Region, Region.c.id, OrderedDict([
                (Region.c.id, 'e2e-blagoevgrad'), (Region.c.name, 'Благоевград'),
            ])),
            (Municipality, Municipality.c.id, OrderedDict([
                (Municipality.c.id, 'e2e-bansko'), (Municipality.c.name, 'Банско'),
                (Municipality.c.region_id, 'e2e-blagoevgrad'),
            ])),
            (Place, Place.c.id, OrderedDict([
                (Place.c.id, 'e2e-bansko-grad-Банско'), (Place.c.name, 'Банско'),
                (Place.c.municipality_id, 'e2e-bansko'), (Place.c.type, 'град'),
            ])),
            (Region, Region.c.id, OrderedDict([
                (Region.c.id, 'e2e-veliko-tarnovo'), (Region.c.name, 'Велико Търново'),
            ])),
            (Municipality, Municipality.c.id, OrderedDict([
                (Municipality.c.id, 'e2e-veliko-tarnovo'), (Municipality.c.name, 'Велико Търново'),
                (Municipality.c.region_id, 'e2e-veliko-tarnovo'),
            ])),
            (Place, Place.c.id, OrderedDict([
                (Place.c.id, 'e2e-vt-grad-Велико Търново'), (Place.c.name, 'Велико Търново'),
                (Place.c.municipality_id, 'e2e-veliko-tarnovo'), (Place.c.type, 'град'),
            ])),
        ]:
            insert_or_update_object(session, table, id_col, values)
        session.commit()

    yield

    # teardown: remove everything the tests imported
    with Session(db) as session:
        session.execute(
            delete(Examination).where(Examination.c.year.in_(TEST_YEARS))
        )
        session.execute(
            delete(School).where(School.c.id.in_(TEST_SCHOOL_IDS))
        )
        session.commit()


def get_examination_id(session: Session, exam_type: str, year: int, month: str, grade: int) -> int:
    row = session.execute(
        select(Examination.c.id).where(
            Examination.c.type == exam_type,
            Examination.c.year == year,
            Examination.c.month == month,
            Examination.c.grade_level == grade,
        )
    ).first()
    assert row, f'No examination found for {exam_type} {year} {month} grade {grade}'
    return row[0]


def get_scores(session: Session, examination_id: int) -> dict:
    """
    Returns the scores of the examination as a dict keyed by
    (school_id, subject, examination_type, subject_level, preparation_type,
    with_validation) with (people, score) as value.
    """
    rows = session.execute(
        select(ExaminationScore).where(
            ExaminationScore.c.examination_id == examination_id
        )
    ).all()
    return {
        (r.school_id, r.subject, r.examination_type, r.subject_level,
         r.preparation_type, r.with_validation): (r.people, r.score)
        for r in rows
    }


def test_dzi_june_mandatory_json(e2e_db) -> None:
    # modern single-header file: З session, ООП+ПП, levels B1/B2, plus a РУО
    # row (empty municipality/place/code) and a Чужбина row
    import_file(str(DATA_DIR / 'dzi_june_mandatory.json'), 'dzi', 12, YEAR_JUNE_MANDATORY, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_JUNE_MANDATORY, MONTH_JUNE, 12)
        scores = get_scores(session, exam_id)

        schools = {
            r.id: r.place_id
            for r in session.execute(
                select(School).where(School.c.id.in_(TEST_SCHOOL_IDS))
            ).all()
        }

    assert scores == {
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (11, Decimal('4.50')),
        (SCHOOL_BANSKO, 'МАТ', EXAM_TYPE_MANDATORY, '', 'ПП', False): (10, Decimal('3.75')),
        (SCHOOL_BANSKO, 'АЕ', EXAM_TYPE_MANDATORY, 'Б1', 'ПП', False): (5, Decimal('5.20')),
        (SCHOOL_PG, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (20, Decimal('5.10')),
        # the РУО row got school id 3400 via the special case
        (SCHOOL_RUO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (100, Decimal('4.00')),
        (SCHOOL_FOREIGN, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (5, Decimal('5.00')),
    }
    # zero-score rows (АЕ B2, all zeros of the second school) were removed
    assert len(scores) == 6

    # schools were imported; the foreign school got the auto-created Чужбина place
    assert set(schools) == set(TEST_SCHOOL_IDS)
    assert schools[SCHOOL_FOREIGN] == 'Чужбина-Чужбина-град-Чужбина'

    # re-importing the same file does not duplicate any score
    import_file(str(DATA_DIR / 'dzi_june_mandatory.json'), 'dzi', 12, YEAR_JUNE_MANDATORY, 'june')
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_JUNE_MANDATORY, MONTH_JUNE, 12)
        assert len(get_scores(session, exam_id)) == 6


def test_dzi_september_json(e2e_db) -> None:
    # September session: only Ср.усп. columns, no Бр. -> people is 0
    import_file(str(DATA_DIR / 'dzi_september.json'), 'dzi', 12, YEAR_SEPTEMBER, 'september')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_SEPTEMBER, MONTH_SEPTEMBER, 12)
        scores = get_scores(session, exam_id)

    assert scores == {
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (0, Decimal('4.75')),
    }


def test_dzi_elective_validation_json(e2e_db) -> None:
    # elective И session with -В validation subjects and A2/B2.1 levels
    import_file(str(DATA_DIR / 'dzi_elective_validation.json'), 'dzi', 12, YEAR_ELECTIVE, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_ELECTIVE, MONTH_JUNE, 12)
        scores = get_scores(session, exam_id)

    assert scores == {
        (SCHOOL_BANSKO, 'ИНФ', EXAM_TYPE_ELECTIVE, '', 'ПП', True): (3, Decimal('5.50')),
        (SCHOOL_BANSKO, 'МАТ', EXAM_TYPE_ELECTIVE, '', 'ООП', False): (8, Decimal('4.20')),
        # Latin level letters are transliterated to Cyrillic
        (SCHOOL_BANSKO, 'АЕ', EXAM_TYPE_ELECTIVE, 'А2', 'ООП', False): (2, Decimal('3.90')),
        (SCHOOL_BANSKO, 'НЕ', EXAM_TYPE_ELECTIVE, 'Б2.1', 'ПП', False): (4, Decimal('4.80')),
    }


def test_nvo_grade7_json(e2e_db) -> None:
    # NVO file: preamble row, 'Явили се'/'Ср. успех в точки' columns, Latin MAT
    import_file(str(DATA_DIR / 'nvo_grade7.json'), 'nvo', 7, YEAR_NVO, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, NVO, YEAR_NVO, MONTH_JUNE, 7)
        scores = get_scores(session, exam_id)

    assert scores == {
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_NOT_APPLICABLE, '', '-', False): (11, Decimal('21.41')),
        # MAT was transliterated to МАТ
        (SCHOOL_BANSKO, 'МАТ', EXAM_TYPE_NOT_APPLICABLE, '', '-', False): (12, Decimal('13.63')),
    }


def test_dzi_2021_two_row_header_json(e2e_db) -> None:
    # two header rows, BOM in the first cell, space in the school id,
    # comma decimals, 'общо' aggregate column dropped
    import_file(str(DATA_DIR / 'dzi_2021_two_row_header.json'), 'dzi', 12, YEAR_TWO_ROW_HEADER, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_TWO_ROW_HEADER, MONTH_JUNE, 12)
        scores = get_scores(session, exam_id)

    assert scores == {
        # the space in '102 010' was removed, comma decimals normalized
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', '-', False): (5, Decimal('5.50')),
        (SCHOOL_BANSKO, 'МАТ', EXAM_TYPE_MANDATORY, '', '-', False): (3, Decimal('4.42')),
    }


def test_dzi_2023_three_row_header_json(e2e_db) -> None:
    # three header rows flattened into one
    import_file(str(DATA_DIR / 'dzi_2023_three_row_header.json'), 'dzi', 12, YEAR_THREE_ROW_HEADER, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_THREE_ROW_HEADER, MONTH_JUNE, 12)
        scores = get_scores(session, exam_id)

    assert scores == {
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', 'ООП', False): (5, Decimal('5.50')),
        (SCHOOL_BANSKO, 'АЕ', EXAM_TYPE_MANDATORY, 'Б1', 'ПП', False): (2, Decimal('3.75')),
    }


def test_dzi_2019_legacy_subject_first_json(e2e_db) -> None:
    # legacy subject-first columns, quoted BOM, '2ДЗИ' aggregate ignored
    import_file(str(DATA_DIR / 'dzi_2019_legacy_subject_first.json'), 'dzi', 12, YEAR_LEGACY, 'june')

    db = get_db_engine()
    with Session(db) as session:
        exam_id = get_examination_id(session, DZI, YEAR_LEGACY, MONTH_JUNE, 12)
        scores = get_scores(session, exam_id)

    assert scores == {
        (SCHOOL_BANSKO, 'БЕЛ', EXAM_TYPE_MANDATORY, '', '-', False): (5, Decimal('5.50')),
        # 'РЕСр.успех' (missing space) still resolves to РЕ
        (SCHOOL_BANSKO, 'РЕ', EXAM_TYPE_MANDATORY, '', '-', False): (2, Decimal('4.42')),
    }
