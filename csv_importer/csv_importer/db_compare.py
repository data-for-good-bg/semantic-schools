"""
Compares two eddata databases: a 'before' database (old schema, restored
from a pg dump) and an 'after' database (new schema, migrations applied,
data re-imported from json).

The two databases have different schemas:
* before: examination.id is a varchar like 'dzi-12-2025', no month column,
  examination_score has no examination_type/subject_level/preparation_type/
  with_validation columns
* after: examination.id is a serial integer, month column exists,
  examination_score has the four new columns

Rows are matched by the natural key (type, year, month, grade_level,
school_id, subject) rather than by the surrogate id.

Usage:
    DB_URL_BEFORE=postgresql://... DB_URL_AFTER=postgresql://... \
        uv run python3 -m csv_importer.db_compare
"""

import os
import re
from dataclasses import dataclass, field
from decimal import Decimal

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

from .db_models import EXAM_TYPE_NOT_APPLICABLE, MONTH_JUNE


# language-level suffix embedded in old-schema subject names, e.g.
# 'АЕ-Б1.1' -> subject='АЕ', level='Б1.1'
_LEVEL_SUFFIX_RE = re.compile(r'^(.*?)-([АБС]\d(?:\.\d)?)$')


@dataclass
class ScoreRow:
    exam_type: str
    year: int
    month: str
    grade: int
    school_id: str
    subject: str
    people: int
    score: Decimal
    # only present in the 'after' (new schema) database
    examination_type: str = ''
    subject_level: str = ''
    preparation_type: str = ''
    with_validation: bool = False


@dataclass
class ComparisonResult:
    matched: int = 0
    missing_in_after: list = field(default_factory=list)
    missing_in_before: list = field(default_factory=list)
    value_mismatches: list = field(default_factory=list)
    new_column_notes: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.missing_in_after and not self.value_mismatches


def _fetch_scores(db: Engine, new_schema: bool) -> dict:
    """
    Returns {natural_key: ScoreRow} for all examination_score rows joined
    with their examination. `new_schema` selects the column set.
    """
    if new_schema:
        query = text("""
            SELECT e.type, e.year, e.month, e.grade_level,
                   s.school_id, s.subject, s.people, s.score,
                   s.examination_type, s.subject_level,
                   s.preparation_type, s.with_validation
            FROM examination_score s
            JOIN examination e ON s.examination_id = e.id
        """)
    else:
        # old schema: id is 'dzi-12-2025' / 'nvo-4-2026', no month column
        # (all examinations in the dump are june sessions)
        query = text(f"""
            SELECT e.type, e.year, '{MONTH_JUNE}' AS month, e.grade_level,
                   s.school_id, s.subject, s.people, s.score
            FROM examination_score s
            JOIN examination e ON s.examination_id = e.id
        """)

    result = {}
    with db.connect() as conn:
        for row in conn.execute(query):
            subject = str(row[5]).upper()
            level = ''
            if new_schema:
                level = str(row[9] or '')
            else:
                # old schema embeds the level in the subject ('АЕ-Б1.1')
                m = _LEVEL_SUFFIX_RE.match(subject)
                if m:
                    subject, level = m.group(1), m.group(2)
            key = (row[0], row[1], row[2], row[3], row[4], subject, level)
            if new_schema:
                result[key] = ScoreRow(
                    exam_type=row[0], year=row[1], month=row[2],
                    grade=row[3], school_id=row[4], subject=subject,
                    people=row[6], score=row[7],
                    examination_type=row[8], subject_level=level,
                    preparation_type=row[10], with_validation=row[11],
                )
            else:
                result[key] = ScoreRow(
                    exam_type=row[0], year=row[1], month=row[2],
                    grade=row[3], school_id=row[4], subject=subject,
                    people=row[6], score=row[7],
                )
    return result


def _fetch_examinations(db: Engine, new_schema: bool) -> set:
    if new_schema:
        query = text(
            'SELECT type, year, month, grade_level FROM examination'
        )
    else:
        query = text(
            f"SELECT type, year, '{MONTH_JUNE}' AS month, grade_level FROM examination"
        )
    with db.connect() as conn:
        return {tuple(r) for r in conn.execute(query)}


def compare_databases(before_url: str, after_url: str) -> ComparisonResult:
    """
    Compares the 'before' database (old schema) at before_url with the
    'after' database (new schema) at after_url.
    """
    before_db = create_engine(before_url)
    after_db = create_engine(after_url)

    result = ComparisonResult()

    before_exams = _fetch_examinations(before_db, new_schema=False)
    after_exams = _fetch_examinations(after_db, new_schema=True)
    for exam in sorted(before_exams - after_exams):
        result.missing_in_after.append(f'examination missing in after: {exam}')
    for exam in sorted(after_exams - before_exams):
        result.missing_in_before.append(f'examination only in after (new): {exam}')

    before_scores = _fetch_scores(before_db, new_schema=False)
    after_scores = _fetch_scores(after_db, new_schema=True)

    for key in sorted(before_scores.keys() - after_scores.keys()):
        result.missing_in_after.append(f'score missing in after: {key}')

    for key in sorted(after_scores.keys() - before_scores.keys()):
        result.missing_in_before.append(f'score only in after (new): {key}')

    # scores are stored as numeric; the old dump truncated to fewer decimal
    # places than the fresh import, so compare with a small tolerance
    score_epsilon = Decimal('0.000001')

    for key in sorted(before_scores.keys() & after_scores.keys()):
        b = before_scores[key]
        a = after_scores[key]
        score_differs = abs(b.score - a.score) > score_epsilon
        if b.people != a.people or score_differs:
            result.value_mismatches.append(
                f'{key}: before people={b.people} score={b.score}, '
                f'after people={a.people} score={a.score}'
            )
        else:
            result.matched += 1

    # sanity notes on the new columns for matched rows
    for key in sorted(before_scores.keys() & after_scores.keys()):
        a = after_scores[key]
        if a.exam_type == 'НВО' and a.examination_type != EXAM_TYPE_NOT_APPLICABLE:
            result.new_column_notes.append(
                f'{key}: NVO row has examination_type={a.examination_type!r}, expected {EXAM_TYPE_NOT_APPLICABLE!r}'
            )

    return result


def main() -> None:
    before_url = os.environ.get('DB_URL_BEFORE')
    after_url = os.environ.get('DB_URL_AFTER')
    if not before_url or not after_url:
        raise RuntimeError(
            'Set DB_URL_BEFORE and DB_URL_AFTER environment variables.'
        )

    result = compare_databases(before_url, after_url)

    print(f'matched rows: {result.matched}')
    print(f'missing in after (present in before only): {len(result.missing_in_after)}')
    for item in result.missing_in_after[:50]:
        print(f'  {item}')
    print(f'only in after (new data): {len(result.missing_in_before)}')
    for item in result.missing_in_before[:50]:
        print(f'  {item}')
    print(f'value mismatches: {len(result.value_mismatches)}')
    for item in result.value_mismatches[:50]:
        print(f'  {item}')
    print(f'new-column notes: {len(result.new_column_notes)}')
    for item in result.new_column_notes[:50]:
        print(f'  {item}')

    if not result.ok:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
