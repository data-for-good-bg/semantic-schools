"""
Seed data for the statistics tables (stat_type, stat_dimension,
stat_grade_level, stat_subject), used by init-db.

All values are hardcoded here (not read from the downloaded spreadsheets)
so that init-db is self-contained. The possible values were taken from:

* 2026/Spr_Br_Paral_Br_Stds_K1_2026.xlsx
    - grade level labels (row 2 headers) and school-level stat columns
* 2026/Spr_Nazn_Shtat.xlsx
    - subject labels (row 2 headers), staff-by-subject report
* 2026/Spr_staf_OOP.xlsx
    - subject labels (row 2 headers), staff-by-subject-and-grade report;
      the grade (випуск) column holds digits 1-12, mapped via GRADE_VALUE_MAP
"""

import re
from collections import OrderedDict

from sqlalchemy.orm import Session

from .db_actions import insert_or_update_object
from .db_models import (
    StatType, StatDimension, StatGradeLevel, StatSubject, NOT_APPLICABLE
)


# (id, name) pairs for the stat_type table
DEFAULT_STAT_TYPES = [
    ('students', 'Брой ученици'),
    ('classes', 'Брой паралелки'),
    ('cdo_groups', 'Брой групи ЦДО'),
    ('pedagogical_staff', 'Брой педагогически специалисти'),
]

# (id, name, refers_to) for the stat_dimension table
DEFAULT_STAT_DIMENSIONS = [
    ('grade', 'Клас / курс', 'stat_grade_level.grade_level'),
    ('subject', 'Учебен предмет', 'stat_subject.id'),
]

# Grade labels exactly as in the header row of
# 2026/Spr_Br_Paral_Br_Stds_K1_2026.xlsx, plus the sentinel.
DEFAULT_GRADE_LEVELS = [
    'I клас', 'II клас', 'III клас', 'IV клас', 'V клас', 'VI клас', 'VII клас',
    'VIII клас', 'IX клас', 'X клас', 'XI клас', 'XII клас',
    'I курс след средно образование', 'II курс след средно образование',
    NOT_APPLICABLE,
]

# Mapping of the випуск digit (column F of Spr_staf_OOP.xlsx) to the grade
# label used in stat_grade_level.
GRADE_VALUE_MAP = {
    '1': 'I клас', '2': 'II клас', '3': 'III клас', '4': 'IV клас',
    '5': 'V клас', '6': 'VI клас', '7': 'VII клас', '8': 'VIII клас',
    '9': 'IX клас', '10': 'X клас', '11': 'XI клас', '12': 'XII клас',
}

# (name, subject_id) for the stat_subject table. subject_id is None for
# groups of subjects and for the sentinel. Labels taken from the header rows
# of 2026/Spr_Nazn_Shtat.xlsx and 2026/Spr_staf_OOP.xlsx.
DEFAULT_STAT_SUBJECTS = [
    # groups of subjects (aggregates) - subject_id is None
    ('Учебни предмети в начален етап', None),       # Spr_Nazn_Shtat.xlsx
    ('Чужди езици', None),                          # Spr_Nazn_Shtat.xlsx
    ('Обществени науки', None),                     # Spr_Nazn_Shtat.xlsx
    ('Природни науки', None),                       # Spr_Nazn_Shtat.xlsx
    ('Информатика и информационни технологии', None),  # Spr_Nazn_Shtat.xlsx
    ('Компютърно моделиране и информационни технологии', None),  # Spr_staf_OOP.xlsx
    # subjects mapped to existing rows of the subject table
    ('Български език и литература', 'БЕЛ'),
    ('Английски език', 'АЕ'),
    ('Френски език', 'ФРЕ'),
    ('Немски език', 'НЕ'),
    ('Руски език', 'РЕ'),
    ('Испански език', 'ИСПЕ'),
    ('Италиански език', 'ИТЕ'),
    ('Математика', 'МАТ'),
    ('История и цивилизация', 'ИСТ'),
    ('География и икономика', 'ГЕО'),
    ('Информатика', 'ИНФ'),
    ('Информационни технологии', 'ИТ'),
    ('Човекът и обществото', 'ЧО'),
    ('Човекът и природата', 'ЧП'),
    ('Биология и здравно образование', 'БЗО'),
    ('Физика и астрономия', 'ФА'),
    ('Химия и опазване на околната среда', 'ХООС'),
    ('Философия', 'ФИЛ'),
    ('Музика', 'МУЗ'),
    ('Изобразително изкуство', 'ИИ'),
    # new subjects (added to get_default_subjects in models.py)
    ('Компютърно моделиране', 'КМ'),                # Spr_staf_OOP.xlsx
    ('Гражданско образование', 'ГО'),                # Spr_staf_OOP.xlsx
    ('Родинознание', 'РЗ'),                         # Spr_staf_OOP.xlsx
    ('Технологии', 'ТЕХ'),                         # Spr_Nazn_Shtat.xlsx
    # NB: SubjectItem uppercases the id, so ТехПр is stored as ТЕХПР
    ('Технологии и предприемачество', 'ТЕХПР'),     # Spr_staf_OOP.xlsx
    ('Физическо възпитание и спорт', 'ФВС'),        # Spr_staf_OOP.xlsx
    # sentinel for stats without a subject dimension
    (NOT_APPLICABLE, None),
]

# Spreadsheet labels that differ from the canonical stat_subject name.
# Applied at import time after normalize_label().
STAT_SUBJECT_ALIASES = {
    'История и цивилизации': 'История и цивилизация',      # Spr_staf_OOP.xlsx
    'Физическа култура и спорт': 'Физическо възпитание и спорт',  # Spr_Nazn_Shtat.xlsx
}


def normalize_label(label: str) -> str:
    """
    Normalizes a spreadsheet header label: collapses whitespace/newlines and
    unifies the Cyrillic І (U+0406) with the Latin I, so that e.g. the grade
    headers match the seeded stat_grade_level values.
    """
    s = re.sub(r'\s+', ' ', str(label)).strip()
    return s.replace('І', 'I')


def normalize_subject_label(label: str) -> str:
    """
    Normalizes a subject header label: normalize_label plus removal of the
    trailing bracketed number, e.g. 'Английски език (100)' -> 'Английски език'.
    The bracket numbers are per-file codifications and are not stored.
    """
    s = normalize_label(label)
    return re.sub(r'\s*\(\d+\)\s*$', '', s).strip()


def init_stat_tables(session: Session):
    """
    Fills stat_type, stat_dimension, stat_grade_level and stat_subject with
    the default values. Called by init_db.
    """
    for stat_type_id, name in DEFAULT_STAT_TYPES:
        insert_or_update_object(session, StatType, StatType.c.id, OrderedDict([
            (StatType.c.id, stat_type_id),
            (StatType.c.name, name),
        ]))

    for dim_id, name, refers_to in DEFAULT_STAT_DIMENSIONS:
        insert_or_update_object(session, StatDimension, StatDimension.c.id, OrderedDict([
            (StatDimension.c.id, dim_id),
            (StatDimension.c.name, name),
            (StatDimension.c.refers_to, refers_to),
        ]))

    for grade_level in DEFAULT_GRADE_LEVELS:
        insert_or_update_object(session, StatGradeLevel, StatGradeLevel.c.grade_level, OrderedDict([
            (StatGradeLevel.c.grade_level, grade_level),
        ]))

    for name, subject_id in DEFAULT_STAT_SUBJECTS:
        insert_or_update_object(
            session, StatSubject, StatSubject.c.name, OrderedDict([
                (StatSubject.c.name, name),
                (StatSubject.c.subject_id, subject_id),
            ])
        )
