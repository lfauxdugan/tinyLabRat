import json
import time

from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.errors import SlackApiError
from slack_sdk.models.views import View
from slack_sdk.socket_mode.request import SocketModeRequest
from sqlalchemy import select
from test_dm_hub import client, drain, due_digest
from test_home import validate_view, walk_blocks
from test_home_workspace import prepare
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import assignment_modal, channel_shortcut_blocks, dashboard_blocks, privacy_notice
from tinylabrat.home import home_state, home_url, load_channel_names, standard_home
from tinylabrat.models import Dashboard, HubNotice, Job, TaskMember, UserHub, Workspace
from tinylabrat.projects import sections
from tinylabrat.service import change_status, create_task, personal_tasks, queue_home, queue_hub, tasks


def send_action(app, action_id, user="A", **values):
    return run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="native",
            payload={
                "type": "block_actions",
                "api_app_id": "AAPP001",
                "team": {"id": "T1"},
                "user": {"id": user},
                "trigger_id": "trigger",
                "view": {"type": "home", "id": "HOME", "callback_id": "tinylabrat_home"},
                "actions": [{"action_id": action_id, "action_ts": str(time.time_ns()), **values}],
            },
        ),
    )


def test_native_views_project_sections_task_filters_and_pin_entry_round_trip(db, config, monkeypatch):
    c = client()
    for method in ["conversations_info", "conversations_members", "views_open", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        rec, note = prepare(s)
        rec_id, note_id = rec.id, note.id
        create_task(
            s,
            "T1",
            "B",
            data(title="Calibration equipment", channel_id="C2", assignee_ids=["A"], reminders=[]),
            "calibration",
        )
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_enabled = True
        hub.channel_id, hub.message_ts, hub.created_at, hub.welcomed_at = "D-A", "saved-hub", time.time(), 1
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts, d.pinned, d.refreshed_at = "saved-pin", True, time.time()
        for job in s.scalars(select(Job)):
            job.done = True
    app = build_bolt(config, db)
    opened = run_bolt_app(
        app,
        SocketModeRequest(
            type="events_api",
            envelope_id="open",
            payload={
                "type": "event_callback",
                "api_app_id": "AAPP001",
                "team_id": "T1",
                "event": {"type": "app_home_opened", "user": "A", "tab": "home"},
            },
        ),
    )
    assert opened.status == 200
    assert send_action(app, "home_view_mine", value="mine").status == 200
    assert send_action(app, "home_personal_toggle", value="C2:open").status == 200
    drain(db, c)
    with db() as s:
        assert s.get(Workspace, "T1").app_id == "AAPP001"
    view = c.views_publish.call_args.kwargs["view"]
    validate_view(view)
    assert any(b["type"] == "header" and b.get("level") == 2 for b in view["blocks"])
    assert "Calibration equipment" in json.dumps(view) and "Private project content" not in json.dumps(view)
    assert "protected health information (PHI)" not in json.dumps(view)
    assert "protected health information (PHI)" not in json.dumps(standard_home(view))
    assert "Do not enter protected health information (PHI)" in privacy_notice()["text"]["text"]
    assert send_action(app, "home_mode_completed", value="completed").status == 200
    drain(db, c)
    assert "Nothing here yet" in json.dumps(c.views_publish.call_args.kwargs)
    assert send_action(app, "home_mode_active", value="active").status == 200
    drain(db, c)
    assert "Calibration equipment" in json.dumps(c.views_publish.call_args.kwargs)
    launcher = next(
        call.kwargs["blocks"] for call in c.chat_update.call_args_list if call.kwargs["text"] == "Task Hub"
    )
    assert len(launcher) <= 4
    assert launcher[-1]["elements"][0]["url"] == home_url("T1", "AAPP001")
    c.pins_add.assert_not_called()
    pin = channel_shortcut_blocks("T1", "C1", "AAPP001")
    entry = pin[0]["accessory"]
    assert entry["url"] == home_url("T1", "AAPP001")
    assert send_action(app, "home_task_scope", selected_option={"value": "C1"}).status == 200
    drain(db, c)
    assert "Calibration equipment" not in json.dumps(c.views_publish.call_args.kwargs)
    assert send_action(app, "hub_assign", value="assign").status == 200
    assert c.views_open.call_args.kwargs["view"]["private_metadata"] == "C1"
    assert send_action(app, "home_task_scope", selected_option={"value": "all"}).status == 200
    drain(db, c)
    assert "Calibration equipment" in json.dumps(c.views_publish.call_args.kwargs)
    assert send_action(app, "home_view_project", value="project").status == 200
    assert send_action(app, "home_project", selected_conversation="C1").status == 200
    drain(db, c)
    initial = c.views_publish.call_args.kwargs["view"]
    validate_view(initial)
    initial_cards = [b for b in initial["blocks"] if b["type"] == "container"]
    assert initial_cards[0]["title"]["text"] == "Recruitment"
    assert initial_cards[0]["has_header_divider"] and not initial_cards[0]["is_collapsible"]
    assert len(initial_cards[0]["child_blocks"]) == 1
    assert "*Visit goals*" not in json.dumps(initial_cards[0])
    assert all(b["has_header_divider"] and not b["is_collapsible"] for b in initial_cards)
    assert initial_cards[0]["child_blocks"][0]["text"]["text"].startswith("*Current Milestone*")
    assert "home_recruitment_toggle" in json.dumps(initial)
    assert "View all visits" not in json.dumps(initial)
    assert "Private project content" not in json.dumps(initial)
    assert len(initial_cards) == 3
    assert "protected health information (PHI)" not in json.dumps(initial)
    assert "Shared with" not in json.dumps(initial)
    assert initial["blocks"][2]["type"] == "header"
    assert initial["blocks"][2]["level"] == 1
    assert initial["blocks"][2]["text"]["text"] == "Project Dashboard"
    nav = initial["blocks"][0]["elements"]
    assert [e["action_id"] for e in nav] == [
        "home_view_mine",
        "home_view_project",
        "home_project",
        "home_tools",
    ]
    assert [b["text"]["text"] for b in nav[:2]] == ["Action Items", "Project Dashboard"]
    assert nav[2]["type"] == "external_select"
    assert nav[2]["initial_option"]["value"] == "C1"
    assert nav[3]["type"] == "overflow"
    assert initial["blocks"][1]["type"] == "divider"
    assert "style" not in nav[0] and nav[1]["style"] == "primary"
    assert nav[1]["accessibility_label"] == "Current tab: Project Dashboard"
    assert standard_home(initial)["blocks"][0] == initial["blocks"][0]
    with db() as s:
        rec_id = next(g.id for g in sections(s, "T1", "C1") if g.kind == "recruitment")
    assert send_action(app, "home_recruitment_toggle", value=rec_id).status == 200
    assert send_action(app, "home_card_toggle", value="C1:tasks:all:open").status == 200
    assert send_action(app, "home_card_toggle", value=f"C1:note:{note_id}:open").status == 200
    drain(db, c)
    overview = c.views_publish.call_args.kwargs["view"]
    validate_view(overview)
    fallback = standard_home(overview)
    assert "0/40" in json.dumps(overview) and "0/30" in json.dumps(overview)
    assert "View all visits" in json.dumps(overview)
    assert send_action(app, "home_structured_next", value="1").status == 200
    with db() as s:
        assert home_state(s.get(UserHub, ("T1", "A")))["structured_page"] == 1
    assert send_action(app, "home_structured_previous", value="0").status == 200
    drain(db, c)
    View(**overview).to_dict()
    cards = [b for b in overview["blocks"] if b["type"] == "container"]
    assert cards[1]["title"]["text"] == "Action items"
    assert cards[1]["has_header_divider"] and not cards[1]["is_collapsible"]
    assert cards[2]["title"]["text"] == "Project notes"
    assert cards[2]["has_header_divider"]
    assert overview["blocks"].index(cards[2]) == overview["blocks"].index(cards[1]) + 1
    assert "Recruitment" in cards[0]["title"]["text"]
    recruitment = cards[0]["child_blocks"]
    visible = json.dumps(recruitment, ensure_ascii=False)
    assert visible.count("0/") == 7
    assert "Controls" in visible and "Group A" in visible and "⬜" in visible
    assert all("fields" not in b for b in recruitment)
    assert "open" in cards[1]["child_blocks"][0]["text"]["text"]
    assert all(not card["is_collapsible"] for card in cards)
    assert "Read note" not in json.dumps(overview)
    assert "Private project content" in json.dumps(overview)
    assert "project_add_note" in json.dumps(overview) and "project_edit_note" in json.dumps(overview)
    assert cards[1]["child_blocks"][1]["elements"][0]["action_id"] == "open_assign"
    assert len(cards) == 3
    assert "project_edit_note" in json.dumps(cards[2])
    assert "project_add_note" in json.dumps(cards[2])
    assert cards[2]["child_blocks"][0]["accessory"]["action_id"] == "home_card_toggle"
    assert cards[2]["child_blocks"][0]["text"]["text"] == "*Project notes*\nPrivate project content"
    assert cards[2]["child_blocks"][1]["elements"][0]["action_id"] == "project_edit_note"
    assert cards[2]["child_blocks"][0]["accessory"]["text"]["text"] == "\u25be"
    assert cards[1]["child_blocks"][0]["accessory"]["text"]["text"] == "\u25be"
    assert cards[0]["child_blocks"][0]["accessory"]["text"]["text"] == "\u25be"
    # Repeated open is idempotent; foreign or wrong-type note IDs cannot be expanded.
    assert send_action(app, "home_card_toggle", value=f"C1:note:{note_id}:open").status == 200
    assert send_action(app, "home_card_toggle", value=f"C2:note:{note_id}:open").status == 200
    assert send_action(app, "home_card_toggle", value=f"C1:note:{rec_id}:open").status == 200
    with db() as s:
        prefs = home_state(s.get(UserHub, ("T1", "A")))["dashboard_expanded"]
        assert prefs == {"tasks:all": True, f"note:{note_id}": True}
    # Stale custom-arrow requests refresh to native disclosure rather than hiding sections.
    assert send_action(app, "home_panel", value="notes").status == 200
    drain(db, c)
    refreshed = c.views_publish.call_args.kwargs["view"]
    assert "home_panel" not in json.dumps(refreshed)
    assert "Private project content" in json.dumps(refreshed)
    assert "project_add_population" not in json.dumps(cards)  # This population already has visits.
    for value, callback in [
        ("add:C1", "project_section_save"),
        ("manage:C1", "project_editor"),
        ("settings", "hub_settings"),
    ]:
        assert send_action(app, "home_tools", selected_option={"value": value}).status == 200
        assert c.views_open.call_args.kwargs["view"]["callback_id"] == callback
    c.views_open.reset_mock()
    assert send_action(app, "home_tools", selected_option={"value": "add:C2"}).status == 200
    c.views_open.assert_not_called()
    assert send_action(app, "home_tools", selected_option={"value": "refresh"}).status == 200
    c.views_publish.side_effect = [SlackApiError("invalid blocks", {"error": "invalid_blocks"}), {"ok": True}]
    drain(db, c)
    fallback = c.views_publish.call_args.kwargs["view"]
    validate_view(fallback)
    assert "container" not in json.dumps(fallback)
    assert "View all visits" in json.dumps(fallback) and "open_assign" in json.dumps(fallback)
    c.views_publish.side_effect = None
    assert send_action(app, "home_open_section", value=rec_id).status == 200
    drain(db, c)
    assert "Follow-up" in json.dumps(c.views_publish.call_args.kwargs)
    assert "Private project content" not in json.dumps(c.views_publish.call_args.kwargs)
    assert send_action(app, "home_section", selected_option={"value": note_id}).status == 200
    drain(db, c)
    assert "Private project content" in json.dumps(c.views_publish.call_args.kwargs)
    assert "Baseline" not in json.dumps(c.views_publish.call_args.kwargs)
    assert send_action(app, "home_section", selected_option={"value": "tasks"}).status == 200
    drain(db, c)
    assert "Calibration equipment" not in json.dumps(c.views_publish.call_args.kwargs)
    c.views_open.reset_mock()
    assert send_action(app, "open_home_project", value="C1", url=entry["url"]).status == 200
    drain(db, c)
    c.views_open.assert_not_called()
    c.views_update.assert_not_called()
    c.chat_postMessage.assert_not_called()
    with db() as s:
        assert home_state(s.get(UserHub, ("T1", "A")))["section"] == "overview"
        assert s.get(Dashboard, ("T1", "C1")).section_id is None


def test_new_task_menu_acknowledges_and_completes_only_the_current_member(db, config, monkeypatch):
    c = client()
    for method in ["conversations_info", "conversations_members"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        task = create_task(s, "T1", "B", data(assignee_ids=["A", "B"], reminders=[]), "group")
        task_id = task.id
        s.get(UserHub, ("T1", "A")).home_enabled = True
    drain(db, c)
    before = c.chat_postMessage.call_count
    app = build_bolt(config, db)
    with db.begin() as s:
        queue_home(s, "T1", "A")
    drain(db, c)
    initial = json.dumps(c.views_publish.call_args.kwargs["view"], ensure_ascii=False)
    assert "🆕" in initial and "acknowledged:" + task_id in initial
    assert send_action(app, "hub_task", selected_option={"value": "acknowledged:" + task_id}).status == 200
    drain(db, c)
    assert "acknowledged:" + task_id not in json.dumps(c.views_publish.call_args.kwargs["view"])
    assert send_action(app, "hub_task", selected_option={"value": "completed:" + task_id}).status == 200
    drain(db, c)
    with db() as s:
        assert s.get(TaskMember, ("T1", task_id, "A")).status == "completed"
        assert s.get(TaskMember, ("T1", task_id, "B")).status == "not_started"
        assert not personal_tasks(s, "T1", "A")
        assert personal_tasks(s, "T1", "B")
        assert s.get(UserHub, ("T1", "A")).banner
    assert c.chat_postMessage.call_count == before


def test_daily_digest_combines_assignments_and_reminders_and_links_to_home(db):
    c = client()
    with db.begin() as s:
        for person in ["A", "B"]:
            queue_hub(s, "T1", person)
    drain(db, c)
    with db.begin() as s:
        s.get(Workspace, "T1").app_id = "AAPP001"
        s.get(UserHub, ("T1", "A")).home_enabled = True
        first = create_task(
            s,
            "T1",
            "B",
            data(title="Due soon", due_at=time.time() + 3600, assignee_ids=["A"], reminders=[]),
            "one",
        )
        second = create_task(
            s,
            "T1",
            "B",
            data(
                title="Later",
                channel_id="C2",
                due_at=time.time() + 14 * 86400,
                assignee_ids=["A"],
                reminders=[],
            ),
            "two",
        )
        first_id, second_id = first.id, second.id
        queue_hub(s, "T1", "A", first.id, "reminder")
        queue_hub(s, "T1", "A", first.id, "reminder")
    before = c.chat_postMessage.call_count
    drain(db, c)
    assert c.chat_postMessage.call_count == before
    due_digest(db, "A")
    drain(db, c)
    assert c.chat_postMessage.call_count == before + 1
    digest = c.chat_postMessage.call_args.kwargs
    assert "2 task update(s)" in digest["text"] and "2 new" in digest["text"]
    assert "1 due in 24 hours" in digest["text"]
    assert digest["blocks"][-1]["elements"][0]["url"] == home_url("T1", "AAPP001")
    assert "Due soon" not in json.dumps(digest["metadata"])
    assert digest["metadata"]["event_payload"]["category"] == "reminder"
    with db.begin() as s:
        change_status(s, "T1", "A", first_id, "completed", "complete")
        queue_hub(s, "T1", "A", second_id, "reminder")
        job = s.scalar(select(Job).where(Job.team_id == "T1", Job.key == "hub-digest:A"))
        job.run_at = time.time() - 1
    drain(db, c)
    assert c.chat_postMessage.call_count == before + 1
    with db() as s:
        assert s.get(HubNotice, ("T1", "A", first_id)) is None


def test_channel_labels_and_personal_items_require_membership_without_history_reads(db):
    c = client()
    c.conversations_info.side_effect = lambda channel: {
        "channel": {"name": channel.lower(), "is_member": True, "is_private": channel == "C2"}
    }
    with db.begin() as s:
        first = create_task(s, "T1", "B", data(assignee_ids=["A"], reminders=[]), "allowed")
        second = create_task(s, "T1", "B", data(channel_id="C2", assignee_ids=["A"], reminders=[]), "private")
        assert load_channel_names(c, [first, second], "A") == {"C1": "#c1", "C2": "#c2"}
        c.conversations_members.side_effect = lambda channel, **kw: {
            "members": ["B", "BOT"] if channel == "C2" else ["A", "B", "BOT"]
        }
        assert load_channel_names(c, [first, second], "A") == {"C1": "#c1"}
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_enabled = True
        queue_home(s, "T1", "A")
    drain(db, c)
    published = c.views_publish.call_args.kwargs["view"]
    assert "<#C2>" not in json.dumps(published)
    c.conversations_history.assert_not_called()
    c.conversations_replies.assert_not_called()


def test_compact_pin_limits_task_previews_and_uses_the_connected_app(db):
    with db.begin() as s:
        prepare(s)
        for index in range(12):
            t = create_task(
                s, "T1", "A", data(title=f"Task {index:02}", assignee_ids=["A"], reminders=[]), str(index)
            )
            if index >= 5:
                change_status(s, "T1", "A", t.id, "completed", "done" + str(index))
        d = s.get(Dashboard, ("T1", "C1"))
        blocks = dashboard_blocks(tasks(s, "T1", channel="C1"), "tinyLabRat", d, app_id="AAPP001")
        validate_view({"blocks": blocks})
        open_text = next(
            b["text"]["text"] for b in blocks if b.get("text", {}).get("text", "").startswith("*Open (")
        )
        completed = next(
            b["text"]["text"]
            for b in blocks
            if b.get("text", {}).get("text", "").startswith("*Recently completed")
        )
        assert open_text.count("• ") == 3 and completed.count("• ") == 5
        entry = next(
            e for b in blocks for e in b.get("elements", []) if e.get("action_id") == "open_home_project"
        )
        assert "id=AAPP001" in entry["url"] and "team=T1" in entry["url"]
        assert home_url("T1", "https://untrusted.example") is None


def test_simple_task_form_keeps_default_reminders_and_expands_without_changing_input_ids(
    db, config, monkeypatch
):
    c = client()
    for method in ["views_update", "conversations_info", "conversations_members"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    app = build_bolt(config, db)
    simple = assignment_modal("C1", user="A")
    assert simple["blocks"][0] == privacy_notice()
    inputs = {b["block_id"]: b["element"]["action_id"] for b in simple["blocks"] if b["type"] == "input"}
    assert "priority" not in inputs and "reminders" not in inputs
    values = {
        "title": {"value": {"value": "Entered title"}},
        "description": {"value": {"value": "Entered notes"}},
        "assignee": {"value": {"selected_users": ["A", "B"]}},
        "everyone": {"value": {"selected_options": []}},
        "due": {"value": {"selected_date_time": int(time.time() + 30 * 86400)}},
    }
    payload = {"team": {"id": "T1"}, "user": {"id": "A"}, "trigger_id": "trigger"}
    opened = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="options",
            payload={
                **payload,
                "type": "block_actions",
                "view": {**simple, "id": "FORM", "hash": "HASH", "state": {"values": values}},
                "actions": [{"action_id": "task_options_show", "value": "show", "action_ts": "show"}],
            },
        ),
    )
    assert opened.status == 200
    updated = c.views_update.call_args.kwargs
    assert updated["view_id"] == "FORM" and updated["hash"] == "HASH"
    expanded = updated["view"]
    assert expanded["blocks"][0] == privacy_notice()
    expanded_inputs = {
        b["block_id"]: b["element"]["action_id"] for b in expanded["blocks"] if b["type"] == "input"
    }
    assert all(expanded_inputs[k] == v for k, v in inputs.items())
    reminders = next(b["element"] for b in expanded["blocks"] if b.get("block_id") == "reminders")
    assert reminders["initial_options"] == reminders["options"]
    submitted = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="submit-simple",
            payload={
                **payload,
                "type": "view_submission",
                "view": {**simple, "id": "SIMPLE", "state": {"values": values}},
            },
        ),
    )
    assert submitted.status == 200 and not submitted.body
    with db() as s:
        task = tasks(s, "T1")[0]
        assert (task.title, task.description, task.priority) == ("Entered title", "Entered notes", "normal")
        assert {m.user_id for m in task.members} == {"A", "B"}
        scheduled = list(s.scalars(select(Job).where(Job.kind == "reminder")))
        assert {json.loads(j.payload)["label"] for j in scheduled} == {"weekly", "48h", "24h", "daily"}
    advanced_values = {
        **values,
        "priority": {"value": {"selected_option": {"value": "high"}}},
        "reminders": {"value": {"selected_options": []}},
    }
    submitted = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="submit-options",
            payload={
                **payload,
                "type": "view_submission",
                "view": {**expanded, "id": "ADVANCED", "state": {"values": advanced_values}},
            },
        ),
    )
    assert submitted.status == 200
    with db() as s:
        high = next(t for t in tasks(s, "T1") if t.priority == "high")
        assert not list(s.scalars(select(Job).where(Job.kind == "reminder", Job.task_id == high.id)))


