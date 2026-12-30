import json
import time

from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.models.blocks import Block
from slack_sdk.socket_mode.request import SocketModeRequest
from sqlalchemy import select
from test_dm_hub import client, drain
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.home import PERSONAL_PAGE_SIZE, home_view
from tinylabrat.models import Job, Task, UserHub
from tinylabrat.service import create_task, personal_tasks


def walk_blocks(blocks, fallback=False):
    for block in blocks:
        yield block
        yield from walk_blocks(block.get("child_blocks", []), fallback)
        for row in block.get("rows", []) if block.get("type") == "layout" else []:
            for item in row["items"]:
                yield from walk_blocks([item["block"]], fallback)
        if fallback:
            yield from walk_blocks(block.get("fallback", []), fallback)


def validate_view(view):
    """Check new native block limits that the installed SDK doesn't yet validate."""
    blocks = list(walk_blocks(view["blocks"], fallback=True))
    assert len(blocks) <= 100
    for block in blocks:
        kind = block["type"]
        if kind == "container":
            assert 1 <= len(block["child_blocks"]) <= 10
            assert block["title"]["type"] == "plain_text"
        elif kind == "alert":
            assert block["level"] in {"default", "info", "warning", "error", "success"}
            assert block["text"]["type"] in {"plain_text", "mrkdwn"}
            assert 1 <= len(block["text"]["text"]) <= 200
        elif kind == "layout":
            assert 1 <= len(block["rows"]) <= 5
            assert all(1 <= len(row["items"]) <= 3 for row in block["rows"])
            assert all(
                b["type"]
                in {"section", "header", "context", "divider", "rich_text", "table", "image", "video"}
                for b in block["fallback"]
            )
        else:
            Block.parse(block).to_dict()
        elements = [*block.get("elements", []), *([block["accessory"]] if block.get("accessory") else [])]
        ids = [e["action_id"] for e in elements if "action_id" in e]
        assert len(ids) == len(set(ids))


def test_home_open_publishes_privately_without_a_chat_message(db, config):
    c = client()
    app = build_bolt(config, db)

    def opened(team, user, tab="home"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="events_api",
                envelope_id="open",
                payload={
                    "type": "event_callback",
                    "team_id": team,
                    "event": {"type": "app_home_opened", "user": user, "tab": tab},
                },
            ),
        )

    assert opened("T1", "A", "messages").status == 200
    with db() as s:
        assert s.get(UserHub, ("T1", "A")) is None
    assert opened("T1", "A").status == 200
    assert opened("T1", "A").status == 200
    drain(db, c)
    c.views_publish.assert_called_once()
    published = c.views_publish.call_args.kwargs
    assert published["user_id"] == "A" and published["view"]["type"] == "home"
    blocks = published["view"]["blocks"]
    nav = blocks[0]["elements"]
    assert [e["action_id"] for e in nav] == ["home_view_mine", "home_view_project", "home_tools"]
    assert blocks[1]["type"] == "divider"
    assert nav[0]["accessibility_label"] == "Current tab: Action Items"
    assert nav[1]["accessibility_label"] == "Open tab: Project Dashboard"
    assert nav[0]["style"] == "primary" and "style" not in nav[1]
    headings = [b for b in blocks if b["type"] == "header"]
    assert [(b["text"]["text"], b["level"]) for b in headings] == [
        ("Action Items", 1),
        ("Open", 2),
    ]
    filters = next(
        b for b in blocks if any(e.get("action_id") == "home_mode_active" for e in b.get("elements", []))
    )
    assert blocks.index(filters) < blocks.index(headings[1])
    add_task = next(
        b for b in blocks if any(e.get("action_id") == "hub_assign" for e in b.get("elements", []))
    )
    empty_state = next(b for b in blocks if b.get("text", {}).get("text") == "You're all caught up!")
    assert blocks.index(headings[1]) < blocks.index(add_task) < blocks.index(empty_state)
    assert "style" not in add_task["elements"][0]
    assert all("style" not in element for element in filters["elements"])
    assert filters["elements"][0]["text"]["text"] == "\u2713 Open"
    c.chat_postMessage.assert_not_called()
    with db() as s:
        assert s.get(UserHub, ("T1", "A")).home_enabled
        assert s.get(UserHub, ("T2", "A")) is None


