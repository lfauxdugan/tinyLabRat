import json

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.models.blocks import Block
from slack_sdk.socket_mode.request import SocketModeRequest
from sqlalchemy import select
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import dashboard_blocks, hub_blocks
from tinylabrat.models import Dashboard, ProjectRow, ProjectSection, Task, TaskMember, UserHub, Workspace
from tinylabrat.project_blocks import editor_modal, editor_picker_modal, progress, row_modal, section_modal
from tinylabrat.projects import (
    get_row,
    get_section,
    require_editor,
    save_row,
    save_section,
    sections,
    select_population,
    select_section,
)
from tinylabrat.service import (
    Denied,
    change_status,
    clear_completed,
    create_task,
    delete_workspace,
    enable_dashboard,
    personal_tasks,
    tasks,
)


def test_clear_completed_is_personal_and_preserves_project_history(db):
    with db.begin() as s:
        group = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=[]), "group")
        change_status(s, "T1", "A", group.id, "completed", "a")
        done = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "solo")
        change_status(s, "T1", "A", done.id, "completed", "solo-done")
        other = create_task(s, "T2", "LEAD", data(assignee_ids=["A"], reminders=[]), "other")
        change_status(s, "T2", "A", other.id, "completed", "other-done")
        assert len(personal_tasks(s, "T1", "A", "completed")) == 2
        assert clear_completed(s, "T1", "A") == 2
        assert clear_completed(s, "T1", "A") == 0
        assert not personal_tasks(s, "T1", "A", "completed")
        assert personal_tasks(s, "T1", "B") == [group]
        assert len(personal_tasks(s, "T2", "A", "completed")) == 1
        assert done.status == "completed" and group.status == "in_progress"
        assert len(tasks(s, "T1", channel="C1")) == 2
        rendered = dashboard_blocks(tasks(s, "T1"), "SlackAssist")
        assert "Recently completed (1)" in json.dumps(rendered)
        # New completions still appear after clearing older ones.
        fresh = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "fresh")
        change_status(s, "T1", "A", fresh.id, "completed", "fresh-done")
        assert personal_tasks(s, "T1", "A", "completed") == [fresh]


def test_sections_values_permissions_and_channel_isolation(db):
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        enable_dashboard(s, "T1", "LEAD", "C2")
        enable_dashboard(s, "T2", "LEAD", "C1")
        save_section(s, "T1", "A", "C1", "Recruitment", "one", kind="general")
        save_section(s, "T1", "LEAD", "C1", "Duplicate delivery", "one")
        group = sections(s, "T1", "C1")[0]
        assert group.title == "Recruitment" and len(sections(s, "T1", "C1")) == 1
        values = {"title": "Participants", "current": "12", "target": "40", "assignees": ["A", "B"]}
        save_row(s, "T1", "LEAD", "C1", group.id, values, "two")
        save_row(s, "T1", "LEAD", "C1", group.id, values, "two")
        assert len(group.rows) == 1
        row = group.rows[0]
        assert json.loads(row.assignees) == ["A", "B"] and row.current == 12
        for team, channel in [("T1", "C2"), ("T2", "C1")]:
            with pytest.raises(Denied):
                get_section(s, team, channel, group.id)
            with pytest.raises(Denied):
                save_row(s, team, "LEAD", channel, group.id, values, "forged")
            with pytest.raises(Denied):
                select_section(s, team, channel, group.id)
        for bad in [{"current": "41"}, {"target": "0"}, {"current": "0.5"}, {"current": "-1"}]:
            with pytest.raises(ValueError):
                save_row(s, "T1", "LEAD", "C1", group.id, {**values, **bad}, "bad", row.id)
        save_row(s, "T1", "LEAD", "C1", group.id, {**values, "current": "20"}, "three", row.id)
        save_section(s, "T1", "LEAD", "C1", "Recruitment progress", "four", group.id)
        assert get_row(s, "T1", "C1", group.id, row.id).current == 20
        d = s.get(Dashboard, ("T1", "C1"))
        assert d.section_id is None  # Editor changes never switch the public dashboard.
        select_section(s, "T1", "C1", group.id)
        rendered = dashboard_blocks([], "SlackAssist", d, sections(s, "T1", "C1"))
        assert "50%" in json.dumps(rendered) and "20/40" in json.dumps(rendered)
        assert rendered[0]["text"]["text"] == "Project Dashboard"
        assert "SlackAssist" not in json.dumps(rendered)
        assert any(
            e.get("action_id") == "open_assign" and e["value"] == "C1"
            for b in rendered
            for e in b.get("elements", [])
        )
        select_section(s, "T1", "C1", "tasks")
        assert d.section_id is None
        delete_workspace(s, "T1")
        assert not s.scalars(select(ProjectSection).where(ProjectSection.team_id == "T1")).all()
        assert not s.scalars(select(ProjectRow).where(ProjectRow.team_id == "T1")).all()
        assert s.get(Dashboard, ("T2", "C1"))


