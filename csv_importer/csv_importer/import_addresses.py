"""
Imports the official list of kindergartens and schools with their addresses
(the "Adresi_DG_Uchilishta" xlsx spreadsheet) into the database.

Each row of the spreadsheet describes one address (building) of a school.
Schools are matched by their НЕИСПУО code (school.id). Places are resolved
by name via try_find_place; if the place of a school cannot be found in the
database, the whole school is skipped with a warning - no places are created
by this import.
"""

import difflib
import math
import os
import re

from collections import OrderedDict, defaultdict
from typing import Optional

import polars as pl

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from .db import get_db_engine
from .db_actions import insert_or_update_object, ImportAction
from .db_models import School, SchoolAddress, Place, Municipality, Region
from .import_csv import try_find_place
from .runtime import getLogger


logger = getLogger(__name__)


# If the similarity between the school name in the database and the name in
# the spreadsheet is below this threshold, a warning is logged and the name
# in the database is kept unchanged.
NAME_SIMILARITY_THRESHOLD = 0.8

MAIN_ADDRESS_NAME = 'Основен адрес'

# Column names in the loaded dataframe - the spreadsheet is read without a
# header (rows 1-4 are the title and the multi-row header), so polars
# autogenerates the names column_0 ... column_14, which are renamed to c0..c14
COL_NEISPUO = 'c0'
COL_NAME = 'c1'
COL_INSTITUTION_TYPE = 'c2'
COL_DETAILED_TYPE = 'c3'
COL_FUNDING_TYPE = 'c4'
COL_FUNDED_BY = 'c5'
COL_ADDRESS_NAME = 'c6'
COL_BUILDING_TYPE = 'c7'
COL_CADASTRAL_CODE = 'c8'
COL_LATITUDE = 'c9'
COL_LONGITUDE = 'c10'
COL_REGION = 'c11'
COL_MUNICIPALITY = 'c12'
COL_PLACE = 'c13'
COL_ADDRESS = 'c14'


def _clean(value) -> Optional[str]:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    value = str(value).strip()
    return value if value else None


def _load_addresses(path: str) -> pl.DataFrame:
    if not os.path.exists(path):
        raise ValueError(f'Filepath {path} does not exist.')
    # the openpyxl engine reads the whole sheet; rows 1-4 are the title and
    # the multi-row header, so data starts at row 5; the numeric filter also
    # drops the trailing empty row
    df = pl.read_excel(path, engine='openpyxl', has_header=False)
    df.columns = [f'c{i}' for i in range(df.width)]
    df = df.slice(4).filter(pl.col(COL_NEISPUO).cast(pl.Float64, strict=False).is_not_null())
    return df


def _normalize_name(name: str) -> str:
    s = name.lower()
    for q in ('"', '„', '“', '”'):
        s = s.replace(q, '')
    s = re.sub(r'[^a-zа-я0-9 ]', ' ', s)
    return ' '.join(s.split())


def _quoted_segment(name: str) -> Optional[str]:
    m = re.search(r'["„“]([^"“”]+)["”]', name)
    return m.group(1).strip() if m else None


def name_similarity(name_a: str, name_b: str) -> float:
    """
    Similarity ratio in [0, 1] between two school names. If both names
    contain a quoted segment, only the quoted segments are compared,
    otherwise the full normalized names are compared.
    """
    quoted_a = _quoted_segment(name_a)
    quoted_b = _quoted_segment(name_b)
    if quoted_a and quoted_b:
        return difflib.SequenceMatcher(None, _normalize_name(quoted_a), _normalize_name(quoted_b)).ratio()
    return difflib.SequenceMatcher(None, _normalize_name(name_a), _normalize_name(name_b)).ratio()


def _cadastral_suffix(cadastral_code: Optional[str]) -> Optional[int]:
    """
    The right-most dot-separated part of a cadastre id, if the id has at
    least two dot-separated parts and the right-most one is a number
    (e.g. "56126.601.563.2" -> 2, "сос04279.627.16.3.2" -> 2). Ids in any
    other format (including letter-prefixed ones without dots) return None.
    """
    if not cadastral_code:
        return None
    parts = cadastral_code.split('.')
    if len(parts) < 2:
        return None
    try:
        return int(parts[-1])
    except ValueError:
        return None


