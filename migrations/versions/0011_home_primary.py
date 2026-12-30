"""Make channel messages opt-in without removing project or message references."""

import json
import time
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "dashboards", sa.Column("shortcut_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.add_column(
        "dashboards", sa.Column("message_kind", sa.String(20), nullable=False, server_default="legacy")
    )
    # Queue retirement in every runtime, including the optional HTTP worker.
    bind = op.get_bind()
    dashboards = sa.table(
        "dashboards", sa.column("team_id"), sa.column("channel_id"), sa.column("message_ts")
    )
    jobs = sa.table(
        "jobs",
        sa.column("id"),
        sa.column("team_id"),
        sa.column("key"),
        sa.column("kind"),
        sa.column("payload"),
        sa.column("run_at"),
        sa.column("done", sa.Boolean()),
        sa.column("attempts"),
        sa.column("last_error"),
    )
    for team, channel in bind.execute(
        sa.select(dashboards.c.team_id, dashboards.c.channel_id).where(dashboards.c.message_ts.is_not(None))
    ):
        condition = sa.and_(jobs.c.team_id == team, jobs.c.key == f"dashboard:{channel}")
        values = dict(
            payload=json.dumps({"channel": channel}),
            run_at=time.time(),
            done=False,
            attempts=0,
            last_error=None,
        )
        if bind.execute(sa.select(jobs.c.id).where(condition)).first():
            bind.execute(jobs.update().where(condition).values(**values))
        else:
            bind.execute(
                jobs.insert().values(
                    id=str(uuid.uuid4()), team_id=team, key=f"dashboard:{channel}", kind="dashboard", **values
                )
            )


def downgrade():
    op.drop_column("dashboards", "message_kind")
    op.drop_column("dashboards", "shortcut_enabled")