def test_private_project_picker_recovers_an_existing_invite_once(db, config, monkeypatch):
    c = client()
    c.conversations_info.return_value = {"channel": {"is_private": True, "is_member": True}}
    for method in ["conversations_info", "conversations_members"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _m=method, **kw: getattr(c, _m)(**kw)
        )
    app = build_bolt(config, db)
    for _ in range(2):
        assert send_action(app, "home_project", selected_conversation="G1").status == 200
        drain(db, c)
    with db() as s:
        assert home_state(s.get(UserHub, ("T1", "A")))["channel"] == "G1"
    picker = next(
        element
        for b in walk_blocks(c.views_publish.call_args.kwargs["view"]["blocks"])
        for element in [*b.get("elements", []), *([b["accessory"]] if b.get("accessory") else [])]
        if element.get("action_id") == "home_project"
    )
    assert picker["type"] == "external_select" and picker["min_query_length"] == 0
    assert picker["initial_option"]["value"] == "G1"
    welcomes = [
        k.kwargs["channel"] for k in c.chat_postMessage.call_args_list if "Welcome" in k.kwargs["text"]
    ]
    assert sorted(welcomes) == ["D-A", "D-B"]


def test_project_notes_can_be_created_edited_and_read_without_opening_another_view(db, config, monkeypatch):
    from tinylabrat.projects import sections

    c = client()
    for method in ["conversations_info", "conversations_members", "views_open"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _m=method, **kw: getattr(c, _m)(**kw)
        )
    app = build_bolt(config, db)
    assert send_action(app, "home_project", selected_conversation="C1").status == 200
    drain(db, c)

    def save(modal, request, title, note):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id=request,
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "view": {
                        **modal,
                        "id": request,
                        "state": {
                            "values": {
                                "title": {"value": {"value": title}},
                                "note": {"value": {"value": note}},
                            }
                        },
                    },
                },
            ),
        )

    for i in range(5):
        assert send_action(app, "project_add_note", value="C1").status == 200
        modal = c.views_open.call_args.kwargs["view"]
        assert modal["title"]["text"] == "Add note"
        assert modal["blocks"][0] == privacy_notice()
        assert {b["block_id"] for b in modal["blocks"] if b["type"] == "input"} == {"title", "note"}
        assert (
            save(modal, f"note{i}", f"Note {i}", "x" * 3000 if i != 4 else "&" * 2980 + "VISIBLE END").status
            == 200
        )
        drain(db, c)
    with db() as s:
        ids = {group.title: group.id for group in sections(s, "T1", "C1")}
    for title in ("Note 4", "Note 3"):
        assert send_action(app, "home_card_toggle", value=f"C1:note:{ids[title]}:open").status == 200
    drain(db, c)
    view = c.views_publish.call_args.kwargs["view"]
    validate_view(view)
    validate_view(standard_home(view))
    View(**view).to_dict()
    note_card = next(b for b in view["blocks"] if b.get("title", {}).get("text") == "Project notes")
    assert "VISIBLE END" in json.dumps(note_card)
    assert "Read full note" not in json.dumps(note_card)
    assert len([b for b in note_card["child_blocks"] if b["type"] == "container"]) == 0
    assert send_action(app, "home_card_toggle", value=f"C1:note:{ids['Note 4']}:close").status == 200
    drain(db, c)
    refreshed = c.views_publish.call_args.kwargs["view"]
    assert "VISIBLE END" not in json.dumps(refreshed)
    assert "x" * 3000 in json.dumps(refreshed)
    assert "Note 0" not in json.dumps(view)
    assert send_action(app, "home_note_next", value="1").status == 200
    drain(db, c)
    assert "Note 0" in json.dumps(c.views_publish.call_args.kwargs["view"])
    with db() as s:
        group = sections(s, "T1", "C1")[0]
        group_id = group.id
    assert send_action(app, "project_edit_note", value="C1:" + group_id).status == 200
    edited = c.views_open.call_args.kwargs["view"]
    assert edited["title"]["text"] == "Edit note"
    assert edited["blocks"][0] == privacy_notice()
    assert save(edited, "edit", "Edited note", "Updated text").status == 200
    drain(db, c)
    assert send_action(app, "home_card_toggle", value=f"C1:note:{group_id}:open").status == 200
    drain(db, c)
    assert "Updated text" in json.dumps(c.views_publish.call_args.kwargs["view"])
    with db() as s:
        assert len(sections(s, "T1", "C1")) == 5


