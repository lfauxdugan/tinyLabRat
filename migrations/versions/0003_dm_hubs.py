"""One persistent DM hub and consolidated notifications per workspace/person."""

import json
import time
import uuid

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "user_hubs",
        sa.Column(
            "team_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", sa.String(40), primary_key=True),
        sa.Column("channel_id", sa.String(40)),
        sa.Column("message_ts", sa.String(40)),
        sa.Column("digest_ts", sa.String(40)),
        sa.Column("last_digest_at", sa.Float, nullable=False),
        sa.Column("notification_mode", sa.String(20), nullable=False),
        sa.Column("page", sa.Integer, nullable=False),
        sa.Column("mode", sa.String(20), nullable=False),
        sa.Column("banner", sa.Text, nullable=False),
        sa.Column("created_at", sa.Float, nullable=False),
        sa.Column("welcomed_at", sa.Float, nullable=False),
    )
    op.create_table(
        "hub_notices",
        sa.Column(
            "team_id", sa.String(40), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", sa.String(40), primary_key=True),
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("reason", sa.String(20), nullable=False),
    )
    connection = op.get_bind()
    people = list(
        connection.execute(
            sa.text(
                "SELECT team_id,user_id FROM task_members UNION SELECT team_id,creator_id AS user_id FROM tasks"
            )
        ).mappings()
    )
    for p in people:
        connection.execute(
            sa.text(
                "INSERT INTO user_hubs (team_id,user_id,last_digest_at,notification_mode,page,mode,banner,created_at,welcomed_at) VALUES (:team,:user,0,'daily',0,'active','',0,0)"
            ),
            {"team": p["team_id"], "user": p["user_id"]},
        )

        key = "hub-refresh:" + p["user_id"]
        # This key was not used before this migration.
        connection.execute(
            sa.text(
                "INSERT INTO jobs (id,team_id,key,kind,payload,run_at,done,attempts) VALUES (:id,:team,:key,'hub_refresh',:payload,:now,:done,0)"
            ),
            {
                "id": str(uuid.uuid4()),
                "team": p["team_id"],
                "key": key,
                "payload": json.dumps({"user": p["user_id"]}),
                "now": time.time(),
                "done": False,
            },
        )
    # Backfill onboarding for channels already used before the event subscription was added.
    channels = list(
        connection.execute(
            sa.text("SELECT team_id,channel_id FROM tasks UNION SELECT team_id,channel_id FROM dashboards")
        ).mappings()
    )
    for channel in channels:
        bot = connection.execute(
            sa.text("SELECT bot_id FROM workspaces WHERE id=:team"), {"team": channel["team_id"]}
        ).scalar_one()
        connection.execute(
            sa.text(
                "INSERT INTO jobs (id,team_id,key,kind,payload,run_at,done,attempts) VALUES (:id,:team,:key,'channel_welcome',:payload,:now,:done,0)"
            ),
            {
                "id": str(uuid.uuid4()),
                "team": channel["team_id"],
                "key": "hub-intro:" + channel["channel_id"],
                "payload": json.dumps({"channel": channel["channel_id"], "user": bot}),
                "now": time.time(),
                "done": False,
            },
        )


def downgrade():
    op.drop_table("hub_notices")
    op.drop_table("user_hubs")
