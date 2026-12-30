"""
Imports school statistics from the official spreadsheets into the stat_*
tables (stat_data, stat_snapshot, stat_snapshot_stat,
stat_snapshot_stat_dimension).

The import is driven by a YAML schema file (see csv_importer/stat_schemas/
for examples and REFERENCE_SCHEMA.yaml for all possible options). Each row
of the spreadsheet describes one school (optionally one school + grade); only
the school id (НЕИСПУО code) is taken from the row.

Behaviour:
* re-running the import with the same file reuses the stat_snapshot row and
  updates the stat_data values in place (upsert on the unique index)
* rows whose school id is not in the school table are skipped and logged
* an unknown grade or subject label is a hard error
* zero values are handled per options.skip_zero_values
  (per_cell | per_row | never, default per_row)
"""

import os
import re
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from typing import Literal, Optional

import msgspec
import polars as pl
from openpyxl import load_workbook
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from .db import get_db_engine
from .db_actions import insert_or_update_object, ImportAction
from .db_models import (
    StatSnapshot, StatGradeLevel, StatSubject, School,
    StatSnapshotStat, StatSnapshotStatDimension, StatData, NOT_APPLICABLE, EDIT_STAMP
)
from .stat_seed import GRADE_VALUE_MAP, STAT_SUBJECT_ALIASES, normalize_label, normalize_subject_label
from .runtime import getLogger, is_dry_run, edit_stamp


logger = getLogger(__name__)


def col_letter_to_index(letter: str) -> int:
    """Converts an Excel column letter ('A', 'R', 'AT') to a 0-based index."""
    idx = 0
    for ch in letter.upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


_COL_LETTER_RE = re.compile(r'^[A-Za-z]+$')


def _check_col_letter(value: str, path: str):
    if not _COL_LETTER_RE.match(value):
        raise ValueError(f'{path} must be an Excel column letter, got {value!r}.')


class SchemaStatDimension(msgspec.Struct, forbid_unknown_fields=True):
    """One entry of a stat's dimensions[]: where the dimension value comes from."""
    name: str
    source: Literal['header', 'column']
    row: Optional[int] = None      # header source: 1-based header row
    merged: bool = False             # header source: resolve via merged-cell ranges
    column: Optional[str] = None      # column source: Excel letter of the data column

    def __post_init__(self):
        if self.source == 'header':
            if self.row is None:
                raise ValueError('a header dimension requires `row`.')
        else:
            if self.column is None:
                raise ValueError('a column dimension requires `column`.')
            _check_col_letter(self.column, 'dimension.column')


class SchemaStat(msgspec.Struct, forbid_unknown_fields=True):
    """One entry of stats[]: a stat type, the columns holding its values, its dimensions."""
    stat_type: str
    columns: list[str]
    dimensions: list[SchemaStatDimension] = msgspec.field(default_factory=list)

    def __post_init__(self):
        if not self.columns:
            raise ValueError('columns must be a non-empty list.')
        for col in self.columns:
            _check_col_letter(col, 'columns entry')


class SchemaTitle(msgspec.Struct, forbid_unknown_fields=True):
    """The title section: which row holds the file title and how to extract
    school_year / as_of from it."""
    row: int
    school_year_pattern: str
    as_of_pattern: Optional[str] = None

    def __post_init__(self):
        for key in ('school_year_pattern', 'as_of_pattern'):
            pattern = getattr(self, key)
            if pattern is None:
                continue
            try:
                compiled = re.compile(pattern)
            except re.error as e:
                raise ValueError(f'title.{key} is not a valid regex: {e}')
            if compiled.groups != 1:
                raise ValueError(f'title.{key} must have exactly one capture group.')


class SchemaOptions(msgspec.Struct, forbid_unknown_fields=True):
    skip_zero_values: Literal['per_cell', 'per_row', 'never'] = 'per_row'


class StatSchema(msgspec.Struct, forbid_unknown_fields=True):
    """Root of a stat import schema file (see csv_importer/stat_schemas/)."""
    name: str
    title: SchemaTitle
    data_start_row: int
    school_id_column: str
    stats: list[SchemaStat]
    description: Optional[str] = None
    options: SchemaOptions = msgspec.field(default_factory=SchemaOptions)

    def __post_init__(self):
        if self.data_start_row < 1:
            raise ValueError('data_start_row must be >= 1.')
        if not self.stats:
            raise ValueError('stats must be a non-empty list.')
        _check_col_letter(self.school_id_column, 'school_id_column')


