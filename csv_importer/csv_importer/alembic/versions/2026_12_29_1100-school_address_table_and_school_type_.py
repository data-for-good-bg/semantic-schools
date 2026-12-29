"""school_address table and school type/funding columns (squashed)

Squashed migration combining the intermediate revisions of this feature.

Revision ID: 4933f67e066d
Revises: 964f79162b24
Create Date: 2026-12-29 11:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '4933f67e066d'
down_revision: Union[str, None] = '964f79162b24'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('school_address',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('school_id', sa.String(length=10), nullable=False),
    sa.Column('name', sa.String(length=150), nullable=True),
    sa.Column('building_type', sa.String(length=30), nullable=True),
    sa.Column('cadastral_code', sa.String(length=100), nullable=True),
    sa.Column('address', sa.String(length=250), nullable=True),
    sa.Column('place_id', sa.String(length=100), nullable=False),
    sa.Column('longitude', sa.String(length=15), nullable=True),
    sa.Column('latitude', sa.String(length=15), nullable=True),
    sa.Column('edit_stamp', sa.String(length=60), nullable=True),
    sa.ForeignKeyConstraint(['place_id'], ['place.id'], ),
    sa.ForeignKeyConstraint(['school_id'], ['school.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_school_address_unique', 'school_address',
                    ['school_id', 'name', 'address', 'cadastral_code', 'building_type', 'longitude', 'latitude'],
                    unique=True)
    op.add_column('school', sa.Column('institution_type', sa.String(length=60), nullable=True))
    op.add_column('school', sa.Column('detailed_type', sa.String(length=100), nullable=True))
    op.add_column('school', sa.Column('funding_type', sa.String(length=20), nullable=True))
    op.add_column('school', sa.Column('funded_by', sa.String(length=100), nullable=True))


def downgrade() -> None:
    op.drop_column('school', 'funded_by')
    op.drop_column('school', 'funding_type')
    op.drop_column('school', 'detailed_type')
    op.drop_column('school', 'institution_type')
    op.drop_index('ix_school_address_unique', table_name='school_address')
    op.drop_table('school_address')