def test_grouped_home_defaults_to_all_projects_and_has_no_filter_dropdowns(db, config):
    from tinylabrat.home import home_view, standard_home

    with db.begin() as s:
        for channel, title, count in [("C1", "First", 6), ("C2", "Second", 2)]:
            for i in range(count):
                create_task(
                    s,
                    "T1",
                    "A",
                    data(title=f"{title} {i}", channel_id=channel, assignee_ids=["A"], reminders=[]),
                    f"{channel}:{i}",
                )
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_state = "{}"
        items = personal_tasks(s, "T1", "A")
        view = home_view(items, items, "A", hub, channel_names={"C1": "#alpha", "C2": "#beta"})
        validate_view(view)
        View(**view).to_dict()
        cards = [b for b in view["blocks"] if b["type"] == "container"]
        assert len(cards) == 2 and all(c["has_header_divider"] and not c["is_collapsible"] for c in cards)
        assert all(len(c["child_blocks"]) == 1 for c in cards)
        assert "#alpha" in cards[0]["title"]["text"] and "#beta" in cards[1]["title"]["text"]
        assert "View all 6" not in json.dumps(cards[0]) and "Second 1" not in json.dumps(cards[1])
        assert all(c["child_blocks"][0]["accessory"]["text"]["text"] == "\u25b8" for c in cards)
        hub.home_state = json.dumps({"personal_expanded": {"C1": True, "C2": True}})
        expanded = home_view(items, items, "A", hub, channel_names={"C1": "#alpha", "C2": "#beta"})
        assert "View all 6" in json.dumps(expanded) and "Second 1" in json.dumps(expanded)
        validate_view(expanded)
        validate_view(standard_home(expanded))
        assert "static_select" not in json.dumps(view)
        validate_view(standard_home(view))
        hub.home_state = json.dumps({"task_channel": "C1"})
        full = home_view(items, items, "A", hub, channel_names={"C1": "#alpha", "C2": "#beta"})
        assert "All projects" in json.dumps(full) and "Second" not in json.dumps(full)
        assert "home_task_next" in json.dumps(full)
        hub.home_state = json.dumps({"task_channel": "C1", "task_page": 1})
        remaining = home_view(items, items, "A", hub, channel_names={"C1": "#alpha", "C2": "#beta"})
        hub.home_state = json.dumps({"task_channel": "C1", "task_page": 2})
        final_page = home_view(items, items, "A", hub, channel_names={"C1": "#alpha", "C2": "#beta"})
        assert "First 5" in json.dumps(full) + json.dumps(remaining) + json.dumps(final_page)
        # Group navigation remains separate from the per-project create/detail controls.
        for i in range(3, 9):
            create_task(
                s,
                "T1",
                "A",
                data(title=f"Project {i}", channel_id=f"C{i}", assignee_ids=["A"], reminders=[]),
                f"extra:{i}",
            )
        items = personal_tasks(s, "T1", "A")
        hub.home_state = json.dumps({"task_page": 0})
        page = home_view(items, items, "A", hub)
        validate_view(page)
        assert "home_task_next" in json.dumps(page)
        hub.home_state = json.dumps({"task_page": 1})
        page = home_view(items, items, "A", hub)
        validate_view(page)
        assert "home_task_previous" in json.dumps(page)
        assert "#C8" in json.dumps(page) and "home_task_next" not in json.dumps(page)