def load_schema(schema_path: str) -> StatSchema:
    """Loads and validates a YAML stat schema; raises ValueError on any problem."""
    if not os.path.exists(schema_path):
        raise ValueError(f'Schema filepath {schema_path} does not exist.')
    with open(schema_path, 'rb') as f:
        return msgspec.yaml.decode(f.read(), type=StatSchema)


def _to_int(value) -> Optional[int]:
    """Parses a spreadsheet cell to int; None/empty/non-numeric -> None."""
    if value is None:
        return None
    if isinstance(value, float):
        return int(value) if value.is_integer() else None
    if isinstance(value, int):
        return value
    s = str(value).strip()
    if not s:
        return None
    try:
        return int(float(s))
    except ValueError:
        return None


def _norm_school_id(value) -> Optional[str]:
    v = _to_int(value)
    return str(v) if v is not None else None


def _read_excel(excel_path: str) -> pl.DataFrame:
    if not os.path.exists(excel_path):
        raise ValueError(f'Filepath {excel_path} does not exist.')
    df = pl.read_excel(excel_path, engine='openpyxl', has_header=False)
    df.columns = [f'c{i}' for i in range(df.width)]
    return df


def _header_labels(wb, row: int) -> dict:
    """
    Returns {(col_index_0based): label} for the given 1-based header row of
    the workbook wb, resolving merged cells: every column covered by a merged
    range gets the range's label.

    Example: if row 2 of the sheet has 'I клас' merged over R2:S2 and
    'II клас' merged over T2:U2, then _header_labels(wb, 2) returns
    {17: 'I клас', 18: 'I клас', 19: 'II клас', 20: 'II клас', ...}
    (17 = column R, 0-based).
    """
    ws = wb.active
    labels = {}
    for rng in ws.merged_cells.ranges:
        if rng.min_row <= row <= rng.max_row:
            label = ws.cell(row=rng.min_row, column=rng.min_col).value
            for c in range(rng.min_col, rng.max_col + 1):
                labels[c - 1] = label
    for c in range(1, ws.max_column + 1):
        if c - 1 not in labels:
            labels[c - 1] = ws.cell(row=row, column=c).value
    return labels


def _extract_title(df: pl.DataFrame, title_cfg: SchemaTitle) -> str:
    row = df.row(title_cfg.row - 1, named=False)
    for cell in row:
        if cell is not None and str(cell).strip():
            return str(cell).strip()
    return ''


def _apply_pattern(text: str, pattern: Optional[str]) -> Optional[str]:
    if not pattern:
        return None
    m = re.search(pattern, text)
    return m.group(1) if m else None


def _upsert_snapshot(session: Session, schema: StatSchema, excel_path: str, df: pl.DataFrame) -> int:
    title_cfg = schema.title
    file_title = _extract_title(df, title_cfg)
    school_year = _apply_pattern(file_title, title_cfg.school_year_pattern)
    if not school_year:
        raise ValueError(f'Could not extract school_year from the file title: {file_title!r}')
    as_of = _apply_pattern(file_title, title_cfg.as_of_pattern)
    source_file = os.path.basename(excel_path)

    insert_or_update_object(session, StatSnapshot, [StatSnapshot.c.school_year, StatSnapshot.c.source_file], OrderedDict([
        (StatSnapshot.c.school_year, school_year),
        (StatSnapshot.c.source_file, source_file),
        (StatSnapshot.c.as_of, as_of),
        (StatSnapshot.c.file_title, file_title),
    ]))
    row = session.execute(
        select(StatSnapshot.c.id).where(
            StatSnapshot.c.school_year == school_year,
            StatSnapshot.c.source_file == source_file
        )
    ).first()
    snapshot_id = row[0]
    logger.info('Snapshot: id=%s school_year=%s as_of=%s source_file=%s', snapshot_id, school_year, as_of, source_file)
    return snapshot_id