def test_dashboard_progress_pagination_and_slack_block_limits(db):
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        for i in range(20):
            save_section(s, "T1", "LEAD", "C1", f"Section {i}", f"section-{i}", kind="general")
        groups = sections(s, "T1", "C1")
        with pytest.raises(ValueError):
            save_section(s, "T1", "LEAD", "C1", "Too many", "overflow")
        group = groups[-1]
        for i in range(17):
            save_row(
                s,
                "T1",
                "LEAD",
                "C1",
                group.id,
                {"title": f"Role {i}", "current": "1", "target": "2", "assignees": ["A"]},
                f"row-{i}",
            )
        d = s.get(Dashboard, ("T1", "C1"))
        seen = []
        for page in range(3):
            select_section(s, "T1", "C1", group.id, page)
            rendered = dashboard_blocks([], "SlackAssist", d, groups)
            assert len(rendered) <= 50
            for block in Block.parse_all(rendered):
                block.to_dict()  # Slack SDK validators check block/text/element limits.
            for block in rendered:
                action_ids = [e["action_id"] for e in block.get("elements", []) if "action_id" in e]
                assert len(action_ids) == len(set(action_ids))
            assert not any(b.get("accessory") for b in rendered)  # Public view has no editing controls.
            seen.extend(
                b["text"]["text"].split("\n")[0]
                for b in rendered
                if b.get("type") == "section" and b["text"]["text"].startswith("*Role ")
            )
            editor = editor_modal("C1", groups, group.id, page)
            for block in Block.parse_all(editor["blocks"]):
                block.to_dict()
        assert len(seen) == len(set(seen)) == 17
        select_section(s, "T1", "C1", group.id, 9999)
        dashboard_blocks([], "SlackAssist", d, groups)
        assert d.section_page == 2
        assert progress(0, 0).endswith("0% · 0/0")
        assert "100%" in progress(10, 10)
        for modal in [
            editor_picker_modal(),
            section_modal("C1", group),
            row_modal("C1", group, group.rows[0]),
        ]:
            for block in Block.parse_all(modal["blocks"]):
                block.to_dict()


def test_project_forms_dashboard_assign_and_clear_work_in_socket_mode(db, config, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_open", lambda self, **kw: opened.append(kw["view"]) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_update", lambda self, **kw: opened.append(kw["view"]) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *a, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["A", "LEAD", "BOT"]}
    )
    app = build_bolt(config, db)

    def send(payload, user="LEAD"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="test",
                payload={
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "trigger_id": "trigger",
                    **payload,
                },
            ),
        )

    def action(action_id, value, user="LEAD", modal=None):
        return send(
            {
                "type": "block_actions",
                "actions": [{"action_id": action_id, "value": value}],
                **({"view": {**modal, "id": "EDITOR", "hash": "hash"}} if modal else {}),
            },
            user,
        )

    def submit(modal, values, view_id, user="LEAD"):
        return send(
            {
                "type": "view_submission",
                "view": {
                    **modal,
                    "id": view_id,
                    "state": {"values": {k: {"value": v} for k, v in values.items()}},
                },
            },
            user,
        )

    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
    assert action("hub_projects", "projects").status == 200
    login = opened[-1]
    credentials = {"project": {"selected_conversation": "C1"}}
    assert not any(b.get("block_id") in {"username", "password"} for b in login["blocks"])
    assert "errors" in submit(login, credentials, "OUTSIDER", "OUTSIDER").body
    editor = json.loads(submit(login, credentials, "MEMBER", "A").body)["view"]
    assert editor["callback_id"] == "project_editor"
    assert action("project_add_section", "C1", modal=editor).status == 200
    saved = submit(
        opened[-1],
        {"title": {"value": "Other progress"}, "kind": {"selected_option": {"value": "general"}}},
        "S1",
    )
    assert saved.status == 200
    editor = json.loads(saved.body)["view"]
    with db() as s:
        group_id = sections(s, "T1", "C1")[0].id
    assert action("project_add_row", "C1:" + group_id, modal=editor).status == 200
    modal = opened[-1]
    values = {
        "title": {"value": "Participants"},
        "assignees": {"selected_users": ["A"]},
        "current": {"value": "12"},
        "target": {"value": "40"},
    }
    denied = submit(modal, values, "R0", "OUTSIDER")
    assert "errors" in denied.body
    assert submit(modal, values, "R1", "A").status == 200
    assert submit(modal, values, "R1").status == 200
    with db() as s:
        assert len(get_section(s, "T1", "C1", group_id).rows) == 1
        row_id = get_section(s, "T1", "C1", group_id).rows[0].id
    assert action("project_edit_row", f"C1:{group_id}:{row_id}").status == 200
    assert opened[-1]["blocks"][-1]["element"]["initial_value"] == "40"
    assert action("project_next", f"C1:{group_id}:1", "A").status == 200
    assert action("project_previous", f"C1:{group_id}:0", "A").status == 200
    assert action("open_assign", "C1").status == 200
    assert opened[-1]["callback_id"] == "create_task" and opened[-1]["private_metadata"] == "C1"
    assert (
        send(
            {
                "type": "block_actions",
                "actions": [{"action_id": "project_select", "selected_option": {"value": "C1:tasks"}}],
            },
            "A",
        ).status
        == 200
    )
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "task")
        change_status(s, "T1", "A", t.id, "completed", "done")
        task_id = t.id
        hub = s.get(UserHub, ("T1", "A"))
        hub.mode = "completed"
        blocks = hub_blocks(personal_tasks(s, "T1", "A", "completed"), "A", hub)
        assert blocks[0]["text"]["text"] == "Task Hub"
        assert any(e.get("action_id") == "hub_clear_completed" for b in blocks for e in b.get("elements", []))
    assert action("hub_clear_completed", "clear", "A").status == 200
    with db() as s:
        assert s.get(TaskMember, ("T1", task_id, "A")).hidden
        assert s.get(Task, task_id).status == "completed"


