"""stat tables + view v_stat_snapshot_content

Squashed migration combining the stat tables and the snapshot content view.

Revision ID: a97bf8f4aab0
Revises: 4933f67e066d
Create Date: 2026-12-30 21:30:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

from db_models import STAT_SNAPSHOT_CONTENT_VIEW_SQL


# revision identifiers, used by Alembic.
revision: str = 'a97bf8f4aab0'
down_revision: Union[str, None] = '4933f67e066d'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('stat_dimension',
    sa.Column('id', sa.String(length=30), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=True),
    sa.Column('refers_to', sa.String(length=100), nullable=True),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('stat_grade_level',
    sa.Column('grade_level', sa.String(length=60), nullable=False),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('grade_level')
    )
    op.create_table('stat_snapshot',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('school_year', sa.String(length=9), nullable=False),
    sa.Column('as_of', sa.String(length=20), nullable=True),
    sa.Column('source_file', sa.String(length=200), nullable=True),
    sa.Column('file_title', sa.String(length=1000), nullable=True),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_stat_snapshot_unique', 'stat_snapshot', ['school_year', 'source_file'], unique=True)
    op.create_table('stat_type',
    sa.Column('id', sa.String(length=30), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=True),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('stat_snapshot_stat',
    sa.Column('snapshot_id', sa.Integer(), nullable=False),
    sa.Column('stat_type_id', sa.String(length=30), nullable=False),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['snapshot_id'], ['stat_snapshot.id'], ),
    sa.ForeignKeyConstraint(['stat_type_id'], ['stat_type.id'], ),
    sa.PrimaryKeyConstraint('snapshot_id', 'stat_type_id')
    )
    op.create_table('stat_subject',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('subject_id', sa.String(length=10), nullable=True),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['subject_id'], ['subject.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_stat_subject_name', 'stat_subject', ['name'], unique=True)
    op.create_table('stat_snapshot_stat_dimension',
    sa.Column('snapshot_id', sa.Integer(), nullable=False),
    sa.Column('stat_type_id', sa.String(length=30), nullable=False),
    sa.Column('dimension_id', sa.String(length=30), nullable=False),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['dimension_id'], ['stat_dimension.id'], ),
    sa.ForeignKeyConstraint(['snapshot_id', 'stat_type_id'], ['stat_snapshot_stat.snapshot_id', 'stat_snapshot_stat.stat_type_id'], ),
    sa.ForeignKeyConstraint(['snapshot_id'], ['stat_snapshot.id'], ),
    sa.PrimaryKeyConstraint('snapshot_id', 'stat_type_id', 'dimension_id')
    )
    op.create_table('stat_data',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('snapshot_id', sa.Integer(), nullable=False),
    sa.Column('school_id', sa.String(length=10), nullable=False),
    sa.Column('stat_type_id', sa.String(length=30), nullable=False),
    sa.Column('grade_level', sa.String(length=60), nullable=False),
    sa.Column('stat_subject_id', sa.Integer(), nullable=False),
    sa.Column('value', sa.Integer(), nullable=False),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['grade_level'], ['stat_grade_level.grade_level'], ),
    sa.ForeignKeyConstraint(['school_id'], ['school.id'], ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['snapshot_id'], ['stat_snapshot.id'], ),
    sa.ForeignKeyConstraint(['stat_subject_id'], ['stat_subject.id'], ),
    sa.ForeignKeyConstraint(['stat_type_id'], ['stat_type.id'], ),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_stat_data_unique', 'stat_data', ['snapshot_id', 'school_id', 'stat_type_id', 'grade_level', 'stat_subject_id'], unique=True)
    op.execute(STAT_SNAPSHOT_CONTENT_VIEW_SQL)


def downgrade() -> None:
    op.execute('DROP VIEW v_stat_snapshot_content')
    op.drop_index('ix_stat_data_unique', table_name='stat_data')
    op.drop_table('stat_data')
    op.drop_table('stat_snapshot_stat_dimension')
    op.drop_index('ix_stat_subject_name', table_name='stat_subject')
    op.drop_table('stat_subject')
    op.drop_table('stat_snapshot_stat')
    op.drop_table('stat_type')
    op.drop_index('ix_stat_snapshot_unique', table_name='stat_snapshot')
    op.drop_table('stat_snapshot')
    op.drop_table('stat_grade_level')
    op.drop_table('stat_dimension')
