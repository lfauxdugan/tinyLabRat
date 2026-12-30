import json
import time

import pytest
from sqlalchemy import select

from tinylabrat.blocks import safe, task_blocks
from tinylabrat.models import Dashboard, Job, Task, Workspace
from tinylabrat.service import Denied, change_status, create_task, delete_workspace, enable_dashboard, tasks


def data(**overrides):
    return {
        "title": "Ship the prototype",
        "description": "Check it",
        "channel_id": "C1",
        "assignee_id": "MEMBER",
        "due_at": time.time() + 172800,
        **overrides,
    }


def test_creation_is_idempotent_and_tenant_scoped(db):
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(), "view1")
        assert create_task(s, "T1", "LEAD", data(), "view1").id == t.id
        assert tasks(s, "T2") == []
        assert len(tasks(s, "T1")) == 1
        reminders = list(s.scalars(select(Job).where(Job.kind == "reminder")))
        assert {json.loads(j.payload)["label"] for j in reminders} == {"24h", "daily"}


@pytest.mark.parametrize("actor,team", [("OUTSIDER", "T1"), ("LEAD", "T2")])
def test_unauthorized_or_cross_tenant_modification(db, actor, team):
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(), "v")
        with pytest.raises(Denied):
            change_status(s, team, actor, t.id, "completed", "a")
        assert t.status == "not_started"


def test_members_assign_and_pin_without_installer_role(db):
    with db.begin() as s:
        task = create_task(s, "T1", "MEMBER", data(assignee_ids=["LEAD"]), "v")
        assert task.creator_id == "MEMBER" and task.members[0].user_id == "LEAD"
        enable_dashboard(s, "T1", "MEMBER", "C1")
        assert s.get(Dashboard, ("T1", "C1"))


def test_completion_cancels_reminders_and_replay_cannot_revert(db):
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(), "v")
        change_status(s, "T1", "MEMBER", t.id, "acknowledged", "a")
        change_status(s, "T1", "MEMBER", t.id, "in_progress", "b")
        change_status(s, "T1", "MEMBER", t.id, "acknowledged", "a")
        assert t.status == "in_progress"
        change_status(s, "T1", "MEMBER", t.id, "completed", "c")
        assert all(j.done for j in s.scalars(select(Job).where(Job.kind == "reminder")))
        change_status(s, "T1", "MEMBER", t.id, "blocked", "d")
        assert t.status == "completed"
        assert len(task_blocks(t)) == 2


def test_uninstall_only_removes_one_tenant(db):
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(), "v")
        create_task(s, "T2", "LEAD", data(), "v")
        enable_dashboard(s, "T1", "LEAD", "C1")
        delete_workspace(s, "T1")
        assert s.get(Workspace, "T1") is None
        assert tasks(s, "T1") == []
        assert len(tasks(s, "T2")) == 1
        assert s.get(Dashboard, ("T1", "C1")) is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"due_at": 1},
        {"title": " "},
        {"priority": "admin"},
        {"reminders": ["spam"]},
        {"description": "x" * 1501},
    ],
)
def test_invalid_input(db, overrides):
    with db.begin() as s:
        with pytest.raises(ValueError):
            create_task(s, "T1", "LEAD", data(**overrides), "v")
        assert list(s.scalars(select(Task))) == []


def test_slack_mentions_escaped():
    assert safe("<!channel> & <@U1>") == "&lt;!channel&gt; &amp; &lt;@U1&gt;"
