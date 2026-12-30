"""Refresh everyone's controls and introduce members missed by older installations."""

import json
import time
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    bind = op.get_bind()
    now = time.time()
    bind.execute(
        sa.text("UPDATE jobs SET done=:done,run_at=:now,attempts=0 WHERE kind='hub_refresh'"),
        {"done": False, "now": now},
    )
    # Reuse the normal welcome worker: it verifies current bot/channel membership,
    # excludes bots, and updates existing hubs without another welcome message.
    channels = bind.execute(
        sa.text("SELECT team_id,channel_id FROM dashboards UNION SELECT team_id,channel_id FROM tasks")
    ).all()
    for team, channel in channels:
        bot = bind.execute(sa.text("SELECT bot_id FROM workspaces WHERE id=:team"), {"team": team}).scalar()
        if bot:
            bind.execute(
                sa.text(
                    "INSERT INTO jobs (id,team_id,key,kind,payload,run_at,done,attempts) "
                    "VALUES (:id,:team,:key,'channel_welcome',:payload,:now,:done,0)"
                ),
                {
                    "id": str(uuid.uuid4()),
                    "team": team,
                    "key": f"channel-access-v7:{channel}",
                    "payload": json.dumps({"channel": channel, "user": bot}),
                    "now": now,
                    "done": False,
                },
            )


def downgrade():
    op.get_bind().execute(sa.text("DELETE FROM jobs WHERE key LIKE 'channel-access-v7:%'"))
