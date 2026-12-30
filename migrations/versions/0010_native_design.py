"""Remember the connected app identity for Home links; retain all project data."""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("workspaces", sa.Column("app_id", sa.String(40), nullable=True))


def downgrade():
    op.drop_column("workspaces", "app_id")