def _pick_main_address(rows: list[dict]) -> dict:
    """
    Picks the main address row of a school. Rows named "Основен адрес" are
    the candidates; if there is no such row, all rows of the school are
    candidates (a warning is logged when there are several "Основен адрес"
    rows or none).

    If at least two candidates have dot-separated numeric cadastre ids with
    different right-most numbers, the one with the lowest number is the main
    address. Otherwise the first candidate with coordinates is used, or the
    first candidate if none has coordinates.
    """
    main = [r for r in rows if (r['address_name'] or '').strip() == MAIN_ADDRESS_NAME]
    if not main:
        logger.debug('No "%s" row for school %s', MAIN_ADDRESS_NAME, rows[0]['neispuo'])
    elif len(main) > 1:
        logger.debug('Multiple "%s" rows for school %s', MAIN_ADDRESS_NAME, rows[0]['neispuo'])
    candidates = main or rows

    with_suffix = [(r, s) for r in candidates if (s := _cadastral_suffix(r.get('cadastral_code'))) is not None]
    suffixes = {s for _, s in with_suffix}
    if len(suffixes) > 1:
        lowest = min(suffixes)
        chosen = next(r for r, s in with_suffix if s == lowest)
        logger.verbose_info('School %s: main address chosen by cadastral suffix %d', rows[0]['neispuo'], lowest)
        return chosen

    with_coords = [r for r in candidates if r['latitude'] and r['longitude']]
    return (with_coords or candidates)[0]


def _resolve_place(session: Session, row: dict) -> Optional[str]:
    return try_find_place(session, row['place'], row['municipality'], row['region'])


def _import_school(session: Session, school_id: str, rows: list[dict], ops_counts: dict) -> None:
    main = _pick_main_address(rows)

    main_place_id = _resolve_place(session, main)
    if not main_place_id:
        logger.warning(
            'Cannot find in the database the place %s/%s/%s for school %s, skipping the school',
            main['region'], main['municipality'], main['place'], school_id
        )
        ops_counts[ImportAction.Failed] += 1
        return

    # resolve places for all address rows; rows without a resolvable place
    # are skipped with a warning, because school_address.place_id is not null
    for row in rows:
        if row is main:
            row['place_id'] = main_place_id
        else:
            row['place_id'] = _resolve_place(session, row)
            if not row['place_id']:
                logger.warning(
                    'Cannot find in the database the place %s/%s/%s for address "%s" of school %s, skipping the address',
                    row['region'], row['municipality'], row['place'], row['address_name'], school_id
                )
                ops_counts[ImportAction.Failed] += 1

    existing = session.execute(
        select(School.c.id, School.c.name, School.c.place_id).where(School.c.id == school_id)
    ).first()

    school_values = OrderedDict([
        (School.c.id, school_id),
        (School.c.place_id, main_place_id),
        (School.c.longitude, main['longitude']),
        (School.c.latitude, main['latitude']),
        (School.c.institution_type, main['institution_type']),
        (School.c.detailed_type, main['detailed_type']),
        (School.c.funding_type, main['funding_type']),
        (School.c.funded_by, main['funded_by']),
    ])

    if existing is None:
        school_values[School.c.name] = main['name']
        action = insert_or_update_object(session, School, School.c.id, school_values)
        ops_counts[action] += 1
    else:
        if existing.place_id != main_place_id:
            db_place = session.execute(
                select(Place.c.name, Municipality.c.name, Region.c.name)
                .join(Municipality, Place.c.municipality_id == Municipality.c.id)
                .join(Region, Municipality.c.region_id == Region.c.id)
                .where(Place.c.id == existing.place_id)
            ).first()
            logger.warning(
                'School %s place mismatch - db: %s/%s/%s (%s), xlsx: %s/%s/%s (%s) - no changes to the school',
                school_id,
                db_place[2], db_place[1], db_place[0], existing.place_id,
                main['region'], main['municipality'], main['place'], main_place_id,
            )
            ops_counts[ImportAction.Skipped] += 1
        else:
            # update the coordinates only if the main address has them, so
            # that existing coordinates are never overwritten with null
            if not (main['latitude'] and main['longitude']):
                school_values.pop(School.c.longitude)
                school_values.pop(School.c.latitude)

            similarity = name_similarity(existing.name, main['name'])
            school_values[School.c.name] = main['name']
            if existing.name != main['name']:
                if similarity < NAME_SIMILARITY_THRESHOLD:
                    logger.warning(
                        'School %s name differs too much (similarity %.2f < %.2f), overriding with the xlsx name: db="%s" xlsx="%s"',
                        school_id, similarity, NAME_SIMILARITY_THRESHOLD, existing.name, main['name']
                    )
                else:
                    logger.info(
                        'School %s name updated: db="%s" -> xlsx="%s"',
                        school_id, existing.name, main['name']
                    )

            action = insert_or_update_object(session, School, School.c.id, school_values)
            ops_counts[action] += 1

    address_id_cols = [SchoolAddress.c.school_id, SchoolAddress.c.name, SchoolAddress.c.address, SchoolAddress.c.cadastral_code, SchoolAddress.c.building_type, SchoolAddress.c.longitude, SchoolAddress.c.latitude]
    seen_addresses = set()
    for row in rows:
        if not row['place_id']:
            continue
        address_key = (row['address_name'] or '', row['address'] or '', row['cadastral_code'] or '', row['building_type'] or '', row['longitude'] or '', row['latitude'] or '')
        if address_key in seen_addresses:
            logger.warning(
                'Duplicate address row for school %s: name="%s" address="%s" - the last row will be used',
                school_id, row['address_name'], row['address']
            )
        seen_addresses.add(address_key)
        values = OrderedDict([
            (SchoolAddress.c.school_id, school_id),
            (SchoolAddress.c.name, row['address_name'] or ''),
            (SchoolAddress.c.building_type, row['building_type'] or ''),
            (SchoolAddress.c.cadastral_code, row['cadastral_code'] or ''),
            (SchoolAddress.c.address, row['address'] or ''),
            (SchoolAddress.c.place_id, row['place_id']),
            (SchoolAddress.c.longitude, row['longitude'] or ''),
            (SchoolAddress.c.latitude, row['latitude'] or ''),
        ])
        action = insert_or_update_object(session, SchoolAddress, address_id_cols, values)
        ops_counts[action] += 1


