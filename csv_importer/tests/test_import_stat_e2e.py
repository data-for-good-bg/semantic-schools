"""
End-to-end tests for the `import-stat` command (stats import from xlsx).

Skipped unless DB_URL is set, e.g.:

    DB_URL=postgresql://postgres:data-for-good@localhost/eddata_stat_e2e \
        uv run pytest tests/test_import_stat_e2e.py -v

The test session migrates the database (alembic upgrade head), initializes
the seed tables (init-db) and inserts the administrative units and schools
which the fixture spreadsheets refer to. The fixtures live in
tests/data/stat/ - they have the same structure as the production files
in the 2026/ directory but only a few rows. Everything imported is deleted
on teardown.
"""

import os
import subprocess
import sys

from collections import OrderedDict
from pathlib import Path

import pytest

from sqlalchemy import select, delete
from sqlalchemy.orm import Session

import csv_importer
from csv_importer.db import get_db_engine
from csv_importer.db_actions import insert_or_update_object
from csv_importer.db_manage import init_db
from csv_importer.db_models import (
    Region, Municipality, Place, School, StatSubject,
    StatSnapshot, StatData, StatSnapshotStat, StatSnapshotStatDimension,
    NOT_APPLICABLE,
)
from csv_importer.import_stat import import_stat


DB_URL = os.environ.get('DB_URL')

pytestmark = pytest.mark.skipif(
    not DB_URL,
    reason='DB_URL must be set',
)


DATA_DIR = Path(__file__).parent / 'data' / 'stat'
SCHEMAS = Path(csv_importer.__file__).parent / 'stat_schemas'

# fixture files with the same structure as the 2026/ spreadsheets
FILE_SCHOOLS = DATA_DIR / 'Spr_Br_Paral_Br_Stds_K1_2026.xlsx'
FILE_NAZN = DATA_DIR / 'Spr_Nazn_Shtat.xlsx'
FILE_OOP = DATA_DIR / 'Spr_staf_OOP.xlsx'

SCHOOLS_SCHOOLS = SCHEMAS / 'spr_br_paral_br_stds_2026.yaml'
SCHEMA_NAZN = SCHEMAS / 'spr_nazn_shtat_2026.yaml'
SCHEMA_OOP = SCHEMAS / 'spr_staf_oop_2026.yaml'

# schools asserted on below (Банско institutions from the spreadsheets)
SCHOOL_PG = '102004'      # Професионална лесотехническа гимназия, Банско
SCHOOL_KG = '100101'      # Детска градина "Здравец", Банско
TEST_SCHOOL_IDS = [SCHOOL_PG, SCHOOL_KG]


@pytest.fixture(scope='session', autouse=True)
def e2e_db():
    alembic_ini_dir = Path(csv_importer.__file__).parent
    env = os.environ.copy()
    env['DB_URL'] = DB_URL
    subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', 'head'],
        cwd=alembic_ini_dir, env=env, check=True,
        capture_output=True,
    )

    init_db()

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
        ]:
            insert_or_update_object(session, table, id_col, values)
        for school_id, name in [
            (SCHOOL_PG, 'Професионална лесотехническа гимназия "Никола Йонков Вапцаров"'),
            (SCHOOL_KG, 'Детска градина "Здравец"'),
        ]:
            insert_or_update_object(session, School, School.c.id, OrderedDict([
                (School.c.id, school_id),
                (School.c.name, name),
                (School.c.place_id, 'e2e-bansko-grad-Банско'),
            ]))
        session.commit()

    yield

    with Session(db) as session:
        session.execute(delete(StatData))
        session.execute(delete(StatSnapshotStatDimension))
        session.execute(delete(StatSnapshotStat))
        session.execute(delete(StatSnapshot))
        session.execute(delete(School).where(School.c.id.in_(TEST_SCHOOL_IDS)))
        session.commit()


def _snapshot_id(session: Session, source_file: str) -> int:
    row = session.execute(
        select(StatSnapshot.c.id).where(StatSnapshot.c.source_file == source_file)
    ).first()
    assert row, f'no snapshot for {source_file}'
    return row[0]