def test_delete_note_requires_matching_modal_scope_current_membership_and_freeform(db, config, monkeypatch):
    from tinylabrat.project_blocks import section_modal
    from tinylabrat.projects import save_section, sections

    c = client()
    for method in ["conversations_info", "conversations_members", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        rec, note = prepare(s)
        other = save_section(s, "T1", "A", "C1", "Keep me", "keep", note="Unrelated note")
        group_id, note_id, other_id = rec.id, note.id, other.id
        modal = section_modal("C1", note, note_only=True)
        structured = section_modal("C1", rec)
    assert any(
        e["action_id"] == "project_delete_note" and e["confirm"]["style"] == "danger"
        for b in modal["blocks"]
        for e in b.get("elements", [])
    )
    assert "project_delete_note" not in json.dumps(structured)
    app = build_bolt(config, db)

    def delete(fixture, value, request="delete"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id=request,
                payload={
                    "type": "block_actions",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "view": {**fixture, "id": request, "hash": "hash"},
                    "actions": [{"action_id": "project_delete_note", "value": value, "action_ts": request}],
                },
            ),
        )

    assert delete(modal, "C1:" + other_id, "mismatch").status == 200
    assert delete(structured, "C1:" + group_id, "structured").status == 200
    assert delete(modal, "C2:" + note_id, "cross").status == 200
    with db() as s:
        assert len(sections(s, "T1", "C1")) == 3
    c.conversations_members.return_value = {"members": ["B", "BOT"]}
    assert delete(modal, "C1:" + note_id, "denied").status == 200
    with db() as s:
        assert len(sections(s, "T1", "C1")) == 3
    c.conversations_members.return_value = {"members": ["A", "B", "BOT"]}
    assert delete(modal, "C1:" + note_id).status == 200
    assert delete(modal, "C1:" + note_id).status == 200  # Replay is idempotent.
    assert "Note deleted" in json.dumps(c.views_update.call_args.kwargs)
    with db() as s:
        assert {g.id for g in sections(s, "T1", "C1")} == {group_id, other_id}
    c.chat_postMessage.assert_not_called()


