"""Freeform section text; existing structured sections keep their type and rows."""

import time

import sqlalchemy as sa
from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("project_sections", sa.Column("note", sa.Text, nullable=False, server_default=""))
    op.get_bind().execute(
        sa.text(
            "UPDATE jobs SET done=:done,run_at=:now,attempts=0 WHERE kind IN ('hub_refresh','dashboard')"
        ),
        {"done": False, "now": time.time()},
    )


def downgrade():
    count = (
        op.get_bind().execute(sa.text("SELECT COUNT(*) FROM project_sections WHERE note <> ''")).scalar_one()
    )
    if count:
        raise RuntimeError(
            "Cannot remove freeform text while notes exist. Export them and use a backup before downgrading."
        )
    op.drop_column("project_sections", "note")
