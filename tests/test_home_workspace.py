import json

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest
from test_dm_hub import client
from test_home import validate_view, walk_blocks
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.home import home_state, home_view, load_project
from tinylabrat.models import Dashboard, UserHub
from tinylabrat.projects import save_population, save_row, save_section
from tinylabrat.service import create_task, enable_dashboard, personal_tasks, reset_interfaces


def prepare(s):
    create_task(s, "T1", "A", data(assignee_ids=["A", "B"], reminders=[]), "task")
    enable_dashboard(s, "T1", "A", "C1")
    group = save_section(s, "T1", "B", "C1", "Recruitment", "rec", kind="recruitment")
    note = save_section(s, "T1", "B", "C1", "Project notes", "note", note="Private project content")
    save_population(
        s,
        "T1",
        "B",
        "C1",
        group.id,
        "Group A",
        "Baseline\nVisit 2\nVisit 3\nVisit 4\nFollow-up",
        "40",
        "utta",
    )
    save_population(s, "T1", "B", "C1", group.id, "Controls", "Baseline\nFollow-up", "30", "con")
    return group, note


def test_project_workspace_round_trip_is_private_and_does_not_switch_channel_dashboard(
    db, config, monkeypatch
):
    c = client()
    for method in ["conversations_info", "conversations_members", "views_open", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        recruitment, notes = prepare(s)
        rec_id, note_id = recruitment.id, notes.id
        control_id = [row.id for row in recruitment.rows if row.population == "Controls"][-1]
        hub = s.get(UserHub, ("T1", "B"))
        hub.home_enabled = True
        dashboard = s.get(Dashboard, ("T1", "C1"))
        dashboard.section_id = notes.id
    app = build_bolt(config, db)

    def action(action_id, **values):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="home",
                payload={
                    "type": "block_actions",
                    "team": {"id": "T1"},
                    "user": {"id": "B"},
                    "trigger_id": "trigger",
                    "view": {"type": "home", "id": "HOME", "callback_id": "tinylabrat_home"},
                    "actions": [{"action_id": action_id, "action_ts": "1", **values}],
                },
            ),
        )

    assert action("home_project", selected_conversation="C1").status == 200
    assert action("home_section", selected_option={"value": rec_id}).status == 200
    assert action("home_population", selected_option={"value": control_id}).status == 200
    with db() as s:
        hub = s.get(UserHub, ("T1", "B"))
        assert home_state(hub).get("population") == control_id, (home_state(hub), hub.banner, control_id)
        project = load_project(s, "T1", "B", hub, c)
        view = home_view(personal_tasks(s, "T1", "B"), [], "B", hub, project)
        validate_view(view)
        native = json.dumps(list(walk_blocks(view["blocks"])))
        assert "2 populations" in native and "7 visits" in native
        content = json.dumps([b["text"] for b in walk_blocks(view["blocks"]) if b["type"] == "section"])
        assert "Group A" not in content
        population_menu = next(
            e
            for b in view["blocks"]
            for e in b.get("elements", [])
            if e.get("action_id") == "home_population"
        )
        assert population_menu["initial_option"]["text"]["text"] == "Controls"
        assert "Private project content" not in native
        assert s.get(Dashboard, ("T1", "C1")).section_id == note_id
        assert home_state(s.get(UserHub, ("T1", "A"))) != home_state(hub)
    assert action("home_section", selected_option={"value": note_id}).status == 200
    with db() as s:
        hub = s.get(UserHub, ("T1", "B"))
        view = home_view([], [], "B", hub, load_project(s, "T1", "B", hub, c))
        assert "Private project content" in json.dumps(view)
        assert "Baseline" not in json.dumps(view)
    assert action("home_edit", value=rec_id).status == 200
    assert c.views_open.call_args.kwargs["view"]["callback_id"] == "project_editor"
    assert action("home_task_title", value="Collect the next session").status == 200
    modal = c.views_open.call_args.kwargs["view"]
    assert modal["callback_id"] == "create_task" and modal["private_metadata"] == "C1"
    fields = {b["block_id"]: b["element"] for b in modal["blocks"] if b["type"] == "input"}
    assert fields["title"]["initial_value"] == "Collect the next session"
    assert fields["assignee"]["initial_users"] == ["B"]
    assert action("project_add_population", value="C1:" + rec_id).status == 200
    population_form = c.views_open.call_args.kwargs["view"]
    assert population_form["callback_id"] == "project_population_save"
    assert "PHI" in population_form["blocks"][0]["text"]["text"]
    result = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="population",
            payload={
                "type": "view_submission",
                "team": {"id": "T1"},
                "user": {"id": "B"},
                "view": {
                    **population_form,
                    "id": "POPULATION",
                    "state": {
                        "values": {
                            "population": {"value": {"value": "Pilot"}},
                            "visits": {"value": {"value": "Baseline\nFinal"}},
                            "target": {"value": {"value": "10"}},
                        }
                    },
                },
            },
        ),
    )
    assert result.status == 200 and json.loads(result.body)["response_action"] == "update"
    assert action("home_visit_next", value="1").status == 200
    assert action("home_task_next", value="1").status == 200
    assert action("home_filter_active", value="active").status == 200
    c.views_update.assert_not_called()
    c.chat_postMessage.assert_not_called()
    assert action("home_all", value="all").status == 200
    with db() as s:
        assert home_state(s.get(UserHub, ("T1", "B"))) == {}
    c.conversations_members.return_value = {"members": ["A", "BOT"]}
    assert action("home_project", selected_conversation="C1").status == 200
    with db() as s:
        assert "channel" not in home_state(s.get(UserHub, ("T1", "B")))
        assert s.get(UserHub, ("T1", "B")).banner