def test_editor_does_not_require_owner_or_session(db):
    with db.begin() as s:
        s.get(Workspace, "T1").owner_id = "__pending__"
        enable_dashboard(s, "T1", "A", "C1")
        group = save_section(s, "T1", "A", "C1", "Shared note", "new", note="Anyone can edit")
        save_section(s, "T1", "B", "C1", group.title, "edit", group.id, note="Updated by B")
        assert group.note == "Updated by B"
        assert require_editor(s, "T1", "A", "C1")
        assert s.get(UserHub, ("T1", "A")) is None
        with pytest.raises(Denied):
            require_editor(s, "T2", "A", "C1")


def test_recruitment_populations_visits_and_role_sections_are_independent(db):
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        recruitment = save_section(s, "T1", "LEAD", "C1", "Recruitment", "recruitment", kind="recruitment")
        collection = save_section(
            s, "T1", "LEAD", "C1", "Data Collection Roles", "collection", kind="collection"
        )
        processing = save_section(
            s, "T1", "LEAD", "C1", "Data Processing Roles", "processing", kind="processing"
        )
        for population in ["Group A", "Group B"]:
            for visit in ["Visit 1", "Visit 2", "Visit 3", "Visit 4", "Visit 5"]:
                save_row(
                    s,
                    "T1",
                    "LEAD",
                    "C1",
                    recruitment.id,
                    {"population": population, "visit": visit, "current": "12", "target": "40"},
                    population + visit,
                )
        row = recruitment.rows[0]
        with pytest.raises(ValueError):
            save_row(
                s,
                "T1",
                "LEAD",
                "C1",
                recruitment.id,
                {"population": "Group A", "visit": "Visit 1", "current": "2", "target": "20"},
                "duplicate-visit",
            )
        save_row(
            s,
            "T1",
            "LEAD",
            "C1",
            recruitment.id,
            {"population": "Group A", "visit": "Visit 1", "current": "20", "target": "40"},
            "edit-visit",
            row.id,
        )
        assert row.current == 20 and len(recruitment.rows) == 10
        for group, people in [(collection, ["A", "B"]), (processing, ["B"])]:
            save_row(
                s, "T1", "LEAD", "C1", group.id, {"title": "MoCap", "assignees": people}, group.id + "role"
            )
        assert json.loads(collection.rows[0].assignees) == ["A", "B"]
        assert json.loads(processing.rows[0].assignees) == ["B"]
        save_row(
            s,
            "T1",
            "LEAD",
            "C1",
            collection.id,
            {"title": "MoCap", "assignees": ["A", "B"], "complete": True},
            "done-role",
            collection.rows[0].id,
        )
        assert collection.rows[0].current == 1 and processing.rows[0].current == 0
        d = s.get(Dashboard, ("T1", "C1"))
        all_groups = sections(s, "T1", "C1")
        # Adding/editing data never changes the initial Action items view.
        assert d.section_id is None
        rendered = dashboard_blocks([], "SlackAssist", d, all_groups)
        text = "\n".join(b["text"]["text"] for b in rendered if b.get("type") == "section")
        assert "Action items" in text and "Group A" not in text and "MoCap" not in text
        select_population(s, "T1", "C1", recruitment.id, row.id)
        rendered = dashboard_blocks([], "SlackAssist", d, all_groups)
        text = "\n".join(b["text"]["text"] for b in rendered if b.get("type") == "section")
        assert "Group A" in text and "Visit 5" in text and "Group B" not in text and "MoCap" not in text
        assert "20/40" in text
        select_section(s, "T1", "C1", processing.id)
        assert d.population is None
        rendered = dashboard_blocks([], "SlackAssist", d, all_groups)
        text = "\n".join(b["text"]["text"] for b in rendered if b.get("type") == "section")
        assert "MoCap" in text and "<@B>" in text and "<@A>" not in text and "Group A" not in text
        for group in all_groups:
            modal = row_modal("C1", group, group.rows[0])
            assert "PHI" in modal["blocks"][0]["text"]["text"]
            keys = [b.get("block_id") for b in modal["blocks"]]
            if group.kind == "recruitment":
                assert {"population", "visit", "current", "target"}.issubset(keys)
                assert "assignees" not in keys
            else:
                assert {"title", "assignees", "complete"}.issubset(keys)
                assert "population" not in keys and "target" not in keys
            for block in Block.parse_all(modal["blocks"]):
                block.to_dict()


