"""add five theme candidate classification

Revision ID: 8e022924c0e0
Revises: 4e01bc37b746
Create Date: 2026-12-17 02:18:37.574591

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '8e022924c0e0'
down_revision: Union[str, Sequence[str], None] = '4e01bc37b746'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    columns = [column["name"] for column in sa.inspect(op.get_bind()).get_columns("bulk_candidates")]
    if "research_themes" not in columns:
        op.add_column('bulk_candidates', sa.Column('research_themes', sa.JSON(), server_default='[]', nullable=False))



def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column('bulk_candidates', 'research_themes')
