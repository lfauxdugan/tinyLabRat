import json
import time

from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import personal_tasks_modal
from tinylabrat.service import change_status, create_task, personal_tasks


def text(view):
    return json.dumps(view, ensure_ascii=False)


def test_personal_view_spans_channels_and_uses_personal_completion(db):
    with db.begin() as s:
        a = create_task(s, "T1", "LEAD", data(title="Across channel one", assignee_ids=["A", "B"]), "v1")
        create_task(
            s, "T1", "LEAD", data(title="Across channel two", channel_id="C2", assignee_ids=["A"]), "v2"
        )
        create_task(s, "T1", "LEAD", data(title="Someone else's task", assignee_ids=["B"]), "v3")
        create_task(s, "T2", "LEAD", data(title="Another workspace", assignee_ids=["A"]), "v4")
        change_status(s, "T1", "A", a.id, "completed", "a")
        assert [t.title for t in personal_tasks(s, "T1", "A")] == ["Across channel two"]
        assert [t.title for t in personal_tasks(s, "T1", "A", "completed")] == ["Across channel one"]
        assert len(personal_tasks(s, "T1", "B")) == 2
        assert len(personal_tasks(s, "T1", "LEAD", "delegated")) == 3


def test_pagination_reaches_all_items_and_handles_last_page_after_completion(db):
    with db.begin() as s:
        for i in range(15):
            create_task(
                s,
                "T1",
                "LEAD",
                data(title=f"Task-{i:02}", due_at=time.time() + 1000 + i, assignee_ids=["A", "B"]),
                f"v{i}",
            )
        items = personal_tasks(s, "T1", "A")
        views = [personal_tasks_modal(items, "A", page) for page in range(3)]
        for i in range(15):
            assert sum(f"Task-{i:02}" in text(v) for v in views) == 1
        assert "Page 3 of 3" in text(views[2])
        assert all(len(v["blocks"]) <= 100 for v in views)
        assert "mine_next" not in text(views[2])
        assert json.loads(personal_tasks_modal(items[:6], "A", page=999)["private_metadata"])["page"] == 0


def test_empty_view_and_counters(db):
    assert "caught up" in text(personal_tasks_modal([], "A"))
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"]), "v")
        change_status(s, "T1", "A", t.id, "blocked", "a")
        t.due_at = time.time() - 1
        v = personal_tasks_modal(personal_tasks(s, "T1", "A"), "A")
        assert "1 outstanding · 1 overdue · 1 blocked" in text(v)


def test_socket_personal_command_pagination_and_complete_refresh(db, config, monkeypatch):
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *a, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["A", "BOT"]}
    )
    opened, updated = [], []
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_open", lambda self, **kw: opened.append(kw) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_update", lambda self, **kw: updated.append(kw) or {"ok": True}
    )
    with db.begin() as s:
        for i in range(8):
            create_task(
                s,
                "T1",
                "LEAD",
                data(title=f"Mine-{i}", assignee_ids=["A"], due_at=time.time() + 1000 + i),
                f"v{i}",
            )
        create_task(s, "T1", "LEAD", data(title="PRIVATE TO B", assignee_ids=["B"]), "private")
        create_task(s, "T2", "LEAD", data(title="OTHER TENANT", assignee_ids=["A"]), "other")
    app = build_bolt(config, db)

    def send(kind, payload):
        return run_bolt_app(app, SocketModeRequest(type=kind, envelope_id="test", payload=payload))

    response = send(
        "slash_commands",
        {
            "team_id": "T1",
            "user_id": "A",
            "channel_id": "C9",
            "command": "/slackassist",
            "text": "mine",
            "trigger_id": "trigger",
        },
    )
    assert response.status == 200
    v = opened[-1]["view"]
    assert "PRIVATE TO B" not in text(v) and "OTHER TENANT" not in text(v)
    body = {
        "type": "block_actions",
        "team": {"id": "T1"},
        "user": {"id": "A"},
        "view": {**v, "id": "VIEW1", "hash": "hash"},
        "actions": [{"action_id": "mine_next", "value": "1"}],
    }
    assert send("interactive", body).status == 200
    assert "Mine-6" in text(updated[-1]["view"]) and "Mine-0" not in text(updated[-1]["view"])
    with db() as s:
        last_id = personal_tasks(s, "T1", "A")[-1].id
    body["view"] = {**updated[-1]["view"], "id": "VIEW1", "hash": "hash"}
    body["actions"] = [{"action_id": "status_completed", "value": last_id, "action_ts": "a1"}]
    assert send("interactive", body).status == 200
    assert "7 outstanding" in text(updated[-1]["view"])
    body["actions"] = [{"action_id": "mine_filter", "selected_option": {"value": "completed"}}]
    assert send("interactive", body).status == 200
    assert "1 completed" in text(updated[-1]["view"])
    assert "Mine-7" in text(updated[-1]["view"])
