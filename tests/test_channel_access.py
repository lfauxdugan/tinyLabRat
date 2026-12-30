import json
import time

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest
from test_dm_hub import client, drain

from tinylabrat.app import build_bolt
from tinylabrat.blocks import assignment_modal
from tinylabrat.models import Workspace
from tinylabrat.project_blocks import editor_picker_modal
from tinylabrat.service import tasks


@pytest.fixture
def channel_app(db, config, monkeypatch):
    c = client()
    for method in ["conversations_info", "conversations_members", "users_info", "views_open", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    # A local installation that never linked an installer must work too.
    with db.begin() as s:
        s.get(Workspace, "T1").owner_id = "__pending__"
    app = build_bolt(config, db)

    def submit(modal, values, user="A", view_id="VIEW"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="test",
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "view": {
                        **modal,
                        "id": view_id,
                        "state": {"values": {k: {"value": v} for k, v in values.items()}},
                    },
                },
            ),
        )

    return c, submit


def assignment(assignees=None, everyone=False):
    return {
        "title": {"value": "A peer assigned this"},
        "description": {"value": ""},
        "project": {"selected_conversation": "C1"},
        "assignee": {"selected_users": assignees or ["B"]},
        "everyone": {"selected_options": [{"value": "everyone"}] if everyone else []},
        "due": {"selected_date_time": int(time.time() + 86400)},
        "priority": {"selected_option": {"value": "normal"}},
        "reminders": {"selected_options": []},
    }


@pytest.mark.parametrize("everyone", [False, True])
def test_member_assigns_peers_or_everyone_without_owner(db, channel_app, everyone):
    c, submit = channel_app
    result = submit(assignment_modal(), assignment(everyone=everyone))
    assert result.status == 200 and "errors" not in result.body
    drain(db, c)
    with db() as s:
        task = tasks(s, "T1")[0]
        assert task.creator_id == "A"
        assert {m.user_id for m in task.members} == ({"A", "B"} if everyone else {"B"})


@pytest.mark.parametrize("failure", ["outsider", "assignee", "bot_absent"])
def test_assignment_and_editor_verify_channel_access(db, channel_app, failure):
    c, submit = channel_app
    user = "OUTSIDER" if failure == "outsider" else "A"
    values = assignment(["OUTSIDER"] if failure == "assignee" else ["B"])
    if failure == "bot_absent":
        c.conversations_info.return_value = {"channel": {"is_member": False}}
    result = submit(assignment_modal(), values, user)
    assert "errors" in result.body
    with db() as s:
        assert not tasks(s, "T1")
    if failure != "assignee":
        result = submit(editor_picker_modal(), {"project": {"selected_conversation": "C1"}}, user)
        assert "project" in json.loads(result.body)["errors"]


def test_peer_can_create_dashboard_and_open_editor_without_password(db, channel_app):
    _, submit = channel_app
    result = submit(editor_picker_modal(), {"project": {"selected_conversation": "C1"}}, "B")
    assert json.loads(result.body)["view"]["callback_id"] == "project_editor"