def test_home_checkbox_completes_only_viewers_part_and_never_reopens_or_changes_other_items(
    db, config, monkeypatch
):
    from tinylabrat.home import task_rows
    from tinylabrat.models import Task

    c = client()
    for method in ["conversations_info", "conversations_members"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        shared = create_task(s, "T1", "A", data(assignee_ids=["A", "B"], reminders=[]), "checkbox-shared")
        other = create_task(s, "T1", "B", data(assignee_ids=["B"], reminders=[]), "checkbox-other")
        foreign = create_task(s, "T2", "A", data(assignee_ids=["A"], reminders=[]), "checkbox-foreign")
        shared_id, other_id, foreign_id = shared.id, other.id, foreign.id
        s.get(UserHub, ("T1", "A")).home_enabled = True
        s.get(UserHub, ("T1", "B")).home_enabled = True
        rows = task_rows(shared, "A")
        validate_view({"blocks": rows})
        check = rows[0]["elements"][0]
        assert rows[-1]["accessory"]["action_id"] == "hub_task"
        assert rows[0]["type"] == "actions"
        assert (
            check["type"] == "checkboxes" and check["options"][0]["description"]["text"] == "Complete my part"
        )
        assert shared.title in check["options"][0]["text"]["text"]
        assert "hub_complete:" not in json.dumps(task_rows(other, "A"))
    app = build_bolt(config, db)
    # Exact action ID, selected option, verified channel, workspace and assignment are all required.
    assert send_action(app, "hub_complete:" + shared_id, selected_options=[]).status == 200
    assert send_action(app, "hub_complete:" + shared_id, selected_options=[{"value": other_id}]).status == 200
    assert send_action(app, "hub_complete:" + other_id, selected_options=[{"value": other_id}]).status == 200
    assert (
        send_action(app, "hub_complete:" + foreign_id, selected_options=[{"value": foreign_id}]).status == 200
    )
    with db() as s:
        assert s.get(Task, shared_id).status == "not_started"
        assert s.get(Task, other_id).status == "not_started"
        assert s.get(Task, foreign_id).status == "not_started"
    assert (
        send_action(app, "hub_complete:" + shared_id, selected_options=[{"value": shared_id}]).status == 200
    )
    assert send_action(app, "hub_complete:" + shared_id, selected_options=[]).status == 200
    assert (
        send_action(app, "hub_complete:" + shared_id, selected_options=[{"value": shared_id}]).status == 200
    )
    with db() as s:
        assert s.get(TaskMember, ("T1", shared_id, "A")).status == "completed"
        assert s.get(TaskMember, ("T1", shared_id, "B")).status == "not_started"
        assert s.get(Task, shared_id).status != "completed"
        assert "hub_complete:" not in json.dumps(task_rows(s.get(Task, shared_id), "A"))
    drain(db, c)
    assert any("Your part is complete" in json.dumps(call.kwargs) for call in c.views_publish.call_args_list)
    assert (
        send_action(
            app, "hub_complete:" + shared_id, user="B", selected_options=[{"value": shared_id}]
        ).status
        == 200
    )
    with db() as s:
        assert s.get(Task, shared_id).status == "completed"
        assert s.get(UserHub, ("T1", "B")).banner == "Action item complete. Nice work!"


def test_odoo_preview_is_read_only_and_requires_current_project_access(db, config, monkeypatch):
    from tinylabrat.models import Task

    c = client()
    for method in ["conversations_info", "conversations_members", "views_open"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        item = create_task(
            s,
            "T1",
            "A",
            data(
                title="Calibrate fictional sensor",
                description="Check the sample signal.",
                assignee_ids=["A", "B"],
                reminders=[],
                priority="high",
            ),
            "odoo-preview",
        )
        other = create_task(s, "T2", "A", data(assignee_ids=["A"], reminders=[]), "odoo-other")
        item_id, other_id = item.id, other.id
        before = len(list(s.scalars(select(Job))))
    app = build_bolt(config, db)
    assert send_action(app, "hub_task", selected_option={"value": "odoo_preview:" + item_id}).status == 200
    view = c.views_open.call_args.kwargs["view"]
    validate_view(view)
    View(**view).to_dict()
    rendered = json.dumps(view)
    for label in [
        "Coming soon",
        "Nothing has been sent",
        "Calibrate fictional sensor",
        "Check the sample signal.",
        "Assignee(s)",
        "<@A>",
        "<@B>",
        "Deadline",
        "UTC",
        "Priority",
        "High",
        "Meeting/date",
        item_id,
        "default stage",
    ]:
        assert label in rendered
    assert "submit" not in view and "mailto:" not in rendered
    assert send_action(app, "hub_task", selected_option={"value": "odoo_preview:" + other_id}).status == 200
    assert c.views_open.call_args.kwargs["view"]["title"]["text"] == "Task unavailable"
    with db() as s:
        assert s.get(Task, item_id).status == "not_started"
        assert len(list(s.scalars(select(Job)))) == before
    c.chat_postMessage.assert_not_called()


def test_largest_supported_project_overview_stays_within_native_and_fallback_limits():
    from types import SimpleNamespace as S

    from tinylabrat.home import home_view, standard_home

    groups = []
    for i in range(16):
        rows = [
            S(
                id=f"R{i}-{j}",
                population="Demo",
                visit=f"Visit {j}",
                title=f"Demo visit {j}",
                current=1,
                target=10,
            )
            for j in range(9)
        ]
        groups.append(S(id=f"rec{i}", kind="recruitment", title=f"Recruitment {i}", rows=rows))
    for i in range(4):
        groups.append(S(id=f"note{i}", kind="freeform", title=f"Note {i}", note="&" * 3000, rows=[]))
    tasks = [
        S(
            id=f"task{i}",
            title=f"Fictional task {i}",
            due_at=time.time() + 1000,
            channel_id="C1",
            status="not_started",
            priority="normal",
            members=[S(user_id="A", status="not_started")],
        )
        for i in range(4)
    ]
    seen = set()
    for page in range(4):
        hub = S(
            home_state=json.dumps(
                {
                    "view": "project",
                    "channel": "C1",
                    "structured_page": page,
                    "notes": True,
                    "recruitment_expanded": {f"rec{i}": True for i in range(16)},
                    "dashboard_expanded": {**{f"note:note{i}": True for i in range(4)}, "tasks:all": True},
                }
            ),
            banner="",
        )
        view = home_view([], [], "A", hub, {"channel": "C1", "groups": groups, "tasks": tasks})
        validate_view(view)
        validate_view(standard_home(view))
        for c in view["blocks"]:
            if c["type"] == "container" and "Recruitment" in c["title"]["text"]:
                seen.add(c["title"]["text"])
        if page < 3:
            assert "home_structured_next" in json.dumps(view)
        if page > 0:
            assert "home_structured_previous" in json.dumps(view)
    assert len(seen) == 16


def test_project_options_only_show_bot_and_requester_shared_channels(db, config, monkeypatch):
    from tinylabrat.slack import joined_project_options

    c = client()

    def page(**kwargs):
        assert kwargs.get("user") in {None, "A"}
        assert kwargs["types"] == "public_channel,private_channel"
        assert kwargs["exclude_archived"] is True
        if kwargs.get("user") is None:
            if not kwargs["cursor"]:
                return {
                    "channels": [
                        {"id": "C1", "name": "alpha"},
                        {"id": "C5", "name": "bot-only"},
                        {"id": "C2", "name": "archived", "is_archived": True},
                        {"id": "C3", "name": "external", "is_ext_shared": True},
                    ],
                    "response_metadata": {"next_cursor": "bot-page2"},
                }
            return {"channels": [{"id": "G1", "name": "beta", "is_private": True}], "response_metadata": {}}
        if not kwargs["cursor"]:
            return {
                "channels": [
                    {"id": "C1", "name": "alpha"},
                    {"id": "C2", "name": "archived", "is_archived": True},
                    {"id": "C3", "name": "external", "is_ext_shared": True},
                    {"id": "C4", "name": "requester-only"},
                ],
                "response_metadata": {"next_cursor": "page2"},
            }
        return {"channels": [{"id": "G1", "name": "beta", "is_private": True}], "response_metadata": {}}

    c.users_conversations.side_effect = page
    assert [o["value"] for o in joined_project_options(c, "A")] == ["C1", "G1"]
    assert [o["value"] for o in joined_project_options(c, "A", "Bet")] == ["G1"]
    monkeypatch.setattr(
        "slack_sdk.WebClient.users_conversations", lambda self, **kw: c.users_conversations(**kw)
    )
    app = build_bolt(config, db)
    response = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="project-options",
            payload={
                "type": "block_suggestion",
                "action_id": "home_project",
                "value": "",
                "team": {"id": "T1"},
                "user": {"id": "A"},
                "api_app_id": "AAPP001",
            },
        ),
    )
    assert response.status == 200
    assert [o["value"] for o in json.loads(response.body)["options"]] == ["C1", "G1"]
    assert {call.kwargs.get("user") for call in c.users_conversations.call_args_list} == {None, "A"}
    # A previously listed project must still be rejected after the bot leaves it.
    c.conversations_info.return_value = {"channel": {"is_member": False}}
    for method in ("conversations_info", "conversations_members"):
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _m=method, **kw: getattr(c, _m)(**kw)
        )
    assert send_action(app, "home_project", selected_option={"value": "C1"}).status == 200
    with db() as s:
        assert s.get(Dashboard, ("T1", "C1")) is None
    c.conversations_history.assert_not_called()
    c.chat_postMessage.assert_not_called()


