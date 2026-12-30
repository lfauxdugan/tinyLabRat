import json
import time
from urllib.parse import parse_qs, urlsplit

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.models.views import View
from slack_sdk.socket_mode.request import SocketModeRequest
from sqlalchemy import select
from test_dm_hub import client, drain
from test_home import validate_view, walk_blocks
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import assignment_modal
from tinylabrat.home import PERSONAL_PAGE_SIZE, home_url, home_view
from tinylabrat.models import Job, UserHub
from tinylabrat.service import DeadlineError, create_task, personal_tasks, tasks, validate_deadline


@pytest.mark.parametrize("due", [None, "", "later", float("nan"), float("inf"), -1, 10**30])
def test_incomplete_or_invalid_deadline_has_a_recoverable_error(due):
    with pytest.raises(DeadlineError):
        validate_deadline(due)


def test_native_mobile_form_keeps_deadline_and_advanced_inputs_stable():
    simple = assignment_modal("C1", title="Plan the visit", user="A")
    advanced = assignment_modal("C1", title="Plan the visit", user="A", advanced=True)
    for view in [simple, advanced]:
        View(**view).to_dict()
        validate_view(view)
    first = {b["block_id"]: b["element"] for b in simple["blocks"] if b["type"] == "input"}
    second = {b["block_id"]: b["element"] for b in advanced["blocks"] if b["type"] == "input"}
    # Current Slack docs explicitly support datetimepicker on mobile. No server-side local-time parsing.
    assert first["due"]["type"] == "datetimepicker"
    assert all(second[key] == element for key, element in first.items())
    assert first["assignee"]["initial_users"] == ["A"]
    assert "initial_options" not in first["everyone"]


def test_mobile_home_link_targets_the_exact_workspace_app_and_home_tab():
    url = urlsplit(home_url("T1", "AAPP001"))
    assert url.scheme == "slack" and url.netloc == "app"
    assert parse_qs(url.query) == {"team": ["T1"], "id": ["AAPP001"], "tab": ["home"]}
    assert home_url("T1", None) is None


def test_phone_task_list_has_readable_deadlines_assignees_and_complete_pagination(db):
    with db.begin() as s:
        for i in range(17):
            create_task(
                s,
                "T1",
                "B",
                data(
                    title=f"Task {i:02d} " + "Long & readable title " * 5,
                    assignee_ids=["A", "B"],
                    reminders=[],
                ),
                str(i),
            )
        hub = s.get(UserHub, ("T1", "A"))
        active = personal_tasks(s, "T1", "A")
        found = set()
        for page in range((len(active) + PERSONAL_PAGE_SIZE - 1) // PERSONAL_PAGE_SIZE):
            hub.home_state = json.dumps(
                {"view": "mine", "task_page": page, "personal_expanded": {"C1": True}}
            )
            view = home_view(active, active, "A", hub)
            View(**view).to_dict()
            validate_view(view)
            assert (
                sum(b["type"] == "header" and b.get("level") == 1 for b in walk_blocks(view["blocks"])) == 1
            )
            rows = [
                b
                for b in walk_blocks(view["blocks"])
                if b.get("accessory", {}).get("action_id") == "hub_task"
            ]
            assert 1 <= len(rows) <= PERSONAL_PAGE_SIZE
            assert not any(b["type"] in {"layout", "table"} for b in view["blocks"][1:])
            for row in rows:
                task_id = row["accessory"]["options"][0]["value"].split(":", 1)[1]
                # Footer is below title and completion checkbox, so the menu anchors bottom right.
                blocks = list(walk_blocks(view["blocks"]))
                title = blocks[blocks.index(row) - 2]
                details = blocks[blocks.index(row) - 1]
                assert title["type"] == "actions"
                check = title["elements"][0]
                assert check["action_id"] == "hub_complete:" + task_id
                assert len(check["options"][0]["text"]["text"]) <= 75
                assert check["options"][0]["description"]["text"] == "Complete my part"
                assert details["fields"][0]["text"] == "*Assigned to*\n<@A>, <@B>"
                assert "&amp;" in details["text"]["text"]
                assert details["fields"][1]["text"].startswith("*Due*\n<!date^")
                assert "{time}" in details["fields"][1]["text"]
                assert row["text"]["text"].startswith("*Status*\n")
                assert "<#C1>" not in json.dumps([title, details, row])
                found.add(task_id)
        assert found == {task.id for task in active}
        single = home_view([], [], "A", hub)
        assert "Page 1 of 1" not in json.dumps(single)
        assert "Completed" in json.dumps(single)  # Available in the filter.


@pytest.mark.parametrize("everyone", [False, True])
@pytest.mark.parametrize("deadline", ["missing", "cleared", "past"])
def test_phone_form_deadline_errors_keep_form_open_and_retry_without_duplicate_tasks(
    db, config, monkeypatch, everyone, deadline
):
    c = client()
    for method in ["conversations_info", "conversations_members"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    app = build_bolt(config, db)
    values = {
        "title": {"value": {"value": "Phone task"}},
        "description": {"value": {"value": "Keep these notes"}},
        "assignee": {"value": {"selected_users": ["A", "B"]}},
        "everyone": {"value": {"selected_options": [{"value": "everyone"}] if everyone else []}},
    }
    if deadline != "missing":
        values["due"] = {"value": {"selected_date_time": None if deadline == "cleared" else time.time() - 60}}
    modal = assignment_modal("C1", user="A")

    def submit():
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="phone",
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "view": {**modal, "id": "PHONE-FORM", "state": {"values": values}},
                },
            ),
        )

    rejected = submit()
    assert rejected.status == 200
    result = json.loads(rejected.body)
    assert result["response_action"] == "errors" and set(result["errors"]) == {"due"}
    with db() as s:
        assert not tasks(s, "T1")
        assert not list(s.scalars(select(Job).where(Job.kind == "everyone_request")))
    due = int(time.time() + 86400)
    values["due"] = {"value": {"selected_date_time": due}}
    assert submit().status == 200
    drain(db, c)
    assert submit().status == 200
    drain(db, c)
    with db() as s:
        created = tasks(s, "T1")
        assert len(created) == 1
        assert (created[0].due_at, created[0].description) == (due, "Keep these notes")
        assert {m.user_id for m in created[0].members} == {"A", "B"}
        assert not tasks(s, "T2")
    assert all(call.kwargs["channel"].startswith("D-") for call in c.chat_postMessage.call_args_list)
    c.pins_add.assert_not_called()
