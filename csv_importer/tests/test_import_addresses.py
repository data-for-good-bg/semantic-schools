"""
Tests for the import of the "Adresi_DG_Uchilishta" xlsx spreadsheet
(import-school-addresses command).

The unit tests (name similarity, main address selection) run without a
database. The end-to-end test is skipped unless DB_URL is set, e.g.:

    DB_URL=postgresql://postgres:data-for-good@localhost/eddata_e2e \
        uv run pytest tests/test_import_addresses.py -v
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
from csv_importer.db_models import Municipality, Place, Region, School, SchoolAddress
from csv_importer.import_addresses import (
    import_school_addresses, name_similarity, _pick_main_address,
    NAME_SIMILARITY_THRESHOLD,
)


DB_URL = os.environ.get('DB_URL')

pytestmark_e2e = pytest.mark.skipif(not DB_URL, reason='DB_URL must be set')


# ---------------------------------------------------------------- unit tests

def test_name_similarity_identical():
    assert name_similarity('ОУ "Христо Ботев"', 'ОУ "Христо Ботев"') == 1.0


def test_name_similarity_quoted_segment_ignores_type_abbreviation():
    a = 'ОУ "Христо Ботев"'
    b = 'Основно училище "Христо Ботев"'
    assert name_similarity(a, b) >= NAME_SIMILARITY_THRESHOLD


def test_name_similarity_different_schools():
    a = 'Югозападен университет „Неофит Рилски“'
    b = 'Основно училище "Аверкий Попстоянов"'
    assert name_similarity(a, b) < NAME_SIMILARITY_THRESHOLD


def test_name_similarity_case_and_punctuation_insensitive():
    a = 'Частно училище "Класик"'
    b = 'частно училище класик'
    assert name_similarity(a, b) == 1.0


def _row(address_name='Основен адрес', latitude=None, longitude=None, cadastral_code=None):
    return {
        'neispuo': '990001', 'name': 'ОУ "Тест"', 'address_name': address_name,
        'latitude': latitude, 'longitude': longitude, 'cadastral_code': cadastral_code,
    }


def test_pick_main_address_prefers_coordinates():
    rows = [
        _row('Основен адрес'),
        _row('Основен адрес', latitude='42.0', longitude='23.0'),
        _row('Филиал 1', latitude='42.1', longitude='23.1'),
    ]
    main = _pick_main_address(rows)
    assert main['latitude'] == '42.0'


def test_pick_main_address_fallback_to_first_row():
    rows = [_row('Филиал 1'), _row('База 1')]
    main = _pick_main_address(rows)
    assert main['address_name'] == 'Филиал 1'


def test_pick_main_address_no_main_row_prefers_coordinates():
    rows = [
        _row('Филиал 1'),
        _row('База 1', latitude='42.1', longitude='23.1'),
    ]
    main = _pick_main_address(rows)
    assert main['address_name'] == 'База 1'


def test_pick_main_address_multiple_main_rows_without_coords():
    rows = [
        _row('Основен адрес'),
        _row('Основен адрес'),
    ]
    main = _pick_main_address(rows)
    assert main is rows[0]


def test_pick_main_address_lowest_cadastral_suffix_wins():
    rows = [
        _row('Основен адрес', latitude='42.0', longitude='23.0', cadastral_code='56126.601.563.5'),
        _row('Основен адрес', cadastral_code='56126.601.563.2'),
        _row('Основен адрес', cadastral_code='56126.601.563.9'),
    ]
    main = _pick_main_address(rows)
    assert main['cadastral_code'] == '56126.601.563.2'


def test_pick_main_address_cadastral_ignored_when_not_distinguishable():
    # cadastre ids not in dot-separated numeric format -> current logic applies
    rows = [
        _row('Основен адрес', cadastral_code='кв.9 УПИ 7 по плана на Г.Т.'),
        _row('Основен адрес', latitude='42.0', longitude='23.0', cadastral_code='А-4-139'),
    ]
    main = _pick_main_address(rows)
    assert main['latitude'] == '42.0'


def test_cadastral_suffix_letter_prefixed_dotted_id():
    from csv_importer.import_addresses import _cadastral_suffix
    assert _cadastral_suffix('сос04279.627.16.3.2') == 2
    assert _cadastral_suffix('А-4-139') is None
    assert _cadastral_suffix('44а') is None
    assert _cadastral_suffix('кв.9 УПИ 10 по плана на Дрангово') is None
    assert _cadastral_suffix(None) is None
    assert _cadastral_suffix('494') is None


def test_pick_main_address_cadastral_ignored_when_single_suffix():
    rows = [
        _row('Основен адрес', cadastral_code='56126.601.563.2'),
        _row('Основен адрес', latitude='42.0', longitude='23.0'),
    ]
    main = _pick_main_address(rows)
    assert main['latitude'] == '42.0'


# ---------------------------------------------------------------- e2e test

TEST_SCHOOL_NEW = '9900001'
TEST_SCHOOL_EXISTING = '9900002'
TEST_SCHOOL_MISMATCH = '9900003'
TEST_SCHOOL_NO_PLACE = '9900004'
TEST_SCHOOL_NAME_CONFLICT = '9900005'
TEST_SCHOOL_IDS = [
    TEST_SCHOOL_NEW, TEST_SCHOOL_EXISTING, TEST_SCHOOL_MISMATCH,
    TEST_SCHOOL_NO_PLACE, TEST_SCHOOL_NAME_CONFLICT,
]

PLACE_ID = 'e2e-addr-testograd-град-Тестово'
PLACE_ID_2 = 'e2e-addr-testograd2-град-Тестово2'


def _write_xlsx(path: Path) -> None:
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    # rows 1-4 are title/header, data starts at row 5 (as in the real file)
    ws.append(['title'])
    ws.append(['header'])
    ws.append(['header'])
    header = [
        'Код по НЕИСПУО', 'Пълно наименование', 'Вид', 'Детайлен вид',
        'Финансиране', 'Финансира се от', 'Наименование на адрес', 'Тип на сградата',
        'Код от кадастъра', 'ширина', 'дължина', 'Област', 'Община',
        'Населено място', 'Адрес',
    ]
    ws.append(header)
    rows = [
        # new school, two addresses, main address has coordinates
        [9900001, 'ОУ "Тестово училище"', 'неспециализирано', 'основно', 'Общинско', 'община',
         'Основен адрес', 'учебна сграда', '123.1', 42.5, 23.5, 'Тестова област', 'Тестова община', 'Тестово', 'ул. Тестова 1'],
        [9900001, 'ОУ "Тестово училище"', 'неспециализирано', 'основно', 'Общинско', 'община',
         'Филиал 1', 'учебна сграда', '123.2', None, None, 'Тестова област', 'Тестова община', 'Тестово', 'ул. Тестова 2'],
        # existing school, place matches, similar name -> name and coords updated
        [9900002, 'Основно училище "Тестово"', 'неспециализирано', 'основно', 'Общинско', 'община',
         'Основен адрес', 'учебна сграда', '124.1', 42.6, 23.6, 'Тестова област', 'Тестова община', 'Тестово', 'ул. Тестова 3'],
        # existing school, place mismatch -> school unchanged
        [9900003, 'ОУ "Несъответстващо"', 'неспециализирано', 'основно', 'Общинско', 'община',
         'Основен адрес', 'учебна сграда', '125.1', 42.7, 23.7, 'Тестова област2', 'Тестова община2', 'Тестово2', 'ул. Друга 1'],
        # school whose place is not in the database -> skipped entirely
        [9900004, 'ОУ "Ненамирано"', 'неспециализирано', 'основно', 'Общинско', 'община',
         'Основен адрес', 'учебна сграда', '126.1', 42.8, 23.8, 'Несъществуваща', 'Несъществуваща', 'Несъществуващо', 'ул. Никъде 1'],
        # existing school, place matches, but name differs too much -> name kept
        [9900005, 'Професионална гимназия', 'неспециализирано', 'професионална гимназия', 'Общинско', 'община',
         'Основен адрес', 'учебна сграда', '127.1', 42.9, 23.9, 'Тестова област', 'Тестова община', 'Тестово', 'ул. Тестова 5'],
    ]
    for r in rows:
        ws.append(r)
    wb.save(path)


@pytest.fixture(scope='module')
def e2e_db():
    if not DB_URL:
        pytest.skip('DB_URL must be set')
    alembic_ini_dir = Path(csv_importer.__file__).parent
    env = os.environ.copy()
    env['DB_URL'] = DB_URL
    subprocess.run(
        [sys.executable, '-m', 'alembic', 'upgrade', 'head'],
        cwd=alembic_ini_dir, env=env, check=True, capture_output=True,
    )

    db = get_db_engine()
    with Session(db) as session:
        for table, values in [
            (Region, OrderedDict([(Region.c.id, 'e2e-addr-testoblast'), (Region.c.name, 'Тестова област')])),
            (Municipality, OrderedDict([(Municipality.c.id, 'e2e-addr-testobshtina'), (Municipality.c.name, 'Тестова община'), (Municipality.c.region_id, 'e2e-addr-testoblast')])),
            (Place, OrderedDict([(Place.c.id, PLACE_ID), (Place.c.name, 'Тестово'), (Place.c.municipality_id, 'e2e-addr-testobshtina'), (Place.c.type, 'град')])),
            (Region, OrderedDict([(Region.c.id, 'e2e-addr-testoblast2'), (Region.c.name, 'Тестова област2')])),
            (Municipality, OrderedDict([(Municipality.c.id, 'e2e-addr-testobshtina2'), (Municipality.c.name, 'Тестова община2'), (Municipality.c.region_id, 'e2e-addr-testoblast2')])),
            (Place, OrderedDict([(Place.c.id, PLACE_ID_2), (Place.c.name, 'Тестово2'), (Place.c.municipality_id, 'e2e-addr-testobshtina2'), (Place.c.type, 'град')])),
            # pre-existing schools
            (School, OrderedDict([(School.c.id, TEST_SCHOOL_EXISTING), (School.c.name, 'ОУ "Тестово"'), (School.c.place_id, PLACE_ID)])),
            (School, OrderedDict([(School.c.id, TEST_SCHOOL_MISMATCH), (School.c.name, 'ОУ "Старо име"'), (School.c.place_id, PLACE_ID)])),
            (School, OrderedDict([(School.c.id, TEST_SCHOOL_NAME_CONFLICT), (School.c.name, 'ОУ "Напълно различно"'), (School.c.place_id, PLACE_ID)])),
        ]:
            insert_or_update_object(session, table, table.c.id, values)
        session.commit()

    yield

    with Session(db) as session:
        session.execute(delete(SchoolAddress).where(SchoolAddress.c.school_id.in_(TEST_SCHOOL_IDS)))
        session.execute(delete(School).where(School.c.id.in_(TEST_SCHOOL_IDS)))
        session.execute(delete(Place).where(Place.c.id.in_([PLACE_ID, PLACE_ID_2])))
        session.execute(delete(Municipality).where(Municipality.c.id.in_(['e2e-addr-testobshtina', 'e2e-addr-testobshtina2'])))
        session.execute(delete(Region).where(Region.c.id.in_(['e2e-addr-testoblast', 'e2e-addr-testoblast2'])))
        session.commit()


@pytestmark_e2e
def test_import_school_addresses_e2e(tmp_path, e2e_db):
    xlsx = tmp_path / 'adresi_test.xlsx'
    _write_xlsx(xlsx)

    import_school_addresses(str(xlsx))

    db = get_db_engine()
    with Session(db) as session:
        # new school inserted with data from the main address
        new = session.execute(
            select(School.c.name, School.c.longitude, School.c.latitude,
                   School.c.institution_type, School.c.funding_type, Place.c.name)
            .join(Place, School.c.place_id == Place.c.id)
            .where(School.c.id == TEST_SCHOOL_NEW)
        ).first()
        assert new is not None
        assert new[0] == 'ОУ "Тестово училище"'
        assert new[5] == 'Тестово'
        assert new[1] == '23.5'
        assert new[2] == '42.5'
        assert new[3] == 'неспециализирано'
        assert new[4] == 'Общинско'

        # both addresses imported
        addresses = session.execute(
            select(SchoolAddress).where(SchoolAddress.c.school_id == TEST_SCHOOL_NEW)
        ).all()
        assert len(addresses) == 2
        by_name = {a.name: a for a in addresses}
        assert by_name['Основен адрес'].address == 'ул. Тестова 1'
        assert by_name['Основен адрес'].building_type == 'учебна сграда'
        assert by_name['Филиал 1'].address == 'ул. Тестова 2'

        # existing school with matching place: coordinates and name updated
        existing = session.execute(select(School).where(School.c.id == TEST_SCHOOL_EXISTING)).first()
        assert existing.longitude == '23.6'
        assert existing.latitude == '42.6'
        assert existing.name == 'Основно училище "Тестово"'

        # existing school with mismatching place: unchanged
        mismatch = session.execute(select(School).where(School.c.id == TEST_SCHOOL_MISMATCH)).first()
        assert mismatch.name == 'ОУ "Старо име"'
        assert mismatch.place_id == PLACE_ID
        assert mismatch.longitude is None

        # school with unknown place: not imported at all
        no_place = session.execute(select(School).where(School.c.id == TEST_SCHOOL_NO_PLACE)).first()
        assert no_place is None
        no_place_addr = session.execute(
            select(SchoolAddress).where(SchoolAddress.c.school_id == TEST_SCHOOL_NO_PLACE)
        ).all()
        assert no_place_addr == []

        # existing school with matching place but very different name: name is
        # overridden with the xlsx name (logged as warning), coords still updated
        conflict = session.execute(select(School).where(School.c.id == TEST_SCHOOL_NAME_CONFLICT)).first()
        assert conflict.name == 'Професионална гимназия'
        assert conflict.longitude == '23.9'
        assert conflict.latitude == '42.9'
