"""Leader editor sessions and typed recruitment/role sections."""

import time

import sqlalchemy as sa
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("user_hubs", sa.Column("editor_until", sa.Float, nullable=False, server_default="0"))
    op.add_column(
        "project_sections", sa.Column("kind", sa.String(20), nullable=False, server_default="general")
    )
    op.add_column("project_rows", sa.Column("population", sa.String(40)))
    op.add_column("project_rows", sa.Column("visit", sa.String(40)))
    op.add_column("dashboards", sa.Column("population", sa.String(40)))
    connection = op.get_bind()
    connection.execute(sa.text("UPDATE dashboards SET section_id=NULL,section_page=0"))
    connection.execute(
        sa.text(
            "UPDATE jobs SET done=:done,run_at=:now,attempts=0 WHERE kind IN ('hub_refresh','dashboard')"
        ),
        {"done": False, "now": time.time()},
    )


def downgrade():
    op.drop_column("dashboards", "population")
    op.drop_column("project_rows", "visit")
    op.drop_column("project_rows", "population")
    op.drop_column("project_sections", "kind")
    op.drop_column("user_hubs", "editor_until")