def test_category_marker_is_structured_and_progress_has_extended_width():
    from tinylabrat.home import card, standard_home
    from tinylabrat.project_blocks import progress

    block = card(
        "Recruitment", [{"type": "section", "text": {"type": "mrkdwn", "text": "Demo"}}], marker="green"
    )
    assert block["title"]["text"] == "Recruitment"
    marker = block["rich_text_title"]["elements"][0]["elements"][0]
    assert marker == {"type": "emoji", "name": "large_green_circle"}
    fallback = standard_home({"blocks": [block]})
    assert "Recruitment" in json.dumps(fallback) and "large_green_circle" not in json.dumps(fallback)
    bar, numeric = progress(22, 20).split("\n")
    assert len(bar) == 28 and all(ch == "🟦" for ch in bar)
    assert "110%" in numeric and "22/20" in numeric


def test_shared_recruitment_focus_is_edited_in_manage_project_and_visible_in_collapsed_summary(
    db, config, monkeypatch
):
    from tinylabrat.home import home_view, load_project
    from tinylabrat.projects import focused_rows, get_section

    c = client()
    for method in ["conversations_info", "conversations_members", "views_open", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _m=method, **kw: getattr(c, _m)(**kw)
        )
    with db.begin() as s:
        rec, note = prepare(s)
        rec_id, note_id = rec.id, note.id
        rec.rows[0].current = 5
        row_ids = [rec.rows[0].id, rec.rows[1].id]
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_enabled = True
        hub.home_state = json.dumps({"view": "project", "channel": "C1"})
    app = build_bolt(config, db)
    assert send_action(app, "home_tools", selected_option={"value": "manage:C1"}).status == 200
    editor = c.views_open.call_args.kwargs["view"]
    assert "Edit focus milestones" in json.dumps(editor)
    edit = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="focus-editor",
            payload={
                "type": "block_actions",
                "team": {"id": "T1"},
                "user": {"id": "A"},
                "view": {**editor, "id": "editor", "hash": "hash"},
                "actions": [
                    {"action_id": "project_focus_milestones", "value": "C1:" + rec_id, "action_ts": "edit"}
                ],
            },
        ),
    )
    assert edit.status == 200
    modal = c.views_update.call_args.kwargs["view"]
    assert modal["callback_id"] == "project_focus_save"
    assert "multi_external_select" in json.dumps(modal)
    response = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="focus-options",
            payload={
                "type": "block_suggestion",
                "action_id": f"focus_select:C1:{rec_id}",
                "value": "",
                "team": {"id": "T1"},
                "user": {"id": "A"},
                "api_app_id": "AAPP001",
            },
        ),
    )
    assert response.status == 200
    assert set(row_ids) <= {o["value"] for o in json.loads(response.body)["options"]}

    def submit(ids, request, fixture=modal, channel="C1", section_id=rec_id):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id=request,
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "view": {
                        **fixture,
                        "id": request,
                        "private_metadata": json.dumps({"channel": channel, "section": section_id}),
                        "state": {
                            "values": {
                                "focus": {
                                    f"focus_select:{channel}:{section_id}": {
                                        "selected_options": [{"value": value} for value in ids]
                                    }
                                }
                            }
                        },
                    },
                },
            ),
        )

    assert submit(row_ids, "save-focus").status == 200
    with db() as s:
        assert [r.id for r in focused_rows(get_section(s, "T1", "C1", rec_id))] == row_ids
        h = s.get(UserHub, ("T1", "A"))
        view = home_view([], [], "A", h, load_project(s, "T1", "A", h, c))
        validate_view(view)
        cards = [b for b in view["blocks"] if b["type"] == "container"]
        card = cards[0]
        assert not card["is_collapsible"] and card["has_header_divider"]
        assert card["title"]["text"] == "Recruitment"
        assert len(card["child_blocks"]) == 1
        summary = card["child_blocks"][0]["text"]["text"]
        assert "*Current Milestones*\n" in summary and "5/40" in summary
        assert card["child_blocks"][0]["accessory"]["action_id"] == "home_recruitment_toggle"
        assert "View all visits" not in json.dumps(card)
        assert "focus_select:" not in json.dumps(card)
    assert send_action(app, "home_recruitment_toggle", value=rec_id).status == 200
    with db() as s:
        h = s.get(UserHub, ("T1", "A"))
        view = home_view([], [], "A", h, load_project(s, "T1", "A", h, c))
        recruitment = next(b for b in view["blocks"] if b["type"] == "container")
        assert recruitment["title"]["text"] == "Recruitment"
        assert "*Visit goals*" not in json.dumps(recruitment)
        assert "View all visits" in json.dumps(recruitment)
        assert "Current Milestones" in json.dumps(recruitment)
        assert any(
            b["type"] == "context" and "Current milestone" in json.dumps(b)
            for b in recruitment["child_blocks"]
        )
        assert "\u2605" in json.dumps(recruitment, ensure_ascii=False)
    assert send_action(app, "home_recruitment_toggle", value=rec_id).status == 200
    with db() as s:
        h = s.get(UserHub, ("T1", "A"))
        view = home_view([], [], "A", h, load_project(s, "T1", "A", h, c))
        recruitment = next(b for b in view["blocks"] if b["type"] == "container")
        assert "Current Milestones" in json.dumps(recruitment)
        assert "View all visits" not in json.dumps(recruitment)
    # Stale Home selectors cannot edit the team preference; neither can foreign or non-recruitment rows.
    assert send_action(app, f"focus_select:C1:{rec_id}", selected_option={"value": "none"}).status == 200
    assert submit(row_ids, "note-rejected", section_id=note_id).status == 200
    assert submit(row_ids, "foreign-rejected", channel="C2").status == 200
    with db() as s:
        assert [r.id for r in focused_rows(get_section(s, "T1", "C1", rec_id))] == row_ids
        assert get_section(s, "T1", "C1", note_id).focus_row_id is None
    assert submit([], "clear-focus").status == 200
    with db() as s:
        assert not focused_rows(get_section(s, "T1", "C1", rec_id))


