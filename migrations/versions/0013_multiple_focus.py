"""Allow multiple focus milestones, preserving the previous chosen milestone."""

import json

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "project_sections", sa.Column("focus_row_ids", sa.Text(), nullable=False, server_default="[]")
    )
    sections = sa.table(
        "project_sections", sa.column("id"), sa.column("focus_row_id"), sa.column("focus_row_ids")
    )
    connection = op.get_bind()
    for section_id, row_id in connection.execute(
        sa.select(sections.c.id, sections.c.focus_row_id).where(sections.c.focus_row_id.is_not(None))
    ):
        connection.execute(
            sections.update().where(sections.c.id == section_id).values(focus_row_ids=json.dumps([row_id]))
        )


def downgrade():
    op.drop_column("project_sections", "focus_row_ids")
