"""Remember who has opened the private App Home dashboard."""

import sqlalchemy as sa
from alembic import op

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "user_hubs", sa.Column("home_enabled", sa.Boolean, nullable=False, server_default=sa.false())
    )


def downgrade():
    op.get_bind().execute(sa.text("DELETE FROM jobs WHERE kind='home_refresh'"))
    op.drop_column("user_hubs", "home_enabled")