def test_recruitment_compact_view_groups_populations_and_uses_one_line_per_visit():
    from types import SimpleNamespace as S

    from tinylabrat.home import project_section_card, standard_home

    rows = [
        S(id="one", population="Demo group", visit="Visit 1", title="Demo", current=5, target=20),
        S(id="two", population="Other group", visit="Visit 1", title="Other", current=0, target=10),
        S(id="three", population="Demo group", visit="Visit 2", title="Demo", current=22, target=20),
        S(id="four", population="Demo group", visit="Visit 3", title="Demo", current=2, target=0),
    ]
    group = S(id="demo", title="Recruitment", kind="recruitment", rows=rows, focus_row_ids="[]")
    card = project_section_card(group, "C1", {"recruitment_expanded": {"demo": True}})[0]
    headings = [b for b in card["child_blocks"] if b["type"] == "header"]
    assert [(b["text"]["text"], b["level"]) for b in headings] == [("Demo group", 3), ("Other group", 3)]
    groups = [b["elements"][0] for b in card["child_blocks"] if b["type"] == "rich_text"]
    assert len(groups) == 2 and all(item["type"] == "rich_text_section" for item in groups)
    first, second = [item["elements"][0]["text"].splitlines() for item in groups]
    assert all(line.startswith("\u2002\u2002") for line in first + second)
    assert first[0].strip().startswith("Visit 1  ") and "5/20" in first[0] and "25%" in first[0]
    assert first[1].strip().startswith("Visit 2  ") and "110%" in first[1] and "22/20" in first[1]
    assert "no goal set" in first[2] and "0%" not in first[2]
    assert second[0].strip().startswith("Visit 1  ") and "0/10" in second[0]
    assert len(first + second) == len(rows)
    assert "rich_text_list" not in json.dumps(card)
    assert "Current Milestone" in json.dumps(card)
    view = {"type": "home", "blocks": [card]}
    validate_view(view)
    validate_view(standard_home(view))


def test_recruitment_compact_preview_shows_twelve_visits_and_remainder():
    from types import SimpleNamespace as S

    from tinylabrat.home import project_section_card

    rows = [
        S(id=f"R{i}", population="Group", visit=f"Visit {i + 1}", title="Demo", current=1, target=10)
        for i in range(15)
    ]
    group = S(id="demo", title="Recruitment", kind="recruitment", rows=rows, focus_row_ids="[]")
    card = project_section_card(group, "C1", {"recruitment_expanded": {"demo": True}})[0]
    rendered = json.dumps(card)
    assert "Visit 12" in rendered and "Visit 13" not in rendered
    assert "+ 3 more visit goals" in rendered and "View all visits" in rendered


def test_recruitment_many_populations_retains_all_focus_and_visits_in_native_block_budget():
    from types import SimpleNamespace as S

    from tinylabrat.home import project_section_card, standard_home

    rows = [
        S(id=f"R{i}", population=f"Group {i}", visit=f"Goal {i}", title="Demo", current=1, target=10)
        for i in range(12)
    ]
    group = S(
        id="demo",
        title="Recruitment",
        kind="recruitment",
        rows=rows,
        focus_row_ids=json.dumps([r.id for r in rows[:5]]),
        focus_row_id=None,
    )
    for expanded in (True, False):
        card = project_section_card(group, "C1", {"recruitment_expanded": {"demo": expanded}})[0]
        view = {"type": "home", "blocks": [card]}
        validate_view(view)
        validate_view(standard_home(view))
        assert card["title"]["text"] == "Recruitment" and card["has_header_divider"]
        if expanded:
            rich = next(b for b in card["child_blocks"] if b["type"] == "rich_text")
            headings = rich["elements"][::2]
            rows_rendered = rich["elements"][1::2]
            assert [e["elements"][0]["text"] for e in headings] == [f"Group {i}" for i in range(12)]
            assert len(rows_rendered) == 12
            for i, item in enumerate(rows_rendered):
                assert item["type"] == "rich_text_section"
                line = item["elements"][0]["text"]
                assert line.startswith(f"\u2002\u2002Goal {i}  ")
                assert line.endswith("\u2605") == (i < 5)
        else:
            assert len(card["child_blocks"]) == 1
            summary = card["child_blocks"][0]["text"]["text"]
            assert all(f"Goal {i}" in summary for i in range(5))
            assert "Goal 5" not in summary


def test_manage_project_consolidates_add_edit_delete_and_protects_reviewed_section(db, config, monkeypatch):
    from tinylabrat.home import home_tools
    from tinylabrat.models import ProjectRow, Task
    from tinylabrat.project_blocks import editor_modal
    from tinylabrat.projects import get_section, sections

    c = client()
    for method in ["conversations_info", "conversations_members", "views_update", "views_open"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        rec, note = prepare(s)
        rec_id, note_id = rec.id, note.id
        rec.rows[0].current = 4
        row_ids = [r.id for r in rec.rows]
        task_id = tasks(s, "T1", "C1")[0].id
        s.get(Dashboard, ("T1", "C1")).section_id = rec_id
        s.get(Dashboard, ("T1", "C1")).population = rec.rows[0].population
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_state = json.dumps(
            {
                "view": "project",
                "channel": "C1",
                "section": rec_id,
                "population": row_ids[0],
                "recruitment_expanded": {rec_id: True},
                "dashboard_expanded": {f"section:{rec_id}": True, f"note:{note_id}": True},
            }
        )
        first = editor_modal("C1", sections(s, "T1", "C1"), rec_id)
        note_editor = editor_modal("C1", sections(s, "T1", "C1"), note_id)
    validate_view(first)
    validate_view(note_editor)
    menu = home_tools("C1")
    assert [o["value"] for o in menu["options"]] == ["manage:C1", "settings", "refresh"]
    assert first["title"]["text"] == "Manage Project"
    assert first["blocks"][1]["accessory"]["action_id"] == "project_add_section"
    controls = [
        e
        for b in first["blocks"]
        for e in b.get("elements", [])
        if e.get("action_id") in {"project_edit_section", "project_delete_section"}
    ]
    assert [e["action_id"] for e in controls] == ["project_edit_section", "project_delete_section"]
    button = controls[1]
    assert button["confirm"]["style"] == "danger"
    assert "7 visit goals" in button["confirm"]["text"]["text"]
    assert "Other sections and action items remain" in button["confirm"]["text"]["text"]
    assert "Delete section" in json.dumps(note_editor)
    app = build_bolt(config, db)

    def click(fixture, value, request="delete", user="A"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id=request,
                payload={
                    "type": "block_actions",
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "view": {**fixture, "id": request, "hash": "hash"},
                    "actions": [
                        {"action_id": "project_delete_section", "value": value, "action_ts": request}
                    ],
                },
            ),
        )

    target = button["value"]
    # Incorrect selected section, foreign channel, unsupported surface, and revoked membership.
    assert click(note_editor, target, "mismatch").status == 200
    assert click(first, target.replace("C1:", "C2:", 1), "foreign").status == 200
    assert click({**first, "callback_id": "project_section_save"}, target, "wrong-modal").status == 200
    c.conversations_members.return_value = {"members": ["B", "BOT"]}
    assert click(first, target, "denied").status == 200
    c.conversations_members.return_value = {"members": ["A", "B", "BOT"]}
    with db.begin() as s:
        assert {g.id for g in sections(s, "T1", "C1")} == {rec_id, note_id}
        # A collaborator changes data after the confirmation was rendered.
        rec = get_section(s, "T1", "C1", rec_id)
        rec.rows[0].current = 5
    assert click(first, target, "stale").status == 200
    assert "changed" in json.dumps(c.views_update.call_args.kwargs)
    with db() as s:
        assert len(get_section(s, "T1", "C1", rec_id).rows) == 7
        reviewed = editor_modal("C1", sections(s, "T1", "C1"), rec_id)
    target = next(
        e["value"]
        for b in reviewed["blocks"]
        for e in b.get("elements", [])
        if e.get("action_id") == "project_delete_section"
    )
    assert click(reviewed, target).status == 200
    assert click(reviewed, target).status == 200  # signed delivery retry is idempotent
    assert "Section deleted" in json.dumps(c.views_update.call_args.kwargs)
    with db() as s:
        assert [g.id for g in sections(s, "T1", "C1")] == [note_id]
        assert all(s.get(ProjectRow, row_id) is None for row_id in row_ids)
        assert s.get(Task, task_id) is not None
        dashboard = s.get(Dashboard, ("T1", "C1"))
        assert dashboard.section_id is None and dashboard.population is None
        state = home_state(s.get(UserHub, ("T1", "A")))
        assert state["section"] == "overview" and rec_id not in state["recruitment_expanded"]
        assert state["dashboard_expanded"] == {f"note:{note_id}": True}
    updated = c.views_update.call_args.kwargs["view"]
    assert updated["callback_id"] == "project_editor"
    assert "Add section" in json.dumps(updated) and "Project notes" in json.dumps(updated)
    c.chat_postMessage.assert_not_called()


