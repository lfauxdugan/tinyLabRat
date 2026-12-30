import html
import json

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.models.blocks import Block
from slack_sdk.socket_mode.request import SocketModeRequest
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import dashboard_blocks
from tinylabrat.models import Dashboard
from tinylabrat.project_blocks import editor_modal, note_blocks, section_modal
from tinylabrat.projects import (
    NOTE_LIMIT,
    SectionTextError,
    get_section,
    save_row,
    save_section,
    sections,
    select_section,
)
from tinylabrat.service import Denied, create_task, enable_dashboard, tasks


def test_freeform_default_editing_permissions_and_independence(db):
    text = "*Data processing*\n\n• MoCap — Casey and Riley\n• Check files & update notes\n\n_Next meeting:_ Friday"
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        t = create_task(s, "T1", "LEAD", data(reminders=[]), "task")
        task_before = t.title, t.status, t.due_at
        group = save_section(s, "T1", "LEAD", "C1", "Lab sticky note", "note", note=text)
        assert group.kind == "freeform" and group.note == text and not group.rows
        d = s.get(Dashboard, ("T1", "C1"))
        assert d.section_id is None
        for team, user, channel in [("T2", "LEAD", "C1"), ("T1", "LEAD", "C2")]:
            with pytest.raises(Denied):
                save_section(s, team, user, channel, "Attempted edit", "denied", group.id, note="Wrong")
        assert group.note == text
        with pytest.raises(SectionTextError):
            save_section(
                s, "T1", "LEAD", "C1", group.title, "too-long", group.id, note="x" * (NOTE_LIMIT + 1)
            )
        with pytest.raises(Denied):
            save_row(s, "T1", "LEAD", "C1", group.id, {}, "structured")
        save_section(s, "T1", "LEAD", "C1", "Renamed sticky note", "rename", group.id)
        assert group.note == text  # Older forms that omit text must not erase it.
        select_section(s, "T1", "C1", group.id)
        rendered = dashboard_blocks(tasks(s, "T1"), "tinyLabRat", d, sections(s, "T1", "C1"))
        assert "Data processing" in json.dumps(rendered)
        assert "0/0" not in json.dumps(rendered) and "Not complete" not in json.dumps(rendered)
        editor = editor_modal("C1", [group])
        actions = [
            e["action_id"] for b in editor["blocks"] for e in b.get("elements", []) if "action_id" in e
        ]
        assert "project_edit_section" in actions and "project_add_row" not in actions
        save_section(s, "T1", "LEAD", "C1", group.title, "update", group.id, note="Changed")
        save_section(s, "T1", "LEAD", "C1", group.title, "update", group.id, note="Duplicate delivery")
        assert group.note == "Changed"
        save_section(s, "T1", "LEAD", "C1", group.title, "clear", group.id, note="")
        assert group.note == ""
        assert (t.title, t.status, t.due_at) == task_before
    with db() as s:
        assert sections(s, "T1", "C1")[0].kind == "freeform"


def test_freeform_creation_options_and_slack_text_limits():
    modal = section_modal("C1")
    inputs = {b["block_id"]: b for b in modal["blocks"] if b.get("type") == "input"}
    picker = inputs["kind"]["element"]
    assert picker["initial_option"]["value"] == "freeform"
    assert [(o["value"], o["text"]["text"]) for o in picker["options"]] == [
        ("freeform", "Freeform"),
        ("recruitment", "Recruitment"),
        ("collection", "Data Collection Roles (beta)"),
    ]
    assert inputs["note"]["element"]["multiline"] and inputs["note"]["element"]["max_length"] == NOTE_LIMIT
    assert not {"current", "target", "assignees"}.intersection(inputs)
    for raw in [
        "<&>" * 1000,
        "*My plan*\n• First step\n• Another step\n<!channel> <@USER> & details",
        "😀" * 3000,
    ]:
        rendered = note_blocks(raw)
        assert len(rendered) <= 6
        assert html.unescape("".join(b["text"]["text"] for b in rendered)) == raw
        assert all(len(b["text"]["text"]) <= 3000 and b["text"]["verbatim"] for b in rendered)
        assert "<!channel>" not in json.dumps(rendered) and "<@USER>" not in json.dumps(rendered)
        for block in Block.parse_all(rendered):
            block.to_dict()
    for block in Block.parse_all(modal["blocks"]):
        block.to_dict()
    assert "Nothing written" in json.dumps(note_blocks(""))


