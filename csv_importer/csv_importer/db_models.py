"""
This module defines the database models (or tables) with SQLAlchemy.

It uses the SQLAlchemy Database Metadata classes Table and Column.
It seems the "Database Metadata" is the SQLAlchemy lower level API,
while SQLAlchemy also provides the "ORM declarative form" where tables are
declared as sub-classes of DeclarativeBase class.

The "Database Metadata" classes were chosen here mainly because I [vitali]
didn't have any knowledge about SQLAlchemy.
"""

from sqlalchemy import (
    MetaData, Table, Column, Index,
    Integer, String, ForeignKey, Numeric, Boolean, text
)

Models = MetaData()

WikidataId = String(100)
AreaId = String(100)
Longitude = String(15)
Latitude = String(15)
EditStampType = String(60)


# This is the name of the column added in most of the tables and it contains
# information for the last edition of the row. In case the update is done
# from Airflow DAG it will contain the DAG RUN_ID, which contains a timestamp.
# In case the edition is then by running the app manually, then the column
# will contain timestamp + the value of USER env var.
EDIT_STAMP = 'edit_stamp'

# Possible values for examination_score.examination_type
EXAM_TYPE_MANDATORY = 'Задължителен'
EXAM_TYPE_ELECTIVE = 'Избираем'
EXAM_TYPE_NOT_APPLICABLE = 'Неприложим'

# Possible values for examination.month (stored in Bulgarian; the CLI/app
# input values are the English month names, mapped via MONTH_TRANSLATION)
MONTH_JUNE = 'Юни'
MONTH_SEPTEMBER = 'Септември'
MONTH_TRANSLATION = {'june': MONTH_JUNE, 'september': MONTH_SEPTEMBER}


# Describes the administrative territorial unit Region -> Област.
# The ID is a string which in most of the cases should be the wikidata URI
# of the region subject.
# There's one special case for the Bulgarian schools in foreign countries,
# their region is `Чужбина` for id and name.
#
# There area_id, longitude and latitude are extracted from wikidata.
Region: Table = Table(
    'region',
    Models,
    Column('id', WikidataId, primary_key=True),
    Column('name', String(20)),
    Column('area_id', AreaId),
    Column('longitude', Longitude),
    Column('latitude', Latitude),
    Column(EDIT_STAMP, EditStampType)
)


# Describes the administrative territorial unit Municipality -> Община.
# Check the comments for Region model, all of them are applicable here.
Municipality: Table = Table(
    'municipality',
    Models,
    Column('id', WikidataId, primary_key=True),
    Column('name', String(20)),
    Column('region_id', ForeignKey('region.id'), nullable=False),
    Column('area_id', AreaId),
    Column('longitude', Longitude),
    Column('latitude', Latitude),
    Column(EDIT_STAMP, EditStampType)
)


# Describes the cities and villages.
# Check the comments for Region model, all of them are applicable here.
# The `type` column has two possible values - `село` and `град`.
Place: Table = Table(
    'place',
    Models,
    Column('id', WikidataId, primary_key=True),
    Column('name', String(40)),
    Column('municipality_id', ForeignKey('municipality.id'), nullable=False),
    Column('type', String(4)),
    Column('area_id', AreaId),
    Column('longitude', Longitude),
    Column('latitude', Latitude),
    Column(EDIT_STAMP, EditStampType)
)


# Describes the bulgarian schools.
# The ID is string value found in wikidata or in the NVO and DZI CSV files.
# The wikidata property for bg_school_id is wdt:P9034.
# In the CSV files school_id is known differently - "Код по АДМИН", "Код" or "Код по НЕИСПОУ"
# and it is assumed to be unique and the same for each school in all CSV files.
#
# The name of the school is the value from wikidata or from the CSV file where
# certain school is found for the first time. On subsequent imports if a
# school is found by its id in the database, the name will not be updated.
School: Table = Table(
    'school',
    Models,
    Column('id', String(10), primary_key=True),
    Column('name', String(150), nullable=False),
    Column('place_id', ForeignKey('place.id'), nullable=False),
    Column('longitude', Longitude),
    Column('latitude', Latitude),
    Column('wikidata_id', WikidataId),
    # The following columns describe the institution type and funding as
    # given in the official list of schools and kindergartens (the
    # "Adresi_DG_Uchilishta" spreadsheet). They are empty for schools
    # imported from wikidata or NVO/DZI CSV files.
    Column('institution_type', String(60)),
    Column('detailed_type', String(100)),
    Column('funding_type', String(20)),
    Column('funded_by', String(100)),
    Column(EDIT_STAMP, EditStampType)
)