def _register_snapshot_stats(session: Session, schema: StatSchema, snapshot_id: int):
    for stat in schema.stats:
        stat_type_id = stat.stat_type
        insert_or_update_object(session, StatSnapshotStat, [StatSnapshotStat.c.snapshot_id, StatSnapshotStat.c.stat_type_id], OrderedDict([
            (StatSnapshotStat.c.snapshot_id, snapshot_id),
            (StatSnapshotStat.c.stat_type_id, stat_type_id),
        ]))
        for dim in stat.dimensions:
            insert_or_update_object(session, StatSnapshotStatDimension, [StatSnapshotStatDimension.c.snapshot_id, StatSnapshotStatDimension.c.stat_type_id, StatSnapshotStatDimension.c.dimension_id], OrderedDict([
                (StatSnapshotStatDimension.c.snapshot_id, snapshot_id),
                (StatSnapshotStatDimension.c.stat_type_id, stat_type_id),
                (StatSnapshotStatDimension.c.dimension_id, dim.name),
            ]))


def _load_dimension_lookups(session: Session) -> tuple[set, dict, int]:
    """Returns (grade_levels, stat_subject name->id map, sentinel subject id)."""
    grade_levels = {r[0] for r in session.execute(select(StatGradeLevel.c.grade_level))}
    subject_map = {r[1]: r[0] for r in session.execute(select(StatSubject.c.id, StatSubject.c.name))}
    sentinel_id = subject_map[NOT_APPLICABLE]
    return grade_levels, subject_map, sentinel_id


@dataclass
class StatRecord:
    """One stat_data row to upsert (snapshot_id is the same for a whole import run)."""
    school_id: str
    stat_type_id: str
    grade_level: str
    stat_subject_id: int
    value: int


def _upsert_stat_data(session: Session, snapshot_id: int, records: list) -> dict:
    """
    Bulk-upserts stat_data records on the ix_stat_data_unique unique index.
    records: list of StatRecord. Returns counts per ImportAction.
    """
    counts = defaultdict(int)
    if not records:
        return counts
    if is_dry_run():
        counts[ImportAction.Insert] = len(records)
        return counts
    chunk = 5000
    for i in range(0, len(records), chunk):
        batch = [
            {
                'snapshot_id': snapshot_id,
                'school_id': r.school_id,
                'stat_type_id': r.stat_type_id,
                'grade_level': r.grade_level,
                'stat_subject_id': r.stat_subject_id,
                'value': r.value,
                EDIT_STAMP: edit_stamp(),
            }
            for r in records[i:i + chunk]
        ]
        stmt = pg_insert(StatData).values(batch)
        stmt = stmt.on_conflict_do_update(
            index_elements=[
                'snapshot_id', 'school_id', 'stat_type_id', 'grade_level', 'stat_subject_id'
            ],
            set_={'value': stmt.excluded.value, EDIT_STAMP: stmt.excluded.edit_stamp}
        )
        session.execute(stmt)
        counts[ImportAction.Insert] += len(batch)
    session.commit()
    return counts


def _resolve_dimension(dim: SchemaStatDimension, header_labels: dict, stat_col_idx: int, stat_row, subject_map: dict, grade_levels: set) -> tuple[str, Optional[int]]:
    """
    Resolves one dimension for one stat column/data row.

    Args:
        dim: the dimension declaration from the schema (a SchemaStatDimension),
            e.g. name='grade', source='header', row=2, merged=True or
            name='grade', source='column', column='F'.
        header_labels: {col_idx_0based: header cell value} for the header row
            referenced by the dimension; only used when dim.source == 'header'.
        stat_col_idx: 0-based index of the stat column being processed; selects
            the header label for header-source dimensions.
        stat_row: one data row of the spreadsheet (tuple of cell values); only
            used when dim.source == 'column' to read the dimension value
            from the data cell at dim.column.
        subject_map: {stat_subject.name: stat_subject.id} lookup for resolving
            subject labels to stat_subject ids.
        grade_levels: set of valid stat_grade_level values, for validating
            grade labels.

    Returns:
        (grade_level_label, stat_subject_id) - exactly one is not None: the
        grade label for a 'grade' dimension, the stat_subject id for a
        'subject' dimension.

    Raises:
        ValueError: if the resolved label/value is not a known grade or subject.
    """
    name = dim.name
    if dim.source == 'header':
        raw = header_labels.get(stat_col_idx)
        label = normalize_label(raw) if raw is not None else ''
        if name == 'grade':
            if label not in grade_levels:
                raise ValueError(f'Unknown grade label {label!r} (column index {stat_col_idx}). Update stat_seed.DEFAULT_GRADE_LEVELS.')
            return label, None
        else:
            label = normalize_subject_label(label)
            label = STAT_SUBJECT_ALIASES.get(label, label)
            if label not in subject_map:
                raise ValueError(f'Unknown subject label {label!r} (column index {stat_col_idx}). Update stat_seed.DEFAULT_STAT_SUBJECTS.')
            return None, subject_map[label]
    else:  # source == 'column': value from a data cell of the row, mapped in code
        raw = stat_row[col_letter_to_index(dim.column)]
        key = str(_to_int(raw))
        if name == 'grade':
            label = GRADE_VALUE_MAP.get(key)
            if label is None or label not in grade_levels:
                raise ValueError(f'Unknown grade value {raw!r} in column {dim.column}; mapped to {label!r}.')
            return label, None
        raise ValueError(f'Column-source dimension is only supported for grade, got {name!r}.')


