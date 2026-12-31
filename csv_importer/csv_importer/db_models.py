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
    MetaData, Table, Column, Index, ForeignKeyConstraint,
    Integer, String, ForeignKey, Numeric, Boolean, DateTime, text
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

# Sentinel value used in the stat dimension columns (stat_data.grade_level,
# stat_data.stat_subject_id) when the dimension is not applicable to the stat,
# e.g. school-level stats have no grade or subject. Note this is a different
# form than EXAM_TYPE_NOT_APPLICABLE ('Неприложим') used for exam scores.
# A row with this value exists in stat_grade_level and stat_subject,
# seeded by init-db.
NOT_APPLICABLE = 'Неприложимо'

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


# ---------------------------------------------------------------------------
# Statistics tables.
#
# These tables store the school statistics imported from the official
# spreadsheets (see the 2026/ directory and csv_importer/stat_schemas/*.yaml).
# Each stat_data row is a single measured value: at one point in time
# (stat_snapshot), about one school, of one stat type, optionally broken
# down by grade and/or subject. Dimensions that do not apply carry the
# NOT_APPLICABLE sentinel value.
# ---------------------------------------------------------------------------

# Point in time / source file of a stats import. The source_file is the
# basename of the imported spreadsheet; file_title is the long title row
# of that spreadsheet, stored verbatim.
StatSnapshot: Table = Table(
    'stat_snapshot',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('school_year', String(9), nullable=False),   # '2026/2027'
    Column('as_of', String(20)),                      # e.g. '22.10.2026', nullable
    Column('source_file', String(200)),
    Column('file_title', String(1000)),
    Column(EDIT_STAMP, EditStampType),
    Index('ix_stat_snapshot_unique', 'school_year', 'source_file', unique=True)
)

# Vocabulary of stat kinds: 'students', 'classes', 'cdo_groups',
# 'pedagogical_staff'. Seeded by init-db.
StatType: Table = Table(
    'stat_type',
    Models,
    Column('id', String(30), primary_key=True),
    Column('name', String(120)),
    Column(EDIT_STAMP, EditStampType)
)

# Vocabulary of stat dimensions: 'grade', 'subject'. The refers_to column
# documents which lookup table holds the dimension values.
StatDimension: Table = Table(
    'stat_dimension',
    Models,
    Column('id', String(30), primary_key=True),
    Column('name', String(120)),
    Column('refers_to', String(100)),   # 'stat_grade_level.grade_level' / 'stat_subject.id'
    Column(EDIT_STAMP, EditStampType)
)

# Grade levels exactly as written in the spreadsheets, e.g. 'I клас',
# 'XII клас', 'I курс след средно образование'. Seeded by init-db, includes
# a NOT_APPLICABLE sentinel row.
StatGradeLevel: Table = Table(
    'stat_grade_level',
    Models,
    Column('grade_level', String(60), primary_key=True),
    Column(EDIT_STAMP, EditStampType)
)

# Subjects as used by the stats spreadsheets. subject_id links to the exam
# subject table where applicable; NULL means the label is a group of
# subjects (e.g. 'Чужди езици'). Seeded by init-db, includes a
# NOT_APPLICABLE sentinel row.
StatSubject: Table = Table(
    'stat_subject',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('name', String(120), nullable=False),
    Column('subject_id', ForeignKey('subject.id'), nullable=True),
    Column(EDIT_STAMP, EditStampType),
    Index('ix_stat_subject_name', 'name', unique=True)
)

# Declares which stat types a given snapshot (source file) contains.
StatSnapshotStat: Table = Table(
    'stat_snapshot_stat',
    Models,
    Column('snapshot_id', ForeignKey('stat_snapshot.id'), primary_key=True),
    Column('stat_type_id', ForeignKey('stat_type.id'), primary_key=True),
    Column(EDIT_STAMP, EditStampType)
)

# Declares which dimensions each stat type has in a given snapshot.
StatSnapshotStatDimension: Table = Table(
    'stat_snapshot_stat_dimension',
    Models,
    Column('snapshot_id', ForeignKey('stat_snapshot.id'), primary_key=True),
    Column('stat_type_id', String(30), primary_key=True),
    Column('dimension_id', ForeignKey('stat_dimension.id'), primary_key=True),
    ForeignKeyConstraint(
        ['snapshot_id', 'stat_type_id'],
        ['stat_snapshot_stat.snapshot_id', 'stat_snapshot_stat.stat_type_id']
    ),
    Column(EDIT_STAMP, EditStampType)
)

# The stats themselves. Core identity: snapshot + school + stat type.
# grade_level / stat_subject_id are the dimensions; when not applicable
# they hold the NOT_APPLICABLE sentinel (the columns are NOT NULL).
StatData: Table = Table(
    'stat_data',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('snapshot_id', ForeignKey('stat_snapshot.id'), nullable=False),
    Column('school_id', ForeignKey('school.id', ondelete='CASCADE'), nullable=False),
    Column('stat_type_id', ForeignKey('stat_type.id'), nullable=False),
    Column('grade_level', ForeignKey('stat_grade_level.grade_level'), nullable=False),
    Column('stat_subject_id', ForeignKey('stat_subject.id'), nullable=False),
    Column('value', Integer, nullable=False),
    Column(EDIT_STAMP, EditStampType),
    Index(
        'ix_stat_data_unique',
        'snapshot_id', 'school_id', 'stat_type_id', 'grade_level', 'stat_subject_id',
        unique=True
    )
)


# SQL definition of the v_stat_snapshot_content view, created by the alembic
# migration. One row per (snapshot, stat type, dimension): shows which stats
# each imported file contains and with which dimensions. Kept here so the
# view definition lives next to the table definitions.
STAT_SNAPSHOT_CONTENT_VIEW_SQL = """
CREATE VIEW v_stat_snapshot_content AS
SELECT sn.id            AS snapshot_id,
       sn.school_year,
       sn.as_of,
       sn.source_file,
       sn.file_title,
       st.id            AS stat_type,
       d.id             AS dimension
FROM stat_snapshot sn
JOIN stat_snapshot_stat sss
  ON sss.snapshot_id = sn.id
JOIN stat_type st
  ON st.id = sss.stat_type_id
LEFT JOIN stat_snapshot_stat_dimension ssd
  ON ssd.snapshot_id = sss.snapshot_id
 AND ssd.stat_type_id = sss.stat_type_id
LEFT JOIN stat_dimension d
  ON d.id = ssd.dimension_id
"""


# ---------------------------------------------------------------------------
# Logging tables.
#
# These tables store the log records produced by the DB logging handler
# (csv_importer/db_logging.py). Each run of the CLI app (app.py) that is not
# a dry run opens one logging_session row; all log records emitted during that
# run are stored in logging_record, linked to their session. The session row
# is marked as ended (ended_at) when the run finishes.
# ---------------------------------------------------------------------------

LoggingSession: Table = Table(
    'logging_session',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('started_at', DateTime(timezone=True), nullable=False),
    Column('description', String(2000)),
    Column('ended_at', DateTime(timezone=True))
)

LoggingRecord: Table = Table(
    'logging_record',
    Models,
    Column('id', Integer, primary_key=True, autoincrement=True),
    Column('session_id', ForeignKey('logging_session.id', ondelete='CASCADE'), nullable=False),
    Column('level', String(10), nullable=False),
    Column('logger_name', String(200), nullable=False),
    Column('msg', String(4000), nullable=False),
    Column('timestamp', DateTime(timezone=True), nullable=False)
)
