"""Private presentation preferences for the project workspace."""

import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_hubs", sa.Column("home_state", sa.Text, nullable=False, server_default="{}"))


def downgrade():
    op.drop_column("user_hubs", "home_state")
