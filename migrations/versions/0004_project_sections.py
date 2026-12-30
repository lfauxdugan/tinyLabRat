"""Personal completed-list clearing and manually maintained project sections."""

import time

import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("task_members", sa.Column("hidden", sa.Boolean, nullable=False, server_default=sa.false()))
    op.add_column("dashboards", sa.Column("section_id", sa.String(36)))
    op.add_column("dashboards", sa.Column("section_page", sa.Integer, nullable=False, server_default="0"))
    op.create_table(
        "project_sections",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("team_id", sa.String(40), nullable=False),
        sa.Column("channel_id", sa.String(40), nullable=False),
        sa.Column("title", sa.String(60), nullable=False),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.ForeignKeyConstraint(
            ["team_id", "channel_id"], ["dashboards.team_id", "dashboards.channel_id"], ondelete="CASCADE"
        ),
        sa.UniqueConstraint("team_id", "id"),
    )
    op.create_index("ix_project_sections_team_id", "project_sections", ["team_id"])
    op.create_table(
        "project_rows",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("team_id", sa.String(40), nullable=False),
        sa.Column("section_id", sa.String(36), nullable=False),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("assignees", sa.Text, nullable=False),
        sa.Column("current", sa.Integer, nullable=False),
        sa.Column("target", sa.Integer, nullable=False),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.ForeignKeyConstraint(
            ["team_id", "section_id"], ["project_sections.team_id", "project_sections.id"], ondelete="CASCADE"
        ),
    )
    # Refresh existing messages in place on the next start.
    op.get_bind().execute(
        sa.text(
            "UPDATE jobs SET done=:done,run_at=:now,attempts=0 WHERE kind IN ('hub_refresh','dashboard')"
        ),
        {"done": False, "now": time.time()},
    )


def downgrade():
    op.drop_table("project_rows")
    op.drop_index("ix_project_sections_team_id", table_name="project_sections")
    op.drop_table("project_sections")
    op.drop_column("dashboards", "section_page")
    op.drop_column("dashboards", "section_id")
    op.drop_column("task_members", "hidden")