def import_school_addresses(path: str) -> None:
    """
    Imports the "Adresi_DG_Uchilishta" xlsx spreadsheet: for each school
    (matched by НЕИСПУО code) it updates or inserts the school record and
    imports all of its addresses into the school_address table.
    """
    logger.info('Importing file %s', path)

    df = _load_addresses(path)

    by_school = defaultdict(list)
    for excel_row in df.iter_rows(named=True):
        neispuo = excel_row[COL_NEISPUO]
        row = {
            'neispuo': str(int(float(neispuo))),
            'name': _clean(excel_row[COL_NAME]),
            'institution_type': _clean(excel_row[COL_INSTITUTION_TYPE]),
            'detailed_type': _clean(excel_row[COL_DETAILED_TYPE]),
            'funding_type': _clean(excel_row[COL_FUNDING_TYPE]),
            'funded_by': _clean(excel_row[COL_FUNDED_BY]),
            'address_name': _clean(excel_row[COL_ADDRESS_NAME]),
            'building_type': _clean(excel_row[COL_BUILDING_TYPE]),
            'cadastral_code': _clean(excel_row[COL_CADASTRAL_CODE]),
            'latitude': _clean(excel_row[COL_LATITUDE]),
            'longitude': _clean(excel_row[COL_LONGITUDE]),
            'region': _clean(excel_row[COL_REGION]) or '',
            'municipality': _clean(excel_row[COL_MUNICIPALITY]) or '',
            'place': _clean(excel_row[COL_PLACE]) or '',
            'address': _clean(excel_row[COL_ADDRESS]),
        }
        by_school[row['neispuo']].append(row)

    logger.info('Loaded %d address rows for %d schools', len(df), len(by_school))

    ops_counts: dict[ImportAction, int] = defaultdict(int)

    db: Engine = get_db_engine()
    with Session(db) as session:
        for school_id, rows in by_school.items():
            _import_school(session, school_id, rows, ops_counts)
        session.commit()

    cnt_items = [f'{op.name}: {cnt}' for op, cnt in ops_counts.items()]
    logger.info('Summary of operations: %s', ', '.join(cnt_items))