def test_typed_editor_forms_and_change_project_through_socket_mode(db, config, monkeypatch):
    updated = []
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_update", lambda self, **kw: updated.append(kw["view"]) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *a, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["LEAD", "A", "B", "BOT"]}
    )
    app = build_bolt(config, db)

    def dispatch(payload):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="typed",
                payload={
                    "team": {"id": "T1"},
                    "user": {"id": "LEAD"},
                    "trigger_id": "trigger",
                    **payload,
                },
            ),
        )

    def submit(modal, fields, view_id):
        return dispatch(
            {
                "type": "view_submission",
                "view": {
                    **modal,
                    "id": view_id,
                    "state": {"values": {k: {"value": v} for k, v in fields.items()}},
                },
            }
        )

    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
    groups = {}
    for kind in ["recruitment", "collection", "processing"]:
        response = submit(
            section_modal("C1"),
            {"kind": {"selected_option": {"value": kind}}, "title": {"value": None}},
            "section-" + kind,
        )
        assert response.status == 200 and json.loads(response.body)["response_action"] == "update"
        with db() as s:
            group = next(g for g in sections(s, "T1", "C1") if g.kind == kind)
            groups[kind] = group.id
            form = row_modal("C1", group)
        fields = (
            {
                "population": {"value": "Group A"},
                "visit": {"value": "Visit 1"},
                "current": {"value": "3"},
                "target": {"value": "20"},
            }
            if kind == "recruitment"
            else {
                "title": {"value": "MoCap"},
                "assignees": {"selected_users": ["A", "B"]},
                "complete": {"selected_options": []},
            }
        )
        response = submit(form, fields, "row-" + kind)
        assert response.status == 200 and json.loads(response.body)["view"]["callback_id"] == "project_editor"
        with db() as s:
            row = get_section(s, "T1", "C1", group.id).rows[0]
            if kind == "recruitment":
                assert row.population == "Group A" and row.visit == "Visit 1" and row.current == 3
            else:
                assert json.loads(row.assignees) == ["A", "B"]
    with db() as s:
        editor = editor_modal("C1", sections(s, "T1", "C1"))
    for action in [
        {"action_id": "project_editor_select", "selected_option": {"value": "C1:" + groups["processing"]}},
        {"action_id": "project_editor_next", "value": "C1:" + groups["processing"] + ":1"},
        {"action_id": "project_editor_previous", "value": "C1:" + groups["processing"] + ":0"},
        {"action_id": "project_editor_change", "value": "C1"},
    ]:
        response = dispatch(
            {"type": "block_actions", "view": {**editor, "id": "EDITOR", "hash": "hash"}, "actions": [action]}
        )
        assert response.status == 200
    assert updated[-1]["callback_id"] == "project_editor_choose"
    assert "errors" not in submit(form, fields, "after-change").body
    response = dispatch(
        {
            "type": "block_actions",
            "view": {**editor, "id": "EDITOR", "hash": "hash"},
            "actions": [{"action_id": "project_add_row", "value": "C1:" + groups["processing"]}],
        }
    )
    assert response.status == 200 and updated[-1]["callback_id"] == "project_row_save"
    with db() as s:
        assert s.get(Dashboard, ("T1", "C1")).section_id is None