def test_beta_and_existing_structured_sections_keep_their_entries(db):
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        groups = []
        for kind in ["recruitment", "collection", "processing", "general"]:
            group = save_section(s, "T1", "LEAD", "C1", kind.title(), kind, kind=kind)
            values = {
                "population": "Group B",
                "visit": "Visit 1",
                "title": "MoCap",
                "assignees": ["A"],
                "current": "1",
                "target": "2",
            }
            save_row(s, "T1", "LEAD", "C1", group.id, values, "row-" + kind)
            save_section(
                s, "T1", "LEAD", "C1", group.title, "edit-" + kind, group.id, note="Section overview"
            )
            assert group.kind == kind and len(group.rows) == 1
            groups.append(group)
        d = s.get(Dashboard, ("T1", "C1"))
        for group in groups:
            select_section(s, "T1", "C1", group.id)
            rendered = dashboard_blocks([], "tinyLabRat", d, groups)
            body = [b["text"]["text"] for b in rendered if b.get("type") == "section"]
            assert any("Section overview" in t for t in body)
            assert any("beta" in t for t in body) == (group.kind == "collection")
            for block in Block.parse_all(rendered):
                block.to_dict()


def test_freeform_modal_creation_and_edit_round_trip(db, config, monkeypatch):
    opened = []
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_update", lambda self, **kw: opened.append(kw["view"]) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *a, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["LEAD", "A", "BOT"]}
    )
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
    app = build_bolt(config, db)

    def send(payload, user="LEAD"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="note",
                payload={
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "trigger_id": "trigger",
                    **payload,
                },
            ),
        )

    def submit(modal, text, view_id, user="LEAD"):
        return send(
            {
                "type": "view_submission",
                "view": {
                    **modal,
                    "id": view_id,
                    "state": {
                        "values": {
                            "kind": {"value": {"selected_option": {"value": "freeform"}}},
                            "title": {"value": {"value": "Project notes"}},
                            "note": {"value": {"value": text}},
                        }
                    },
                },
            },
            user,
        )

    result = submit(section_modal("C1"), "*Plan*\n• Get ready\n• Collect data", "CREATE")
    assert result.status == 200
    editor = json.loads(result.body)["view"]
    assert editor["callback_id"] == "project_editor" and "Get ready" in json.dumps(editor)
    with db() as s:
        group = sections(s, "T1", "C1")[0]
        group_id = group.id
    result = send(
        {
            "type": "block_actions",
            "view": {**editor, "id": "EDITOR", "hash": "hash"},
            "actions": [{"action_id": "project_edit_section", "value": "C1:" + group_id}],
        }
    )
    assert result.status == 200
    edit = opened[-1]
    assert next(
        b["element"]["initial_value"] for b in edit["blocks"] if b.get("block_id") == "note"
    ).startswith("*Plan*")
    assert "errors" in submit(edit, "Not allowed", "DENIED", "OUTSIDER").body
    oversized = json.loads(submit(edit, "x" * (NOTE_LIMIT + 1), "OVERSIZED").body)
    assert "note" in oversized["errors"]
    assert submit(edit, "Edited\n\nKeep our own structure.", "EDIT", "A").status == 200
    with db() as s:
        assert get_section(s, "T1", "C1", group_id).note == "Edited\n\nKeep our own structure."
        assert s.get(Dashboard, ("T1", "C1")).section_id is None