def _stat(session: Session, snapshot_id: int, school_id: str, stat_type: str,
          grade_level: str = NOT_APPLICABLE, subject_name: str = NOT_APPLICABLE) -> int:
    row = session.execute(
        select(StatData.c.value).where(
            StatData.c.snapshot_id == snapshot_id,
            StatData.c.school_id == school_id,
            StatData.c.stat_type_id == stat_type,
            StatData.c.grade_level == grade_level,
            StatData.c.stat_subject_id == select(StatSubject.c.id).where(StatSubject.c.name == subject_name).scalar_subquery(),
        )
    ).first()
    assert row, f'no stat_data row for {school_id} {stat_type} {grade_level} {subject_name}'
    return row[0]


def test_import_all_three_files(e2e_db):
    import_stat(str(FILE_SCHOOLS), str(SCHOOLS_SCHOOLS))
    import_stat(str(FILE_NAZN), str(SCHEMA_NAZN))
    import_stat(str(FILE_OOP), str(SCHEMA_OOP))

    db = get_db_engine()
    with Session(db) as session:
        snapshots = session.execute(select(StatSnapshot)).all()
        assert len(snapshots) == 3
        by_file = {r[StatSnapshot.c.source_file.name]: r for r in snapshots}
        assert by_file['Spr_Br_Paral_Br_Stds_K1_2026.xlsx'][StatSnapshot.c.school_year.name] == '2026/2027'
        assert by_file['Spr_Br_Paral_Br_Stds_K1_2026.xlsx'][StatSnapshot.c.as_of.name] == '22.10.2026'
        assert by_file['Spr_Br_Paral_Br_Stds_K1_2026.xlsx'][StatSnapshot.c.file_title.name].startswith('Списък на училищата')

        snap_schools = _snapshot_id(session, 'Spr_Br_Paral_Br_Stds_K1_2026.xlsx')
        snap_nazn = _snapshot_id(session, 'Spr_Nazn_Shtat.xlsx')
        snap_oop = _snapshot_id(session, 'Spr_staf_OOP.xlsx')

        # values for school 102004 taken directly from the spreadsheets
        assert _stat(session, snap_schools, SCHOOL_PG, 'pedagogical_staff') == 17
        assert _stat(session, snap_schools, SCHOOL_PG, 'classes', 'VIII клас') == 1
        assert _stat(session, snap_schools, SCHOOL_PG, 'students', 'VIII клас') == 21
        assert _stat(session, snap_schools, SCHOOL_PG, 'students', 'IX клас') == 26
        assert _stat(session, snap_schools, SCHOOL_PG, 'students', 'XII клас') == 22
        # kindergarten 100101: staff=35, all grades 0, cdo 0; with the default
        # per_row zero handling the zero cells are stored because the school
        # row is not all-zero
        assert _stat(session, snap_schools, SCHOOL_KG, 'pedagogical_staff') == 35
        assert _stat(session, snap_schools, SCHOOL_KG, 'students', 'I клас') == 0
        assert _stat(session, snap_schools, SCHOOL_KG, 'cdo_groups') == 0
        # staff by subject from Spr_Nazn_Shtat (snapshot 2)
        assert _stat(session, snap_nazn, SCHOOL_PG, 'pedagogical_staff', subject_name='Английски език') == 2
        assert _stat(session, snap_nazn, SCHOOL_PG, 'pedagogical_staff', subject_name='Български език и литература') == 1
        # staff by subject and grade from Spr_staf_OOP (snapshot 3)
        assert _stat(session, snap_oop, SCHOOL_PG, 'pedagogical_staff', grade_level='VIII клас', subject_name='Математика') == 1

        # snapshot content is registered
        reg = session.execute(
            select(StatSnapshotStatDimension.c.stat_type_id, StatSnapshotStatDimension.c.dimension_id)
            .where(StatSnapshotStatDimension.c.snapshot_id == snap_oop)
        ).all()
        assert sorted(reg) == [('pedagogical_staff', 'grade'), ('pedagogical_staff', 'subject')]

        count_before = session.execute(select(StatData.c.id)).all()

    # re-importing the same file must not create new rows (upsert, idempotent)
    import_stat(str(FILE_SCHOOLS), str(SCHOOLS_SCHOOLS))
    with Session(db) as session:
        count_after = session.execute(select(StatData.c.id)).all()
        assert len(count_after) == len(count_before)
