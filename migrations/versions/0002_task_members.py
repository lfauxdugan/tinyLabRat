"""Per-member task progress and private delivery references; preserve existing assignments."""

import json
import time
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "task_members",
        sa.Column("team_id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("user_id", sa.String(40), primary_key=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("completed_at", sa.Float),
        sa.Column("dm_channel", sa.String(40)),
        sa.Column("dm_ts", sa.String(40)),
        sa.ForeignKeyConstraint(["team_id", "task_id"], ["tasks.team_id", "tasks.id"], ondelete="CASCADE"),
    )
    op.execute(
        sa.text(
            "INSERT INTO task_members (team_id, task_id, user_id, status, completed_at) "
            "SELECT team_id, id, assignee_id, status, completed_at FROM tasks"
        )
    )
    connection = op.get_bind()
    # Existing public detail messages are withdrawn by the worker; do not discard their references.
    for row in connection.execute(sa.text("SELECT id, team_id FROM tasks")).mappings():
        connection.execute(
            sa.text(
                "INSERT INTO jobs (id, team_id, key, kind, task_id, payload, run_at, done, attempts) "
                "VALUES (:id, :team, :key, 'task_message', :task, :payload, :now, :done, 0)"
            ),
            {
                "id": str(uuid.uuid4()),
                "team": row["team_id"],
                "key": "private-migration:" + row["id"],
                "task": row["id"],
                "payload": json.dumps({}),
                "now": time.time(),
                "done": False,
            },
        )


def downgrade():
    connection = op.get_bind()
    if connection.execute(
        sa.text("SELECT task_id FROM task_members GROUP BY task_id HAVING COUNT(*) > 1")
    ).first():
        raise RuntimeError(
            "Cannot downgrade multi-member tasks without losing assignments. Export and resolve them first."
        )
    op.drop_table("task_members")
