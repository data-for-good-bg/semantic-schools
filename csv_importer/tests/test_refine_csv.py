"""
Unit tests for csv_importer.refine_csv.

The input data frames for extract_scores_dataframe mimic the frames produced
by load_json_to_dataframe after column renaming: the school columns have
English names (school_admin_id, region, municipality, place, school) and
subject column names contain a space where the original JSON header had a
newline (e.g. 'Бр.\\nМат(ООП)\\nИ' becomes 'Бр. Мат(ООП) И'). All values are
strings.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from csv_importer.db_models import EXAM_TYPE_MANDATORY, EXAM_TYPE_ELECTIVE, EXAM_TYPE_NOT_APPLICABLE
from csv_importer.models import SubjectItem, get_default_subjects
from csv_importer.refine_csv import (
    C_MUN,
    C_PLACE,
    C_REGION,
    C_SCHOOL_ID,
    C_SCHOOL_NAME,
    _beautify_place_column,
    _fill_empty_mun_and_place,
    _fill_school_id_special_cases,
    _map_subjects,
    _normalize_nvo_subject_columns,
    _nvo_subject_col_to_canonical,
    _refine_data,
    _unify_foreign_region,
    _validate_non_empty_columns,
    _rename_school_columns,
    _expand_subject_column_in_score_dataframe,
    _extract_long_scores_dataframe,
    extract_scores_dataframe,
    load_json_to_dataframe,
)


# All five school-related columns that _rename_school_columns expects and
# renames, with sample values used across tests.
SCHOOL_COLUMNS_BG = ['Област', 'Община', 'Населено място', 'Училище']
SCHOOL_COLUMNS_EN = [C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME]

# ---------------------------------------------------------------------------
# _rename_school_columns / _rename_columns
# ---------------------------------------------------------------------------

def test_rename_school_columns_renames_all_columns() -> None:
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        'Код по НЕИСПУО': ['102004'],
    })

    result = _rename_school_columns(input_df)

    assert set(result.columns) == {C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID}
    assert result.row(0, named=True) == {
        C_REGION: 'София',
        C_MUN: 'Столична',
        C_PLACE: 'София',
        C_SCHOOL_NAME: 'СМГ',
        C_SCHOOL_ID: '102004',
    }


# the school id column names supported by _rename_school_columns,
# add new supported names to this list
SCHOOL_ID_COLUMN_NAMES = ['Код по НЕИСПУО', 'Код по Админ']


@pytest.mark.parametrize('school_id_column', SCHOOL_ID_COLUMN_NAMES)
def test_rename_school_columns_school_id_column(school_id_column: str) -> None:
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        school_id_column: ['102004'],
    })

    result = _rename_school_columns(input_df)

    assert C_SCHOOL_ID in result.columns
    assert result.row(0, named=True)[C_SCHOOL_ID] == '102004'


def test_rename_school_columns_region_variant() -> None:
    input_df = pl.DataFrame({
        'Регион': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        'Код по НЕИСПУО': ['102004'],
    })

    result = _rename_school_columns(input_df)

    assert C_REGION in result.columns
    assert result.row(0, named=True)[C_REGION] == 'София'


def test_rename_school_columns_missing_expected_column_raises() -> None:
    # missing 'Училище' and school id column
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
    })

    with pytest.raises(RuntimeError, match='not found Bulgarian matchings'):
        _rename_school_columns(input_df)


def test_rename_columns_delegates_to_rename_school_columns() -> None:
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        'Код по НЕИСПУО': ['102004'],
        'Бр._БЕЛ(ООП)_З': ['5'],
    })

    result = _refine_data(input_df)

    assert C_REGION in result.columns
    assert C_MUN in result.columns
    assert C_PLACE in result.columns
    assert C_SCHOOL_NAME in result.columns
    assert C_SCHOOL_ID in result.columns
    # subject columns are passed through unchanged
    assert 'Бр._БЕЛ(ООП)_З' in result.columns


# ---------------------------------------------------------------------------
# _fill_empty_mun_and_place
# ---------------------------------------------------------------------------

def test_fill_empty_mun_and_place_fills_empty_strings_with_region() -> None:
    input_df = pl.DataFrame({
        C_REGION: ['София', 'Пловдив'],
        C_MUN: ['', 'Пловдив'],
        C_PLACE: ['', 'Пловдив'],
        C_SCHOOL_NAME: ['РУО София', 'ПГ'],
        C_SCHOOL_ID: ['0', '105201'],
    })

    result = _fill_empty_mun_and_place(input_df)

    assert result.row(0, named=True)[C_MUN] == 'София'
    assert result.row(0, named=True)[C_PLACE] == 'София'
    # non-empty values are kept unchanged
    assert result.row(1, named=True)[C_MUN] == 'Пловдив'
    assert result.row(1, named=True)[C_PLACE] == 'Пловдив'


def test_fill_empty_mun_and_place_fills_nulls_with_region() -> None:
    input_df = pl.DataFrame({
        C_REGION: ['София'],
        C_MUN: [None],
        C_PLACE: [None],
    })

    result = _fill_empty_mun_and_place(input_df)

    assert result.row(0, named=True)[C_MUN] == 'София'
    assert result.row(0, named=True)[C_PLACE] == 'София'


def test_refine_data_fills_empty_mun_and_place() -> None:
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': [''],
        'Населено място': [''],
        'Училище': ['РУО София'],
        'Код по НЕИСПУО': ['0'],
    })

    result = _refine_data(input_df)

    assert result.row(0, named=True)[C_MUN] == 'София'
    assert result.row(0, named=True)[C_PLACE] == 'София'


# ---------------------------------------------------------------------------
# _validate_non_empty_columns
# ---------------------------------------------------------------------------

VALID_SCHOOL_COLUMNS = {
    C_REGION: 'София',
    C_MUN: 'Столична',
    C_PLACE: 'София',
    C_SCHOOL_NAME: 'СМГ',
    C_SCHOOL_ID: '102004',
}


def test_validate_non_empty_columns_passes_on_non_empty_values() -> None:
    input_df = pl.DataFrame({col: [value] for col, value in VALID_SCHOOL_COLUMNS.items()})

    _validate_non_empty_columns(input_df)  # should not raise


@pytest.mark.parametrize('empty_col', [C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID])
def test_validate_non_empty_columns_raises_on_empty_column(empty_col: str) -> None:
    input_df = pl.DataFrame({
        col: ['' if col == empty_col else value]
        for col, value in VALID_SCHOOL_COLUMNS.items()
    })

    with pytest.raises(RuntimeError) as exc_info:
        _validate_non_empty_columns(input_df)

    assert f'Column {empty_col}' in str(exc_info.value)


def test_validate_non_empty_columns_raises_on_null_values() -> None:
    input_df = pl.DataFrame({
        col: [None if col == C_REGION else value]
        for col, value in VALID_SCHOOL_COLUMNS.items()
    })

    with pytest.raises(RuntimeError) as exc_info:
        _validate_non_empty_columns(input_df)

    assert f'Column {C_REGION}' in str(exc_info.value)


def test_validate_non_empty_columns_raises_on_whitespace_only_values() -> None:
    input_df = pl.DataFrame({
        col: ['   ' if col == C_MUN else value]
        for col, value in VALID_SCHOOL_COLUMNS.items()
    })

    with pytest.raises(RuntimeError) as exc_info:
        _validate_non_empty_columns(input_df)

    assert f'Column {C_MUN}' in str(exc_info.value)


def test_refine_data_raises_on_empty_region() -> None:
    # the non-empty columns validation runs at the end of _refine_data
    input_df = pl.DataFrame({
        'Област': [''],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        'Код по НЕИСПУО': ['102004'],
    })

    with pytest.raises(RuntimeError) as exc_info:
        _refine_data(input_df)

    assert f'Column {C_REGION}' in str(exc_info.value)


# ---------------------------------------------------------------------------
# _fill_school_id_special_cases
# ---------------------------------------------------------------------------

def test_fill_school_id_special_cases_fills_ruo_ids() -> None:
    input_df = pl.DataFrame({
        C_REGION: ['Велико Търново', 'Пазарджик', 'София', 'София'],
        C_MUN: ['Велико Търново', 'Пазарджик', 'Столична', 'Столична'],
        C_PLACE: ['Велико Търново', 'Пазарджик', 'София', 'София'],
        C_SCHOOL_NAME: ['РУО Велико Търново', 'РУО Пазарджик', 'СМГ', 'РУО София'],
        C_SCHOOL_ID: ['', None, '102004', ''],
    })

    result = _fill_school_id_special_cases(input_df)

    assert result[C_SCHOOL_ID].to_list() == ['3400', '1300', '102004', '']


def test_refine_data_fills_school_id_special_cases() -> None:
    # mimics a dzi-2017 РУО row: no municipality, place and school id
    input_df = pl.DataFrame({
        'Област': ['Велико Търново'],
        'Община': [''],
        'Населено място': [''],
        'Училище': ['РУО Велико Търново'],
        'Код по НЕИСПУО': [''],
    })

    result = _refine_data(input_df)

    row = result.row(0, named=True)
    # the place is filled from the region and then beautified
    assert row[C_PLACE] == 'Велико Търново'
    assert row[C_SCHOOL_ID] == '3400'


# ---------------------------------------------------------------------------
# _unify_foreign_region
# ---------------------------------------------------------------------------

def test_unify_foreign_region_unifies_chuzhbina_variations() -> None:
    input_df = pl.DataFrame({
        C_REGION: ['ЧУЖБИНА', 'чужбина', 'софия', None],
        C_MUN: ['Чужбина - чужбина', 'СТОЛИЧНА', 'столична', 'Пловдив'],
        C_PLACE: ['Чужбина', 'София', 'София', 'Пловдив'],
    })

    result = _unify_foreign_region(input_df)

    assert result[C_REGION].to_list() == ['Чужбина', 'Чужбина', 'София', None]
    assert result[C_MUN].to_list() == ['Чужбина', 'Столична', 'Столична', 'Пловдив']
    # place column is not touched
    assert result[C_PLACE].to_list() == ['Чужбина', 'София', 'София', 'Пловдив']


def test_refine_data_unifies_foreign_region() -> None:
    input_df = pl.DataFrame({
        'Област': ['чужбина'],
        'Община': ['ЧУЖБИНА'],
        'Населено място': ['Чужбина'],
        'Училище': ['140. училище'],
        'Код по НЕИСПУО': ['1400001'],
    })

    result = _refine_data(input_df)

    row = result.row(0, named=True)
    assert row[C_REGION] == 'Чужбина'
    assert row[C_MUN] == 'Чужбина'


# ---------------------------------------------------------------------------
# _beutify_place_column
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    'place_value, expected',
    [
        ('ГР.СОФИЯ,КВ.ГОРНА БАНЯ', 'гр. София'),
        ('с.баня', 'с. Баня'),
        (' гр.софия ', 'гр. София'),
        ('София', 'София'),
        ('ВЕЛИКО ТЪРНОВО', 'Велико Търново'),
        ('Пловдив', 'Пловдив'),
        ('', ''),
        (None, None),
    ],
)
def test_beutify_place_column(place_value: Optional[str], expected: Optional[str]) -> None:
    input_df = pl.DataFrame({
        C_REGION: ['София'],
        C_PLACE: [place_value],
    })

    result = _beautify_place_column(input_df)

    assert result.row(0, named=True)[C_PLACE] == expected
    # other columns are not touched
    assert result.row(0, named=True)[C_REGION] == 'София'


# ---------------------------------------------------------------------------
# load_json_to_dataframe
# ---------------------------------------------------------------------------

def test_load_json_to_dataframe_renames_columns(tmp_path: Path) -> None:
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
        'Бр.\nМат(ООП)\nИ', 'Ср.усп.\nМат(ООП)\nИ',
    ]
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '3', '4.42'],
        ['Пловдив', 'Пловдив', 'Пловдив', 'ПГ', '105201', '0', '0'],
    ]
    json_file = tmp_path / 'dzi-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    result = load_json_to_dataframe(str(json_file))

    assert result.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID,
        'Бр. Мат(ООП) И', 'Ср.усп. Мат(ООП) И',
    ]


@pytest.mark.parametrize('school_id_column', SCHOOL_ID_COLUMN_NAMES)
def test_load_json_to_dataframe_school_id_column(tmp_path: Path, school_id_column: str) -> None:
    header = [
        'Област', 'Община', 'Населено място', 'Училище', school_id_column,
        'Бр.\nБЕЛ(ООП)\nЗ', 'Ср.усп.\nБЕЛ(ООП)\nЗ',
    ]
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '5', '5.50'],
    ]
    json_file = tmp_path / 'dzi-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    result = load_json_to_dataframe(str(json_file))

    assert C_SCHOOL_ID in result.columns
    assert result.row(0, named=True)[C_SCHOOL_ID] == '102004'


def test_load_json_to_dataframe_missing_school_columns_raises(tmp_path: Path) -> None:
    # missing Община, Населено място, Училище, and school id
    header = ['Област', 'Бр.\nБЕЛ(ООП)\nЗ']
    rows = [['София', '5']]
    json_file = tmp_path / 'dzi-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    with pytest.raises(RuntimeError, match='not found Bulgarian matchings'):
        load_json_to_dataframe(str(json_file))


def _write_three_row_header_json(json_file: Path) -> None:
    # dzi-2023 style: three header rows - subject names, examination
    # type/level, metric; subject columns come in pairs where only the
    # first column of the pair carries the subject name
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по Админ',
        'БЕЛ(ООП)', '', 'АЕ(ПП)', '',
    ]
    type_row = ['', '', '', '', '', 'З', 'З', 'B1-З', 'B1-З']
    metric_row = ['', '', '', '', '', 'Бр.', 'Ср.усп.', 'Бр.', 'Ср.усп.']
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '5', '5.50', '2', '3.75'],
        ['Пловдив', 'Пловдив', 'Пловдив', 'ПГ', '105201', '0', '0', '0', '0'],
    ]
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, type_row, metric_row, *rows], f, ensure_ascii=False)


def test_load_json_to_dataframe_flattens_three_row_header(tmp_path: Path) -> None:
    json_file = tmp_path / 'dzi-2023-test.json'
    _write_three_row_header_json(json_file)

    result = load_json_to_dataframe(str(json_file))

    assert result.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID,
        'Бр. БЕЛ(ООП) З', 'Ср.усп. БЕЛ(ООП) З',
        'Бр. АЕ(ПП) B1-З', 'Ср.усп. АЕ(ПП) B1-З',
    ]
    # the two metadata rows are dropped
    assert result.height == 2


def test_load_json_to_dataframe_three_row_header_scores(tmp_path: Path) -> None:
    json_file = tmp_path / 'dzi-2023-test.json'
    _write_three_row_header_json(json_file)

    raw_data = load_json_to_dataframe(str(json_file))
    result = _extract_long_scores_dataframe(raw_data)

    assert set(result['subject']) == {'БЕЛ(ООП) З', 'АЕ(ПП) B1-З'}
    expanded = _expand_subject_column_in_score_dataframe(result)
    assert set(expanded['examination_type']) == {EXAM_TYPE_MANDATORY}
    assert set(expanded['level']) == {'', 'Б1'}


@pytest.mark.parametrize('extra_header_rows', [3, 4])
def test_load_json_to_dataframe_unsupported_header_rows_count_raises(
    tmp_path: Path, extra_header_rows: int
) -> None:
    # 3 or 4 extra rows -> 4 or 5 header rows; both are unsupported and
    # must fail with a clear message
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по Админ',
        'БЕЛ(ООП)', '',
    ]
    option_row = ['', '', '', '', '', 'З', 'З']
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '5', '5.50'],
    ]
    json_file = tmp_path / 'dzi-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header] + [option_row] * extra_header_rows + rows, f, ensure_ascii=False)

    with pytest.raises(ValueError, match=f'has {extra_header_rows + 1} header rows'):
        load_json_to_dataframe(str(json_file))


def test_load_json_to_dataframe_flattens_two_row_header(tmp_path: Path) -> None:
    # dzi-2021 style: two header rows - generic metric names (Брой/Ср.успех)
    # in the first row, subject abbreviations in the second; the first
    # header cell contains a BOM; school id contains a space; scores use
    # comma decimals; 'общо' totals column is not an examination subject
    header = [
        '\ufeffОбласт', 'Община', 'Населено място', 'Код по Админ', 'Училище',
        'Брой', 'Ср.успех', 'Брой', 'Ср.успех', 'Брой', 'Ср.успех',
    ]
    subject_row = ['', '', '', '', '', 'БЕЛ', 'БЕЛ', 'МАТ', 'МАТ', 'общо', 'общо']
    rows = [
        ['София', 'Столична', 'София', '102 004', 'СМГ', '5', '5,50', '3', '4,42', '8', '4,96'],
        ['Пловдив', 'Пловдив', 'Пловдив', '105201', 'ПГ', '0', '0,00', '7', '6,00', '7', '6,00'],
    ]
    json_file = tmp_path / 'dzi-2021-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, subject_row, *rows], f, ensure_ascii=False)

    raw_data = load_json_to_dataframe(str(json_file))

    # BOM stripped, 'общо' column dropped, metadata row dropped
    assert raw_data.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_ID, C_SCHOOL_NAME,
        'Бр. БЕЛ З', 'Ср.усп. БЕЛ З', 'Бр. МАТ З', 'Ср.усп. МАТ З',
    ]
    assert raw_data.height == 2
    # space removed from the school id
    assert raw_data[C_SCHOOL_ID].to_list() == ['102004', '105201']

    result = extract_scores_dataframe(raw_data)
    assert set(result['subject']) == {'БЕЛ', 'МАТ'}
    assert set(result['examination_type']) == {EXAM_TYPE_MANDATORY}
    # comma decimals normalized, zero-score rows removed
    assert sorted(result['score'].to_list()) == ['4.42', '5.50', '6.00']


def test_refine_data_normalizes_school_id() -> None:
    # dzi-2021 style: whitespace inside the school administrative id
    input_df = pl.DataFrame({
        'Област': ['София'],
        'Община': ['Столична'],
        'Населено място': ['София'],
        'Училище': ['СМГ'],
        'Код по Админ': ['102 004'],
    })

    result = _refine_data(input_df)

    assert result.row(0, named=True)[C_SCHOOL_ID] == '102004'


def test_load_json_to_dataframe_normalizes_subject_column_names(tmp_path: Path) -> None:
    # dzi-2022 style: missing space before the exam type and double spaces
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по Админ',
        'Бр.\nБЕЛ(ООП)\nЗ', 'Ср.усп. ИТ(ПП)З', 'Бр. ФЕ(ПП)  B2-З', 'Ср.усп. ФЕ(ПП)  B2-З',
    ]
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '5', '4.42', '2', '3.75'],
    ]
    json_file = tmp_path / 'dzi-2022-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    raw_data = load_json_to_dataframe(str(json_file))

    assert raw_data.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID,
        'Бр. БЕЛ(ООП) З', 'Ср.усп. ИТ(ПП) З', 'Бр. ФЕ(ПП) B2-З', 'Ср.усп. ФЕ(ПП) B2-З',
    ]

    result = _extract_long_scores_dataframe(raw_data)
    assert set(result['subject']) == {'БЕЛ(ООП) З', 'ИТ(ПП) З', 'ФЕ(ПП) B2-З'}
    expanded = _expand_subject_column_in_score_dataframe(result)
    assert set(expanded['level']) == {'', 'Б2'}


@pytest.mark.parametrize(
    'header, row, expected_subject_columns',
    [
        # dzi-2019 style: quoted BOM cell, subject-first 'БЕЛ Брой'/'БЕЛ Ср.успех'
        (
            ['\ufeff"\ufeffОбласт"', 'Община', 'Населено място', 'Код по Админ', 'Училище',
             'БЕЛ Брой', 'БЕЛ Ср.успех', 'МАТ Брой', 'МАТ Ср.успех'],
            ['София', 'Столична', 'София', '102 004', 'СМГ', '5', '5,50', '3', '4,42'],
            ['Бр. БЕЛ З', 'Ср.усп. БЕЛ З', 'Бр. МАТ З', 'Ср.усп. МАТ З'],
        ),
        # dzi-2017 style: subject-first 'БЕЛ Бр.'/'БЕЛ Ср.Усп' variants,
        # missing space variant 'РЕСр.успех', aggregated '2ДЗИ' column dropped
        (
            ['\ufeffОбласт', 'Община', 'Населено място', 'Код по Админ', 'Училище',
             'БЕЛ Бр.', 'БЕЛ Ср.Усп', 'РЕ Брой', 'РЕСр.успех', '2ДЗИ Брой'],
            ['София', 'Столична', 'София', '102 004', 'СМГ', '5', '5,50', '2', '4,42', '7'],
            ['Бр. БЕЛ З', 'Ср.усп. БЕЛ З', 'Бр. РЕ З', 'Ср.усп. РЕ З'],
        ),
    ],
)
def test_load_json_to_dataframe_legacy_subject_first_columns(
    tmp_path: Path, header: list, row: list, expected_subject_columns: list
) -> None:
    rows = [row]
    json_file = tmp_path / 'dzi-old-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    raw_data = load_json_to_dataframe(str(json_file))

    # the aggregated '2ДЗИ' column is kept in the frame but not rewritten
    # to a subject column, so it is ignored during score extraction
    assert raw_data.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_ID, C_SCHOOL_NAME,
        *expected_subject_columns,
        *(['2ДЗИ Брой'] if '2ДЗИ Брой' in header else []),
    ]
    # BOM and quotes stripped, space removed from the school id
    assert raw_data.row(0, named=True)[C_SCHOOL_ID] == '102004'

    result = extract_scores_dataframe(raw_data)
    expected_subjects = {c.split(' ')[1] for c in expected_subject_columns}
    assert set(result['subject']) == expected_subjects
    assert set(result['examination_type']) == {EXAM_TYPE_MANDATORY}
    # comma decimals normalized, '2ДЗИ' aggregate not imported as a subject
    assert all(float(s) > 0 for s in result['score'].to_list())
    assert '5.50' in result['score'].to_list()
    assert '2ДЗИ' not in set(result['subject'])


def test_extract_long_scores_dataframe_comma_decimal_separator() -> None:
    # dzi-2022 style: score values use comma as decimal separator
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'Бр. БЕЛ(ООП) З': ['5', '7'],
        'Ср.усп. БЕЛ(ООП) З': ['5,50', '3,09'],
    })

    result = _extract_long_scores_dataframe(input_df)

    assert sorted(result['score']) == ['3.09', '5.50']


# ---------------------------------------------------------------------------
# extract_scores_dataframe
# ---------------------------------------------------------------------------

def test_extract_scores_dataframe_happy_path() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'Бр. Мат(ООП) И': ['3', '0'],
        'Ср.усп. Мат(ООП) И': ['4.42', '0'],
        'Бр. БЕЛ(ООП) З': ['5', '7'],
        'Ср.усп. БЕЛ(ООП) З': ['5.50', '6.00'],
    })

    result = _extract_long_scores_dataframe(input_df)

    assert result.columns == ['school_admin_id', 'subject', 'people', 'score']
    expected = pl.DataFrame({
        'school_admin_id': ['102004', '102004', '105201', '105201'],
        'subject': ['БЕЛ(ООП) З', 'Мат(ООП) И', 'БЕЛ(ООП) З', 'Мат(ООП) И'],
        'people': pl.Series([5, 3, 7, 0], dtype=pl.Int64),
        'score': ['5.50', '4.42', '6.00', '0'],
    })
    assert_frame_equal(
        result.sort(['school_admin_id', 'subject']),
        expected.sort(['school_admin_id', 'subject']),
    )


def test_extract_scores_dataframe_parses_subject_names() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'Бр. Мат(ООП) И': ['3'],
        'Ср.усп. Мат(ООП) И': ['4.42'],
        'Бр. БЕЛ(ООП) З': ['5'],
        'Ср.усп. БЕЛ(ООП) З': ['5.50'],
        'Бр. АЕ(ООП) B1-И': ['2'],
        'Ср.усп. АЕ(ООП) B1-И': ['3.75'],
    })

    result = _extract_long_scores_dataframe(input_df)

    assert set(result['subject']) == {'Мат(ООП) И', 'БЕЛ(ООП) З', 'АЕ(ООП) B1-И'}
    assert result.height == 3


def test_extract_scores_dataframe_without_people_columns_adds_zero_people() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'Ср.усп. Мат(ООП) И': ['4.42', '5.00'],
    })

    result = _extract_long_scores_dataframe(input_df)

    assert set(result.columns) == {'school_admin_id', 'subject', 'score', 'people'}
    assert result['people'].to_list() == [0, 0]
    assert result['people'].dtype == pl.Int64
    assert set(result['score']) == {'4.42', '5.00'}


def test_extract_scores_dataframe_from_json_file(tmp_path: Path) -> None:
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
        'Бр.\nМат(ООП)\nИ', 'Ср.усп.\nМат(ООП)\nИ',
    ]
    rows = [
        ['София', 'Столична', 'София', 'СМГ', '102004', '3', '4.42'],
        ['Пловдив', 'Пловдив', 'Пловдив', 'ПГ', '105201', '0', '0'],
    ]
    json_file = tmp_path / 'dzi-test.json'
    with open(json_file, 'w', encoding='utf-8') as f:
        json.dump([header, *rows], f, ensure_ascii=False)

    raw_data = load_json_to_dataframe(str(json_file))
    assert raw_data.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID,
        'Бр. Мат(ООП) И', 'Ср.усп. Мат(ООП) И',
    ]

    result = _extract_long_scores_dataframe(raw_data)

    expected = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'subject': ['Мат(ООП) И', 'Мат(ООП) И'],
        'people': pl.Series([3, 0], dtype=pl.Int64),
        'score': ['4.42', '0'],
    })
    assert_frame_equal(
        result.select('school_admin_id', 'subject', 'people', 'score').sort('school_admin_id'),
        expected.sort('school_admin_id'),
    )


def test_extract_scores_dataframe_removes_rows_where_score_is_nan_or_zero() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201', '100190', '103001'],
        'Бр. БЕЛ(ООП) З': ['5', '0', '3', '0'],
        'Ср.усп. БЕЛ(ООП) З': ['5.50', '0', None, '4.00'],
    })

    result = extract_scores_dataframe(input_df).sort('school_admin_id')

    # rows where score is 0 or null are removed regardless of people;
    # rows with a valid score are kept even when people is 0
    assert result['school_admin_id'].to_list() == ['102004', '103001']
    assert result['subject'].to_list() == ['БЕЛ', 'БЕЛ']
    assert result['people'].to_list() == [5, 0]
    assert result['score'].to_list() == ['5.50', '4.00']


def test_extract_scores_dataframe_removes_rows_with_nan_score_and_zero_people() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'Бр. БЕЛ(ООП) З': ['5', '0'],
        'Ср.усп. БЕЛ(ООП) З': ['5.5', None],
    })

    result = extract_scores_dataframe(input_df)

    assert result['school_admin_id'].to_list() == ['102004']
    assert result['score'].to_list() == ['5.5']


def test_extract_scores_dataframe_keeps_zero_people_rows_when_score_is_present() -> None:
    # the August-September DZI sessions have no `Бр.` columns, so `people`
    # is 0 for all rows while `score` carries real values - these rows stay
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'Ср.усп. БЕЛ(ООП) З': ['5.50', '0'],
    })

    result = extract_scores_dataframe(input_df).sort('school_admin_id')

    assert result['school_admin_id'].to_list() == ['102004']
    assert result['people'].to_list() == [0]
    assert result['score'].to_list() == ['5.50']


# ---------------------------------------------------------------------------
# expand_subject_column_in_score_dataframe
# ---------------------------------------------------------------------------

@dataclass
class ExpectedSubjectParts:
    subject: Optional[str]
    preparation_type: str
    with_validation: bool
    level: str
    examination_type: Optional[str]


@pytest.mark.parametrize(
    'subject_value, expected',
    [
        ('БЕЛ(ООП) З', ExpectedSubjectParts('БЕЛ', 'ООП', False, '', EXAM_TYPE_MANDATORY)),
        ('Мат(ПП) З', ExpectedSubjectParts('Мат', 'ПП', False, '', EXAM_TYPE_MANDATORY)),
        ('ХООС(ПП) З', ExpectedSubjectParts('ХООС', 'ПП', False, '', EXAM_TYPE_MANDATORY)),
        ('АЕ(ООП) B1-И', ExpectedSubjectParts('АЕ', 'ООП', False, 'Б1', EXAM_TYPE_ELECTIVE)),
        ('ФЕ(ПП) B1.1-З', ExpectedSubjectParts('ФЕ', 'ПП', False, 'Б1.1', EXAM_TYPE_MANDATORY)),
        ('НЕ(ООП) B2-И', ExpectedSubjectParts('НЕ', 'ООП', False, 'Б2', EXAM_TYPE_ELECTIVE)),
        ('АЕ(ООП) A2-З', ExpectedSubjectParts('АЕ', 'ООП', False, 'А2', EXAM_TYPE_MANDATORY)),
        ('НЕ(ООП) B2.1-И', ExpectedSubjectParts('НЕ', 'ООП', False, 'Б2.1', EXAM_TYPE_ELECTIVE)),
        ('АЕ(ООП) A1-И', ExpectedSubjectParts('АЕ', 'ООП', False, 'А1', EXAM_TYPE_ELECTIVE)),
        ('НЕ(ООП) B1.2-З', ExpectedSubjectParts('НЕ', 'ООП', False, 'Б1.2', EXAM_TYPE_MANDATORY)),
        ('ФЕ(ПП) B2.2-И', ExpectedSubjectParts('ФЕ', 'ПП', False, 'Б2.2', EXAM_TYPE_ELECTIVE)),
        ('АЕ(ПП) C1-З', ExpectedSubjectParts('АЕ', 'ПП', False, 'С1', EXAM_TYPE_MANDATORY)),
        ('НЕ(ООП) C2-И', ExpectedSubjectParts('НЕ', 'ООП', False, 'С2', EXAM_TYPE_ELECTIVE)),
        ('Пр(ПП)-В И', ExpectedSubjectParts('Пр', 'ПП', True, '', EXAM_TYPE_ELECTIVE)),
        ('ДИППК-Д.Пр З', ExpectedSubjectParts('ДИППК-Д.Пр', '-', False, '', EXAM_TYPE_MANDATORY)),
        # NVO subjects without an exam-type suffix default to 'Неприложим'
        ('БЕЛ', ExpectedSubjectParts('БЕЛ', '-', False, '', EXAM_TYPE_NOT_APPLICABLE)),
        ('МАТ', ExpectedSubjectParts('МАТ', '-', False, '', EXAM_TYPE_NOT_APPLICABLE)),
    ],
)
def test_expand_subject_column_parses_subject_value(
    subject_value: str, expected: ExpectedSubjectParts
) -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'subject': [subject_value],
        'people': ['5'],
        'score': ['5.50'],
    })

    result = _expand_subject_column_in_score_dataframe(input_df)

    assert result.columns == [
        'school_admin_id', 'subject', 'people', 'score',
        'preparation_type', 'with_validation', 'level', 'examination_type',
    ]
    row = result.row(0, named=True)
    assert row['school_admin_id'] == '102004'
    assert row['people'] == '5'
    assert row['score'] == '5.50'
    assert row['subject'] == expected.subject
    assert row['preparation_type'] == expected.preparation_type
    assert row['with_validation'] == expected.with_validation
    assert row['level'] == expected.level
    assert row['examination_type'] == expected.examination_type


def test_expand_subject_column_multiple_rows() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201', '100190'],
        'subject': ['БЕЛ(ООП) З', 'АЕ(ООП) B1-И', 'Пр(ПП)-В И'],
        'people': ['5', '2', '7'],
        'score': ['5.50', '3.75', '6.00'],
    })

    result = _expand_subject_column_in_score_dataframe(input_df)

    expected = pl.DataFrame({
        'school_admin_id': ['102004', '105201', '100190'],
        'subject': ['БЕЛ', 'АЕ', 'Пр'],
        'people': ['5', '2', '7'],
        'score': ['5.50', '3.75', '6.00'],
        'preparation_type': ['ООП', 'ООП', 'ПП'],
        'with_validation': [False, False, True],
        'level': ['', 'Б1', ''],
        'examination_type': [EXAM_TYPE_MANDATORY, EXAM_TYPE_ELECTIVE, EXAM_TYPE_ELECTIVE],
    })
    assert_frame_equal(result, expected)


def test_expand_subject_column_unmatched_subject_value_raises_value_error() -> None:
    # a value that does not match the subject regex (e.g. old-style
    # underscore-separated names) causes a ValueError
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'subject': ['АЕ(ООП)_B1-И'],
        'people': ['2'],
        'score': ['3.75'],
    })

    with pytest.raises(ValueError, match='Cannot parse subject'):
        _expand_subject_column_in_score_dataframe(input_df)


def test_expand_subject_column_mixed_valid_and_invalid_raises_value_error() -> None:
    # even a single unmatched subject among valid ones triggers the error
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201'],
        'subject': ['БЕЛ(ООП) З', 'АЕ(ООП)_B1-И'],
        'people': ['5', '2'],
        'score': ['5.50', '3.75'],
    })

    with pytest.raises(ValueError, match='Cannot parse subject'):
        _expand_subject_column_in_score_dataframe(input_df)


@pytest.mark.parametrize('empty_value', [None, '', '   '])
def test_expand_subject_column_empty_subject_value_raises_value_error(empty_value: Optional[str]) -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'subject': [empty_value],
        'people': ['5'],
        'score': ['5.50'],
    })

    with pytest.raises(ValueError, match='null or empty'):
        _expand_subject_column_in_score_dataframe(input_df)


# ---------------------------------------------------------------------------
# _map_subjects
# ---------------------------------------------------------------------------

def _default_subject_mapping() -> dict[str, SubjectItem]:
    mapping: dict[str, SubjectItem] = {}
    for item in get_default_subjects():
        for raw_str in item.raw_strings():
            mapping[raw_str] = item
    return mapping


def test_map_subjects_maps_abbreviations_to_subject_ids() -> None:
    # 'Мат' has no mapping of its own - it maps to 'МАТ'; 'ГИ' and 'ФЕ' are
    # abbreviations of 'ГЕО' and 'ФрЕ' respectively
    input_df = pl.DataFrame({
        'school_admin_id': ['102004', '105201', '100190', '103001'],
        'subject': ['Мат', 'ГИ', 'ФЕ', 'БЕЛ'],
        'people': ['3', '1', '2', '5'],
        'score': ['4.42', '5.10', '3.75', '5.50'],
    })

    result = _map_subjects(input_df, _default_subject_mapping())

    expected = input_df.with_columns(
        pl.Series('subject', ['МАТ', 'ГЕО', 'ФРЕ', 'БЕЛ'])
    )
    assert_frame_equal(result, expected)


def test_map_subjects_unknown_abbreviation_raises_value_error() -> None:
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'subject': ['НЕИЗВЕСТЕН'],
        'people': ['3'],
        'score': ['4.42'],
    })

    with pytest.raises(ValueError, match='НЕИЗВЕСТЕН'):
        _map_subjects(input_df, _default_subject_mapping())


@pytest.mark.parametrize('empty_value', ['', '   '])
def test_map_subjects_empty_subject_value_hits_unknown_abbreviation_error(empty_value: str) -> None:
    # the empty-subject check was removed from _map_subjects; empty strings
    # now flow through to the unknown-abbreviation check
    input_df = pl.DataFrame({
        'school_admin_id': ['102004'],
        'subject': [empty_value],
        'people': ['5'],
        'score': ['5.50'],
    })

    with pytest.raises(ValueError, match='Cannot find subjects'):
        _map_subjects(input_df, _default_subject_mapping())


# ---------------------------------------------------------------------------
# _nvo_subject_col_to_canonical
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('value, expected', [
    ('БЕЛ Явили се', 'Бр. БЕЛ'),
    ('БЕЛ Ср. успех в точки', 'Ср.усп. БЕЛ'),
    ('МАТ Явили се', 'Бр. МАТ'),
    ('МАТ  Ср. успех в точки', 'Ср.усп. МАТ'),
    # older NVO files use metric-first column names
    ('Явили се БЕЛ', 'Бр. БЕЛ'),
    ('Ср. успех в точки БЕЛ', 'Ср.усп. БЕЛ'),
    ('Явили се МАТ', 'Бр. МАТ'),
    ('Ср. успех в точки МАТ', 'Ср.усп. МАТ'),
    # non-NVO columns pass through unchanged
    ('Област', 'Област'),
    ('Код по НЕИСПУО', 'Код по НЕИСПУО'),
    ('Бр. БЕЛ(ООП) З', 'Бр. БЕЛ(ООП) З'),
    ('Ср.усп. Мат(ПП) З', 'Ср.усп. Мат(ПП) З'),
])
def test_nvo_subject_col_to_canonical(value: str, expected: str) -> None:
    assert _nvo_subject_col_to_canonical(value) == expected


# ---------------------------------------------------------------------------
# _normalize_nvo_subject_columns
# ---------------------------------------------------------------------------

def test_normalize_nvo_subject_columns_converts_nvo_names() -> None:
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
        'БЕЛ Явили се', 'БЕЛ Ср. успех в точки',
        'МАТ Явили се', 'МАТ  Ср. успех в точки',
    ]
    result = _normalize_nvo_subject_columns(header)
    assert result == [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
        'Бр. БЕЛ', 'Ср.усп. БЕЛ',
        'Бр. МАТ', 'Ср.усп. МАТ',
    ]


def test_normalize_nvo_subject_columns_leaves_dzi_names_unchanged() -> None:
    header = [
        'Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
        'Бр. БЕЛ(ООП) З', 'Ср.усп. БЕЛ(ООП) З',
        'Бр. Мат(ПП) З', 'Ср.усп. Мат(ПП) З',
    ]
    result = _normalize_nvo_subject_columns(header)
    assert result == header


def test_normalize_nvo_subject_columns_leaves_school_columns_unchanged() -> None:
    header = ['Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО']
    result = _normalize_nvo_subject_columns(header)
    assert result == header


# ---------------------------------------------------------------------------
# load_json_to_dataframe with NVO json
# ---------------------------------------------------------------------------

def test_load_json_to_dataframe_nvo_file(tmp_path: Path) -> None:
    nvo_json = [
        ['Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
         'БЕЛ Явили се', 'БЕЛ Ср. успех в точки',
         'МАТ Явили се', 'МАТ  Ср. успех в точки'],
        ['БЛАГОЕВГРАД', 'БАНСКО', 'ГР.БАНСКО', 'Гимназия по туризъм', '102010',
         '11', '21.41', '12', '13.63'],
        ['БЛАГОЕВГРАД', 'БАНСКО', 'ГР.БАНСКО', 'Професионална гимназия', '102015',
         '46', '35.75', '45', '22.87'],
    ]
    f = tmp_path / 'nvo-test.json'
    f.write_text(json.dumps(nvo_json), encoding='utf-8')

    df = load_json_to_dataframe(str(f))

    assert df.columns == [
        C_REGION, C_MUN, C_PLACE, C_SCHOOL_NAME, C_SCHOOL_ID,
        'Бр. БЕЛ', 'Ср.усп. БЕЛ', 'Бр. МАТ', 'Ср.усп. МАТ',
    ]
    assert df.height == 2


def test_load_json_to_dataframe_nvo_extract_scores(tmp_path: Path) -> None:
    nvo_json = [
        ['Област', 'Община', 'Населено място', 'Училище', 'Код по НЕИСПУО',
         'БЕЛ Явили се', 'БЕЛ Ср. успех в точки',
         'МАТ Явили се', 'МАТ Ср. успех в точки'],
        ['БЛАГОЕВГРАД', 'БАНСКО', 'ГР.БАНСКО', 'Гимназия по туризъм', '102010',
         '11', '21.41', '12', '13.63'],
    ]
    f = tmp_path / 'nvo-test.json'
    f.write_text(json.dumps(nvo_json), encoding='utf-8')

    df = load_json_to_dataframe(str(f))
    scores = extract_scores_dataframe(df, _default_subject_mapping())

    assert scores.height == 2
    subjects = sorted(scores['subject'].to_list())
    assert subjects == ['БЕЛ', 'МАТ']
    # NVO has no mandatory/by-choice distinction - examination_type is 'Неприложим'
    assert scores['examination_type'].unique().to_list() == [EXAM_TYPE_NOT_APPLICABLE]