def test_home_layout_is_bounded_and_task_actions_match_personal_permissions(db):
    with db.begin() as s:
        for i in range(17):
            create_task(s, "T1", "A", data(title=f"Task {i}", assignee_ids=["A", "B"], reminders=[]), str(i))
        delegated = create_task(
            s, "T1", "A", data(title="Delegated only", assignee_ids=["B"], reminders=[]), "delegated"
        )
        create_task(s, "T2", "A", data(title="Other workspace", assignee_ids=["A"]), "other")
        hub = s.get(UserHub, ("T1", "A"))
        active = personal_tasks(s, "T1", "A")
        seen = []
        for page in range((len(active) + PERSONAL_PAGE_SIZE - 1) // PERSONAL_PAGE_SIZE):
            hub.home_state = json.dumps({"task_page": page, "personal_expanded": {"C1": True}})
            view = home_view(active, active, "A", hub)
            assert view["type"] == "home" and len(view["blocks"]) <= 100
            validate_view(view)
            blocks = view["blocks"]
            add_index = next(
                i
                for i, b in enumerate(blocks)
                if any(e.get("action_id") == "hub_assign" for e in b.get("elements", []))
            )
            assert all(
                add_index < i
                for i, b in enumerate(blocks)
                if b.get("accessory", {}).get("action_id") == "hub_task"
            )
            for block in walk_blocks(blocks):
                elements = [
                    *block.get("elements", []),
                    *([block["accessory"]] if block.get("accessory") else []),
                ]
                ids = [e["action_id"] for e in elements if "action_id" in e]
                assert len(ids) == len(set(ids))
                seen.extend(
                    o["value"].removeprefix("details:")
                    for e in elements
                    if e.get("action_id") == "hub_task"
                    for o in e["options"]
                    if o["value"].startswith("details:")
                )
            assert "Other workspace" not in json.dumps(view)
        assert len(seen) == 17 and len(set(seen)) == 17
        hub.mode = "delegated"
        view = home_view([delegated], active, "A", hub)
        assert "Mark complete" not in json.dumps(view)
        assert "<@B>" in json.dumps(view)
        hub.mode = "completed"
        view = home_view([], active, "A", hub)
        assert "Nothing here yet" in json.dumps(view)


def test_home_controls_and_task_updates_round_trip_without_updating_a_home_as_a_modal(
    db, config, monkeypatch
):
    c = client()
    c.views_open.return_value = {"ok": True}
    for method in ["conversations_info", "conversations_members", "views_open", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        task = create_task(s, "T1", "A", data(assignee_ids=["A", "B"], reminders=[]), "task")
        other = create_task(s, "T2", "A", data(assignee_ids=["A"], reminders=[]), "other")
        task_id, other_id = task.id, other.id
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_enabled = True
    drain(db, c)
    app = build_bolt(config, db)
    home = {"type": "home", "id": "HOME", "callback_id": "tinylabrat_home"}

    def action(action_id, value, stamp="action"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="home",
                payload={
                    "type": "block_actions",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "trigger_id": "trigger",
                    "view": home,
                    "actions": [{"action_id": action_id, "value": value, "action_ts": stamp}],
                },
            ),
        )

    assert action("hub_task", "details:" + task_id).status == 200
    assert c.views_open.call_args.kwargs["view"]["callback_id"] == "hub_detail"
    assert action("hub_task", "details:" + other_id).status == 200
    assert c.views_open.call_args.kwargs["view"]["title"]["text"] == "Task unavailable"
    c.views_update.assert_not_called()
    assert action("status_completed", task_id).status == 200
    drain(db, c)
    with db() as s:
        assert personal_tasks(s, "T1", "A") == []
        assert personal_tasks(s, "T1", "B")[0].id == task_id
        assert s.get(Task, other_id).status == "not_started"
        banner = s.get(UserHub, ("T1", "A")).banner
        assert banner == "Your part is complete. The action item remains open for other assignees."
        view = c.views_publish.call_args.kwargs["view"]
        assert any(
            block["type"] == "alert" and block["level"] == "success" and block["text"]["text"] == banner
            for block in view["blocks"]
        )
    assert action("home_filter_completed", "completed").status == 200
    drain(db, c)
    assert "Clear completed" in json.dumps(c.views_publish.call_args.kwargs)
    assert action("hub_clear_completed", "clear").status == 200
    drain(db, c)
    assert "Nothing here yet" in json.dumps(c.views_publish.call_args.kwargs)
    for key in ["hub_assign", "hub_projects", "hub_dashboard", "hub_settings"]:
        assert action(key, key).status == 200
    assert action("hub_refresh", "refresh").status == 200
    drain(db, c)
    with db() as s:
        job = s.scalar(select(Job).where(Job.team_id == "T1", Job.kind == "home_refresh"))
        assert not job.done and job.run_at > time.time()


def test_success_alert_distinguishes_personal_and_team_completion_and_has_plain_fallback(db):
    from tinylabrat.blocks import feedback_block, task_detail_modal
    from tinylabrat.home import standard_home
    from tinylabrat.service import ITEM_COMPLETED, PART_COMPLETED, change_status

    with db.begin() as s:
        task = create_task(s, "T1", "A", data(assignee_ids=["A", "B"], reminders=[]), "alert-task")
        change_status(s, "T1", "A", task.id, "completed", "alert-a")
        hub = s.get(UserHub, ("T1", "A"))
        assert hub.banner == PART_COMPLETED
        modal = task_detail_modal(task, "A", hub.banner)
        assert modal["blocks"][0] == feedback_block(PART_COMPLETED)
        assert modal["blocks"][0]["level"] == "success"
        validate_view(modal)
        plain = standard_home(modal)
        assert plain["blocks"][0]["type"] == "section"
        assert plain["blocks"][0]["text"]["text"] == PART_COMPLETED
        change_status(s, "T1", "B", task.id, "completed", "alert-b")
        assert s.get(UserHub, ("T1", "B")).banner == ITEM_COMPLETED
        assert feedback_block("Task was not assigned.")["type"] == "section"
        assert feedback_block("Channel shortcut update queued.")["type"] == "section"
