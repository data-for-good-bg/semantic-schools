from enum import Enum
from sqlalchemy import insert, select, update, Table
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from collections import OrderedDict
from typing import Any, Optional

from .db_models import Subject, Place, School, Examination, ExaminationScore, EDIT_STAMP, EXAM_TYPE_NOT_APPLICABLE, MONTH_TRANSLATION
from .runtime import getLogger, is_dry_run, edit_stamp


logger = getLogger(__name__)


class ImportAction(Enum):
    """
    It is used as result of some of the methods below. It could be used
    for providing summary of inserted, updated or already existing records
    during execution of CLI app or DAG.
    """
    AlreadyExists = 0
    Insert = 1
    Update = 2
    Failed = 3
    Skipped = 4


def insert_or_update_object(session: Session, model: Table, id_col: Any, values: OrderedDict) -> ImportAction:
    edit_stamp_col = None
    if EDIT_STAMP in model.columns:
        edit_stamp_col = model.columns[EDIT_STAMP]

    input_tuple = tuple(values.values())

    if not isinstance(id_col, list):
        id_col = [id_col]

    where_filters = [
        col == values[col]
        for col in id_col
    ]

    first = session.execute(
        select(values.keys()).
        where(*where_filters)
    ).first()

    try:
        if first:
            if first == input_tuple:
                logger.verbose_info('Found %s: %s', model.name, first)
                return ImportAction.AlreadyExists
            else:
                if not is_dry_run():
                    values_for_update = values.copy()
                    for col in id_col:
                        values_for_update.pop(col)

                    if edit_stamp_col is not None:
                        values_for_update[edit_stamp_col] = edit_stamp()

                    session.execute(
                        update(model)
                        .where(*where_filters)
                        .values(values_for_update)
                    )
                    session.commit()

                logger.verbose_info('Updated %s from %s to %s', model.name, first, input_tuple)
                return ImportAction.Update
        else:
            if not is_dry_run():
                values_for_update = values

                if edit_stamp_col is not None:
                    values_for_update = values.copy()
                    values_for_update[edit_stamp_col] = edit_stamp()

                session.execute(
                    insert(model)
                    .values(values_for_update)
                )
                session.commit()

            logger.verbose_info('Inserted %s %s', model.name, input_tuple)
            return ImportAction.Insert
    except IntegrityError as e:
        logger.error('Failed to process %s item %s because %s', model.name, input_tuple, e)
        session.rollback()
        return ImportAction.Failed


def insert_place(session: Session, place_name: str, place_type: str, mun_id: str, region_id: str) -> str:
    place_id = f'{region_id}-{mun_id}-{place_type}-{place_name}'

    insert_or_update_object(session, Place, Place.c.id, OrderedDict([
        (Place.c.id, place_id),
        (Place.c.municipality_id, mun_id),
        (Place.c.name, place_name),
        (Place.c.type, place_type)
    ]))

    return place_id


def check_school_exists(session: Session, school_id: str) -> bool:
    first = session.execute(
        select(School.c.id).where(School.c.id == school_id)
    ).first()

    return first and first[0]


def insert_school(session: Session, place_id: int, school_id: str, school_name: str) -> ImportAction:
    return insert_or_update_object(session, School, School.c.id, OrderedDict([
        (School.c.id, school_id),
        (School.c.name, school_name),
        (School.c.place_id, place_id)
    ]))


def insert_examination(session: Session, examination_type: str, year: int, month: str, grade: int) -> tuple[Optional[int], ImportAction]:
    # a bit hacky way to translate, works only for two types
    translated_type = 'НВО' if examination_type == 'nvo' else 'ДЗИ'
    translated_month = MONTH_TRANSLATION[month]

    # the id is an autoincremented integer, the session is identified by
    # the combination of type, year, month and grade_level
    id_cols = [
        Examination.c.type,
        Examination.c.year,
        Examination.c.month,
        Examination.c.grade_level,
    ]
    values = OrderedDict([
        (Examination.c.type, translated_type),
        (Examination.c.year, year),
        (Examination.c.month, translated_month),
        (Examination.c.grade_level, grade),
    ])

    action = insert_or_update_object(session, Examination, id_cols, values)

    where_filters = [
        col == values[col]
        for col in id_cols
    ]
    row = session.execute(
        select(Examination.c.id).where(*where_filters)
    ).first()

    # in dry run mode nothing is inserted, so no id could be found
    examination_id = row[0] if row else None
    return examination_id, action


def insert_or_update_score(session: Session, examination_id: int, school_id: str, subject: str, people: int, score: float, examination_type: str = EXAM_TYPE_NOT_APPLICABLE, subject_level: str = '', preparation_type: str = '-', with_validation: bool = False) -> ImportAction:

    values = OrderedDict([
        (ExaminationScore.c.examination_id, examination_id),
        (ExaminationScore.c.school_id, school_id),
        (ExaminationScore.c.subject, subject),
        (ExaminationScore.c.examination_type, examination_type),
        (ExaminationScore.c.subject_level, subject_level),
        (ExaminationScore.c.preparation_type, preparation_type),
        (ExaminationScore.c.with_validation, with_validation),
        (ExaminationScore.c.people, people),
        (ExaminationScore.c.score, score),
    ])
    # the id columns follow the ix_examination_score_unique unique index
    id_cols = [
        ExaminationScore.c.examination_id,
        ExaminationScore.c.school_id,
        ExaminationScore.c.subject,
        ExaminationScore.c.examination_type,
        ExaminationScore.c.subject_level,
        ExaminationScore.c.with_validation,
        ExaminationScore.c.preparation_type,
    ]

    return insert_or_update_object(
        session, ExaminationScore, id_cols, values
    )
