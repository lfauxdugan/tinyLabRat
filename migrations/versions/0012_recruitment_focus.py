"""Store the selected shared recruitment milestone without changing existing goals."""

import sqlalchemy as sa
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("project_sections", sa.Column("focus_row_id", sa.String(36), nullable=True))


def downgrade():
    op.drop_column("project_sections", "focus_row_id")
