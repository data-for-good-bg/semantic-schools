"""
Unit tests for the stat import helpers (no database needed).
"""

import pytest

from csv_importer.import_stat import (
    col_letter_to_index, load_schema, _to_int, _norm_school_id,
)
from csv_importer.stat_seed import (
    DEFAULT_GRADE_LEVELS, DEFAULT_STAT_SUBJECTS, DEFAULT_STAT_TYPES,
    DEFAULT_STAT_DIMENSIONS, GRADE_VALUE_MAP, NOT_APPLICABLE,
    normalize_label, normalize_subject_label,
)


def test_col_letter_to_index():
    assert col_letter_to_index('A') == 0
    assert col_letter_to_index('C') == 2
    assert col_letter_to_index('O') == 14
    assert col_letter_to_index('R') == 17
    assert col_letter_to_index('AT') == 45
    assert col_letter_to_index('af') == 31  # case-insensitive


def test_to_int():
    assert _to_int(17) == 17
    assert _to_int(17.0) == 17
    assert _to_int('21') == 21
    assert _to_int(' 8 ') == 8
    assert _to_int(0) == 0
    assert _to_int(None) is None
    assert _to_int('') is None
    assert _to_int('abc') is None
    assert _to_int(2.5) is None


def test_norm_school_id():
    assert _norm_school_id(102004.0) == '102004'
    assert _norm_school_id('100101') == '100101'
    assert _norm_school_id(None) is None


def test_normalize_label():
    assert normalize_label('Немски език \n(101)') == 'Немски език (101)'
    # Cyrillic І is unified with Latin I
    assert normalize_label('І клас') == 'I клас'


def test_normalize_subject_label_strips_bracket_number():
    assert normalize_subject_label('Английски език (100)') == 'Английски език'
    assert normalize_subject_label('Математика\n (2)') == 'Математика'
    assert normalize_subject_label('Чужди езици (2)') == 'Чужди езици'


def test_grade_value_map_covers_all_grades():
    assert sorted(GRADE_VALUE_MAP.keys(), key=int) == [str(i) for i in range(1, 13)]
    for label in GRADE_VALUE_MAP.values():
        assert label in DEFAULT_GRADE_LEVELS


def test_seed_data_integrity():
    # sentinel present in grade levels and stat subjects
    assert NOT_APPLICABLE in DEFAULT_GRADE_LEVELS
    names = [n for n, _ in DEFAULT_STAT_SUBJECTS]
    assert NOT_APPLICABLE in names
    # stat_subject names are unique
    assert len(names) == len(set(names))
    # stat types and dimensions have unique ids
    assert len({i for i, _ in DEFAULT_STAT_TYPES}) == len(DEFAULT_STAT_TYPES)
    assert len({i for i, _, _ in DEFAULT_STAT_DIMENSIONS}) == len(DEFAULT_STAT_DIMENSIONS)


def test_load_schema(tmp_path):
    schema_file = tmp_path / 'schema.yaml'
    schema_file.write_text(
        'name: test\n'
        'description: test schema\n'
        "title: {row: 1, school_year_pattern: 'x (\\d{4})'}\n"
        'data_start_row: 5\n'
        'school_id_column: C\n'
        'stats:\n'
        '  - {stat_type: students, dimensions: [], columns: [O]}\n',
        encoding='utf-8',
    )
    schema = load_schema(str(schema_file))
    assert schema.name == 'test'
    assert schema.stats[0].columns == ['O']
    assert schema.options.skip_zero_values == 'per_row'  # default


def test_load_schema_missing_key(tmp_path):
    schema_file = tmp_path / 'bad.yaml'
    schema_file.write_text('name: test\n', encoding='utf-8')
    with pytest.raises(ValueError, match='missing required field'):
        load_schema(str(schema_file))


def test_load_schema_missing_file():
    with pytest.raises(ValueError, match='does not exist'):
        load_schema('/nonexistent/schema.yaml')


VALID_SCHEMA = (
    'name: test\n'
    'description: test schema\n'
    "title: {row: 1, school_year_pattern: 'x (\\d{4}/\\d{4})'}\n"
    'data_start_row: 5\n'
    'school_id_column: C\n'
    'options: {skip_zero_values: per_row}\n'
    'stats:\n'
    '  - stat_type: students\n'
    '    dimensions:\n'
    '      - {name: grade, source: header, row: 2, merged: true}\n'
    '    columns: [R, S]\n'
    '  - stat_type: pedagogical_staff\n'
    '    dimensions:\n'
    '      - {name: grade, source: column, column: F}\n'
    '    columns: [O]\n'
)


def _write_schema(tmp_path, text):
    schema_file = tmp_path / 'schema.yaml'
    schema_file.write_text(text, encoding='utf-8')
    return str(schema_file)


def test_load_schema_valid(tmp_path):
    schema = load_schema(_write_schema(tmp_path, VALID_SCHEMA))
    assert schema.stats[1].dimensions[0].source == 'column'


@pytest.mark.parametrize('override,match', [
    ('bogus_key: 1\n', 'unknown field'),
    ('options: {skip_zero_values: sometimes}\n', 'Invalid enum value'),
    ('school_id_column: "1C"\n', 'column letter'),
    ('data_start_row: 0\n', 'data_start_row'),
    ("title: {row: 1, school_year_pattern: 'no groups'}\n", 'capture group'),
    ("title: {row: 1, school_year_pattern: '(a)(b)'}\n", 'capture group'),
])
def test_load_schema_invalid(tmp_path, override, match):
    text = VALID_SCHEMA + override
    with pytest.raises(ValueError, match=match):
        load_schema(_write_schema(tmp_path, text))


def test_load_schema_bad_stat_item(tmp_path):
    text = VALID_SCHEMA.replace('columns: [O]', 'columns: [O]\n    bogus: 1')
    with pytest.raises(ValueError, match='unknown field'):
        load_schema(_write_schema(tmp_path, text))


def test_load_schema_bad_dimension(tmp_path):
    # header dimension without row
    text = VALID_SCHEMA.replace('{name: grade, source: header, row: 2, merged: true}',
                                '{name: grade, source: header}')
    with pytest.raises(ValueError, match='requires `row`'):
        load_schema(_write_schema(tmp_path, text))
    # column dimension without column
    text = VALID_SCHEMA.replace('{name: grade, source: column, column: F}',
                                '{name: grade, source: column}')
    with pytest.raises(ValueError, match='requires `column`'):
        load_schema(_write_schema(tmp_path, text))


def test_shipped_schemas_validate():
    from pathlib import Path
    import csv_importer
    schema_dir = Path(csv_importer.__file__).parent / 'stat_schemas'
    for f in sorted(schema_dir.glob('*.yaml')):
        if f.name == 'REFERENCE_SCHEMA.yaml':
            continue  # contains placeholder values, not meant to be loadable
        schema = load_schema(str(f))
        assert schema.name
