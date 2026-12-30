import time
import uuid

from sqlalchemy import (
    Boolean,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    false,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def uid():
    return str(uuid.uuid4())


class Base(DeclarativeBase):
    pass


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    token: Mapped[str] = mapped_column(Text)  # Fernet ciphertext only
    bot_id: Mapped[str] = mapped_column(String(40))
    owner_id: Mapped[str] = mapped_column(String(40))
    installed_at: Mapped[float] = mapped_column(Float, default=time.time)
    app_id: Mapped[str | None] = mapped_column(String(40), nullable=True)


class Role(Base):
    __tablename__ = "roles"
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    role: Mapped[str] = mapped_column(String(20), default="manager")


class OAuthState(Base):
    __tablename__ = "oauth_states"
    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires: Mapped[float] = mapped_column(Float)


class Task(Base):
    __tablename__ = "tasks"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    channel_id: Mapped[str] = mapped_column(String(40))
    creator_id: Mapped[str] = mapped_column(String(40))
    assignee_id: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(150))
    description: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(20), default="normal")
    status: Mapped[str] = mapped_column(String(30), default="not_started")
    due_at: Mapped[float] = mapped_column(Float)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    completed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    message_ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    members: Mapped[list["TaskMember"]] = relationship(
        back_populates="task", cascade="all, delete-orphan", lazy="selectin", order_by="TaskMember.user_id"
    )
    __table_args__ = (UniqueConstraint("team_id", "id"),)


class TaskMember(Base):
    __tablename__ = "task_members"
    team_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    status: Mapped[str] = mapped_column(String(30), default="not_started")
    completed_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    hidden: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    dm_channel: Mapped[str | None] = mapped_column(String(40), nullable=True)
    dm_ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    task: Mapped[Task] = relationship(back_populates="members")
    __table_args__ = (
        ForeignKeyConstraint(["team_id", "task_id"], ["tasks.team_id", "tasks.id"], ondelete="CASCADE"),
    )


class Dashboard(Base):
    __tablename__ = "dashboards"
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    channel_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    message_ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    refreshed_at: Mapped[float] = mapped_column(Float, default=0)
    pinned: Mapped[bool] = mapped_column(Boolean, default=False)
    shortcut_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    message_kind: Mapped[str] = mapped_column(String(20), default="legacy", server_default="legacy")
    section_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    section_page: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    population: Mapped[str | None] = mapped_column(String(40), nullable=True)


class ProjectSection(Base):
    __tablename__ = "project_sections"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    team_id: Mapped[str] = mapped_column(String(40), index=True)
    channel_id: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(60))
    kind: Mapped[str] = mapped_column(String(20), default="general", server_default="general")
    note: Mapped[str] = mapped_column(Text, default="", server_default="")
    focus_row_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    focus_row_ids: Mapped[str] = mapped_column(Text, default="[]", server_default="[]")
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    rows: Mapped[list["ProjectRow"]] = relationship(
        cascade="all, delete-orphan", lazy="selectin", order_by="ProjectRow.created_at, ProjectRow.id"
    )
    __table_args__ = (
        ForeignKeyConstraint(
            ["team_id", "channel_id"], ["dashboards.team_id", "dashboards.channel_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("team_id", "id"),
    )


class ProjectRow(Base):
    __tablename__ = "project_rows"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    team_id: Mapped[str] = mapped_column(String(40))
    section_id: Mapped[str] = mapped_column(String(36))
    title: Mapped[str] = mapped_column(String(100))
    assignees: Mapped[str] = mapped_column(Text, default="[]")
    current: Mapped[int] = mapped_column(Integer, default=0)
    target: Mapped[int] = mapped_column(Integer, default=1)
    population: Mapped[str | None] = mapped_column(String(40), nullable=True)
    visit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[float] = mapped_column(Float, default=time.time)
    __table_args__ = (
        ForeignKeyConstraint(
            ["team_id", "section_id"], ["project_sections.team_id", "project_sections.id"], ondelete="CASCADE"
        ),
    )


class UserHub(Base):
    __tablename__ = "user_hubs"
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    channel_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    message_ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # Latest daily digest (or a recorded notice from an older release).
    digest_ts: Mapped[str | None] = mapped_column(String(40), nullable=True)
    last_digest_at: Mapped[float] = mapped_column(Float, default=0)
    notification_mode: Mapped[str] = mapped_column(String(20), default="daily")
    page: Mapped[int] = mapped_column(Integer, default=0)
    mode: Mapped[str] = mapped_column(String(20), default="active")
    banner: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[float] = mapped_column(Float, default=0)
    welcomed_at: Mapped[float] = mapped_column(Float, default=0)
    editor_until: Mapped[float] = mapped_column(Float, default=0, server_default="0")
    home_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    home_state: Mapped[str] = mapped_column(Text, default="{}", server_default="{}")


class HubNotice(Base):
    __tablename__ = "hub_notices"
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    task_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    reason: Mapped[str] = mapped_column(String(20))


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)
    team_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"), index=True)
    key: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(30))
    task_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    payload: Mapped[str] = mapped_column(Text, default="{}")
    run_at: Mapped[float] = mapped_column(Float, default=time.time)
    done: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(String(80), nullable=True)
    __table_args__ = (UniqueConstraint("team_id", "key"), Index("ix_jobs_due", "done", "run_at"))
