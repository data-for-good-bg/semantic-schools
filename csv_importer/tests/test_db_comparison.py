"""
End-to-end comparison test: compares the 'before' database (restored from
a pg dump, old schema) with the 'after' database (migrations + re-import,
new schema).

Skipped unless both DB_URL_BEFORE and DB_URL_AFTER are set, e.g.:

    DB_URL_BEFORE=postgresql://postgres:data-for-good@localhost/eddata_before \
    DB_URL_AFTER=postgresql://postgres:data-for-good@localhost/eddata_after \
        uv run pytest tests/test_db_comparison.py -v
"""

import os

import pytest

from csv_importer.db_compare import compare_databases


BEFORE_URL = os.environ.get('DB_URL_BEFORE')
AFTER_URL = os.environ.get('DB_URL_AFTER')

pytestmark = pytest.mark.skipif(
    not (BEFORE_URL and AFTER_URL),
    reason='DB_URL_BEFORE and DB_URL_AFTER must both be set',
)


def test_no_scores_missing_in_after() -> None:
    result = compare_databases(BEFORE_URL, AFTER_URL)
    score_missing = [m for m in result.missing_in_after if m.startswith('score')]
    assert not score_missing, (
        f'{len(score_missing)} score rows present in before are missing in after. '
        f'Samples: {score_missing[:10]}'
    )


def test_no_value_mismatches() -> None:
    result = compare_databases(BEFORE_URL, AFTER_URL)
    assert not result.value_mismatches, (
        f'{len(result.value_mismatches)} rows differ in people/score. '
        f'Samples: {result.value_mismatches[:10]}'
    )


def test_nvo_rows_have_neprihozhim_examination_type() -> None:
    result = compare_databases(BEFORE_URL, AFTER_URL)
    assert not result.new_column_notes, (
        f'{len(result.new_column_notes)} NVO rows have wrong examination_type. '
        f'Samples: {result.new_column_notes[:10]}'
    )