def test_recruitment_has_no_fixed_visit_limit_and_keeps_individual_goals(db):
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        group = save_section(s, "T1", "B", "C1", "Progress", "rec", kind="recruitment")
        names = "\n".join(f"Visit {index}" for index in range(1, 106))
        save_population(s, "T1", "B", "C1", group.id, "Group A", names, "40", "batch")
        save_population(s, "T1", "B", "C1", group.id, "Group A", names, "40", "batch")
        assert len(group.rows) == 105
        first = group.rows[0]
        save_row(
            s,
            "T1",
            "B",
            "C1",
            group.id,
            {"population": "Group A", "visit": "Baseline", "current": "41", "target": "40"},
            "update",
            first.id,
        )
        assert first.current == 41 and first.target == 40 and first.visit == "Baseline"
        with pytest.raises(ValueError, match="different"):
            save_population(s, "T1", "B", "C1", group.id, "Controls", "Baseline\nbaseline", "30", "bad")
        assert len(group.rows) == 105
        save_population(s, "T1", "B", "C1", group.id, "Controls", "Baseline\nFinal", "30", "controls")
        assert len(group.rows) == 107
        hub = UserHub(
            team_id="T1",
            user_id="A",
            home_state=json.dumps({"view": "project", "channel": "C1", "section": group.id, "visit_page": 1}),
        )
        project = {"channel": "C1", "groups": [group], "tasks": []}
        view = home_view([], [], "A", hub, project)
        validate_view(view)
        assert "107 visits" in json.dumps(view)


def test_membership_loss_hides_project_data_and_assignment_restores_visible_task(db):
    c = client()
    with db.begin() as s:
        prepare(s)
        hub = s.get(UserHub, ("T1", "B"))
        hub.home_enabled = True
        hub.home_state = json.dumps({"channel": "C1", "notes": True})
        c.conversations_members.return_value = {"members": ["A", "BOT"]}
        assert load_project(s, "T1", "B", hub, c) is None
        assert home_state(hub) == {"view": "mine"}
        assert "Private project content" not in json.dumps(home_view([], [], "B", hub))
        hub.home_state = json.dumps({"channel": "OTHER", "filter": "project", "task_page": 99})
        hub.mode = "completed"
        task = create_task(s, "T1", "A", data(channel_id="C1", assignee_ids=["B"], reminders=[]), "new-task")
        assert home_state(hub)["filter"] == "active" and "channel" not in home_state(hub)
        assert task in personal_tasks(s, "T1", "B")
        reset_interfaces(s, "T1")
        assert home_state(hub) == {"view": "mine"}


def test_full_workspace_fits_slack_limits_for_long_notes_and_many_tasks(db):
    c = client()
    with db.begin() as s:
        recruitment, notes = prepare(s)
        notes.note = "&" * 3000
        for i in range(20):
            create_task(s, "T1", "A", data(title=f"Task {i}", assignee_ids=["A"], reminders=[]), str(i))
        hub = s.get(UserHub, ("T1", "A"))
        hub.home_state = json.dumps({"view": "project", "channel": "C1", "section": notes.id})
        project = load_project(s, "T1", "A", hub, c)
        view = home_view(personal_tasks(s, "T1", "A"), [], "A", hub, project)
        validate_view(view)
        assert view["blocks"][2]["type"] == "header"
        assert view["blocks"][2]["level"] == 1
        assert view["blocks"][0]["elements"][2]["action_id"] == "home_project"
        assert view["blocks"][0]["elements"][3]["action_id"] == "home_tools"
        assert not any(b["type"] in {"layout", "container", "input"} for b in view["blocks"][3:])
        assert sum(len(b.get("text", {}).get("text", "")) for b in view["blocks"]) > 14000
        assert notes.note == "&" * 3000