# Describes one address (building) of a school or kindergarten.
# A school may have several addresses - the main one and branches
# (filiali). Each row of the "Adresi_DG_Uchilishta" spreadsheet becomes
# one record here.
SchoolAddress: Table = Table(
    'school_address',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('school_id', ForeignKey('school.id', ondelete='CASCADE'), nullable=False),
    # "Наименование на адрес на осъществяване на дейността" - e.g.
    # "Основен адрес", "Филиал 1"
    Column('name', String(150)),
    # "Тип на сградата" - учебна сграда, общежитие
    Column('building_type', String(30)),
    # "Код от кадастъра"
    Column('cadastral_code', String(100)),
    # street address - "Адрес на осъществяване на дейността"
    Column('address', String(250)),
    Column('place_id', ForeignKey('place.id'), nullable=False),
    Column('longitude', Longitude),
    Column('latitude', Latitude),
    Column(EDIT_STAMP, EditStampType),

    Index(
        'ix_school_address_unique',
        'school_id', 'name', 'address', 'cadastral_code', 'building_type',
        'longitude', 'latitude',
        unique=True
    )
)


# Examination table representation one examination session or "Изпитна сесия".
# An examination session is described
# * with type of the session - 'nvo' or 'dzi'
# * with year - possible values 2024, 2023, etc
# * with grade_level
#   * for NVO possible values are 4, 7 and 10
#   * for DZI the value is always 12
# * max_possible_score - describes the max possible score, it could be 6
#   for DZI and 65 or 100 for NVO.
#
Examination: Table = Table(
    'examination',
    Models,
    # id is an autoincremented integer (serial in postgres), the session is
    # identified by the combination of type, year, month and grade_level
    Column('id', Integer, primary_key=True, autoincrement=True),

    # type will be НВО or ДЗИ
    Column('type', String(5)),
    Column('year', Integer),
    Column('month', String(20)),
    Column('grade_level', Integer),
    Column(EDIT_STAMP, EditStampType)
)


# Examination score table supplements the Examination table.
# In this table each record describes the result:
# * of given school - school_id
# * on given subject - this is the unique abbreviation of the subject, check
#   the documentation of SubjectItem class in db_manage.py
# * people - number of attended people on that subject from that school
# * score - the average score of the attendees
#
ExaminationScore: Table = Table(
    'examination_score',
    Models,

    # id is an autoincremented integer (serial in postgres)
    Column('id', Integer, primary_key=True, autoincrement=True),

    Column('examination_id', ForeignKey('examination.id',ondelete='CASCADE'), nullable=False),
    Column('school_id', ForeignKey('school.id',ondelete='CASCADE'), nullable=False),

    # subject will be МАТ, БЕЛ,...
    Column('subject', String(10), nullable=False),
    # Задължителен or Избираем or Неприложим (for NVO)
    # NB: `default` is applied by SQLAlchemy on insert, `server_default` is
    # the DDL DEFAULT - it is what backfills existing rows in migrations.
    Column('examination_type', String(20), nullable=False, default=EXAM_TYPE_NOT_APPLICABLE, server_default=text(f"'{EXAM_TYPE_NOT_APPLICABLE}'")),
    Column('subject_level', String(10), nullable=False, default='', server_default=text("''")),
    # ООП or ПП, '-' for old values without preparation type info
    Column('preparation_type', String(5), nullable=False, default='-', server_default=text("'-'")),
    # С или без валидация
    Column('with_validation', Boolean, nullable=False, default=False, server_default=text('false')),

    Column('people', Integer),
    Column('score', Numeric),
    Column(EDIT_STAMP, EditStampType),

    # the former compound primary key is now a unique index, extended with
    # preparation_type and with_validation
    Index(
        'ix_examination_score_unique',
        'examination_id', 'school_id', 'subject', 'examination_type',
        'subject_level', 'with_validation', 'preparation_type',
        unique=True
    )
)


# This table describes all possible Subjects and their different
# abbreviations.
# Check the documentation of SubjectItem class in db_manage.py
Subject: Table = Table(
    'subject',
    Models,

    Column('id', String(10), primary_key=True),
    Column('name', String(120)),
    Column('abbreviations', String(30)),
    Column(EDIT_STAMP, EditStampType)
)