def test_native_recruitment_card_keeps_late_focus_goals_in_bounded_preview():
    from types import SimpleNamespace as S

    from tinylabrat.home import project_section_card, standard_home

    rows = [
        S(
            id=f"R{i}",
            population="Long population " + "x" * 24,
            visit=f"Visit {i}",
            title="Goal",
            current=1_000_000_000,
            target=1,
        )
        for i in range(20)
    ]
    group = S(
        id="demo",
        title="Recruitment " + "x" * 48,
        kind="recruitment",
        rows=rows,
        focus_row_ids=json.dumps([r.id for r in rows[-5:]]),
        focus_row_id=None,
    )
    card = project_section_card(group, "C1")[0]
    assert card["has_header_divider"] and not card["is_collapsible"]
    assert card["title"]["text"] == group.title
    summary = card["child_blocks"][0]["text"]["text"]
    assert "1000000000/1" in summary and "Visit 19" in summary and "Visit 15" in summary
    assert "Visit 14" not in summary
    card = project_section_card(group, "C1", {"recruitment_expanded": {"demo": True}})[0]
    body = json.dumps(card["child_blocks"], ensure_ascii=False)
    assert body.count("\u2605") == 6 and "Visit 19" in body and "Visit 15" in body
    assert "+ 8 more visit goals" in body
    assert "home_recruitment_toggle" in body
    view = {"type": "home", "blocks": [card]}
    validate_view(view)
    validate_view(standard_home(view))


def test_home_navigation_and_disclosure_are_private_to_each_user(db, config, monkeypatch):
    from tinylabrat.home import home_view, load_project

    c = client()
    for method in ("conversations_info", "conversations_members", "views_open", "views_update"):
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _m=method, **kw: getattr(c, _m)(**kw)
        )
    with db.begin() as s:
        rec, note = prepare(s)
        rec_id = rec.id
        for user in ("A", "B"):
            hub = s.get(UserHub, ("T1", user))
            if not hub:
                hub = UserHub(team_id="T1", user_id=user, home_enabled=True)
                s.add(hub)
            hub.home_enabled = True
            hub.home_state = json.dumps({"view": "mine", "personal_expanded": {"C1": False}})
    app = build_bolt(config, db)
    assert send_action(app, "home_project", user="A", selected_conversation="C1").status == 200
    assert send_action(app, "home_recruitment_toggle", user="A", value=rec_id).status == 200
    assert send_action(app, "home_personal_toggle", user="B", value="C1:open").status == 200
    assert send_action(app, "home_personal_toggle", user="B", value="C1:open").status == 200
    with db() as s:
        a, b = (s.get(UserHub, ("T1", user)) for user in ("A", "B"))
        assert home_state(a)["view"] == "project"
        assert home_state(a)["recruitment_expanded"][rec_id] is True
        assert home_state(b)["view"] == "mine"
        assert home_state(b)["personal_expanded"] == {"C1": True}
        for user, hub in (("A", a), ("B", b)):
            items = personal_tasks(s, "T1", user)
            project = load_project(s, "T1", user, hub, c) if user == "A" else None
            view = home_view(items, items, user, hub, project)
            validate_view(view)
            buttons = [
                e
                for block in walk_blocks(view["blocks"])
                for e in [
                    *block.get("elements", []),
                    *([block["accessory"]] if block.get("accessory") else []),
                ]
                if e["type"] == "button"
            ]
            assert len([e for e in buttons if e.get("style") == "primary"]) == 1
            assert all(
                e.get("style") is None
                for e in buttons
                if e["action_id"] in {"project_add_note", "open_assign", "hub_assign", "project_edit_note"}
            )
    assert send_action(app, "home_personal_toggle", user="B", value="C1:close").status == 200
    with db() as s:
        a, b = (s.get(UserHub, ("T1", user)) for user in ("A", "B"))
        assert home_state(b)["personal_expanded"]["C1"] is False
        assert home_state(a)["recruitment_expanded"][rec_id] is True
    c.chat_postMessage.assert_not_called()


def test_compact_task_list_has_one_add_action_leading_checks_and_dividers(db):
    from tinylabrat.home import home_view, task_rows
    from tinylabrat.service import PERSONAL_PAGE_SIZE

    with db.begin() as s:
        saved = [
            create_task(
                s,
                "T1",
                "A",
                data(title=f"Fictional & item {i}", assignee_ids=["A"], reminders=[]),
                f"row{i}",
            )
            for i in range(5)
        ]
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_state = json.dumps({"personal_expanded": {"C1": True}})
        items = personal_tasks(s, "T1", "A")
        view = home_view(items, items, "A", hub)
        validate_view(view)
        validate_view(standard_home(view))
        buttons = [
            e
            for b in walk_blocks(view["blocks"])
            for e in b.get("elements", [])
            if e.get("type") == "button" and e.get("text", {}).get("text") == "Add action item"
        ]
        assert len(buttons) == 1 and buttons[0]["action_id"] == "hub_assign"
        task_card = next(b for b in view["blocks"] if b["type"] == "container")
        children = task_card["child_blocks"]
        assert len(children) <= 10
        checks = [
            b["elements"][0]
            for b in children
            if b["type"] == "actions" and b["elements"][0]["type"] == "checkboxes"
        ]
        assert len(checks) == PERSONAL_PAGE_SIZE
        assert sum(b["type"] == "divider" for b in children) == len(checks) - 1
        assert all("description" not in check["options"][0] for check in checks)
        assert all("Fictional &amp; item" in check["options"][0]["text"]["text"] for check in checks)
        assert "home_task_next" in json.dumps(task_card)
        title, details, footer = task_rows(saved[0], "A")
        assert title["elements"][0]["action_id"] == "hub_complete:" + saved[0].id
        assert details["fields"][0]["text"] == "*Assigned to*\n<@A>"
        assert details["fields"][1]["text"].startswith("*Due*\n<!date^")
        assert footer["text"]["text"] == "*Status*\nNot started"
        assert "New" not in title["elements"][0]["options"][0]["text"]["text"]
        assert "<#C1>" not in json.dumps(task_card)
        assert {"View details", "Acknowledge", "Start action item", "Report blocker"} <= {
            o["text"]["text"] for o in footer["accessory"]["options"]
        }


def test_new_assignment_badges_and_counts_clear_only_for_the_acknowledging_assignee(db):
    from tinylabrat.home import home_view, task_rows

    with db.begin() as s:
        task = create_task(
            s,
            "T1",
            "LEAD",
            data(title="Fictional assignment", assignee_ids=["A", "B"], reminders=[]),
            "new-badge",
        )
        for user in ("A", "B"):
            row = task_rows(task, user)[0]
            label = row["elements"][0]["options"][0]["text"]["text"]
            assert label.startswith("\U0001f195 ")
            hub = s.get(UserHub, ("T1", user))
            hub.home_state = json.dumps({"personal_expanded": {task.channel_id: False}})
            items = personal_tasks(s, "T1", user)
            view = home_view(items, items, user, hub)
            validate_view(view)
            assert "\U0001f195 1 new" in json.dumps(view, ensure_ascii=False)
        assert "\U0001f195" not in json.dumps(task_rows(task, "LEAD"), ensure_ascii=False)
        change_status(s, "T1", "A", task.id, "acknowledged", "ack-a")
        for user, expected in (("A", False), ("B", True)):
            row = task_rows(task, user, personal=False)[0]
            assert row["elements"][0]["options"][0]["text"]["text"].startswith("\U0001f195 ") is expected
            hub = s.get(UserHub, ("T1", user))
            items = personal_tasks(s, "T1", user)
            view = home_view(items, items, user, hub)
            assert ("\U0001f195 1 new" in json.dumps(view, ensure_ascii=False)) is expected