def import_stat(excel_path: str, schema_path: str):
    """
    Imports the spreadsheet excel_path into the stat_* tables, following the
    YAML schema schema_path. Prints a summary of the import to the logs.
    """
    schema = load_schema(schema_path)
    data_start_row = schema.data_start_row
    df = _read_excel(excel_path)
    data = df.slice(data_start_row - 1)

    school_col_idx = col_letter_to_index(schema.school_id_column)
    skip_zero = schema.options.skip_zero_values

    # header labels per dimension (row -> {col_idx: label}); the workbook is
    # loaded once and reused for all header rows
    header_cache: dict = {}
    wb = load_workbook(excel_path, data_only=True)
    try:
        for stat in schema.stats:
            for dim in stat.dimensions:
                if dim.source == 'header' and dim.row not in header_cache:
                    header_cache[dim.row] = _header_labels(wb, dim.row)
    finally:
        wb.close()

    db = get_db_engine()
    with Session(db) as session:
        snapshot_id = _upsert_snapshot(session, schema, excel_path, df)
        _register_snapshot_stats(session, schema, snapshot_id)
        grade_levels, subject_map, sentinel_id = _load_dimension_lookups(session)
        known_schools = {r[0] for r in session.execute(select(School.c.id))}

        all_records = []
        skipped_schools = 0
        zero_skipped = 0
        rows_read = 0

        for row in data.iter_rows(named=False):
            rows_read += 1
            school_id = _norm_school_id(row[school_col_idx])
            if not school_id or school_id not in known_schools:
                skipped_schools += 1
                logger.warning('Skipping row %s: unknown school id %r', rows_read, row[school_col_idx])
                continue

            records = []  # list of StatRecord for this spreadsheet row
            for stat in schema.stats:
                stat_type_id = stat.stat_type
                dims = stat.dimensions
                for letter in stat.columns:
                    stat_col_idx = col_letter_to_index(letter)
                    grade_level = NOT_APPLICABLE
                    stat_subject_id = sentinel_id
                    for dim in dims:
                        g, s = _resolve_dimension(dim, header_cache.get(dim.row, {}), stat_col_idx, row, subject_map, grade_levels)
                        grade_level = g if g is not None else grade_level
                        stat_subject_id = s if s is not None else stat_subject_id
                    value = _to_int(row[stat_col_idx])
                    if value is None:
                        continue
                    records.append(StatRecord(school_id, stat_type_id, grade_level, stat_subject_id, value))

            if skip_zero == 'per_cell':
                zero_skipped += sum(1 for r in records if r.value == 0)
                records = [r for r in records if r.value != 0]
            elif skip_zero == 'per_row':
                if records and all(r.value == 0 for r in records):
                    zero_skipped += len(records)
                    records = []

            all_records.extend(records)

        ops_counts = _upsert_stat_data(session, snapshot_id, all_records)

    logger.info(
        'import-stat done: schema=%s file=%s rows_read=%s skipped_unknown_school=%s '
        'zero_skipped=%s stat_data_written=%s',
        schema.name, excel_path, rows_read, skipped_schools, zero_skipped,
        ops_counts[ImportAction.Insert],
    )
