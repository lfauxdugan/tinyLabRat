import json
import time

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.errors import SlackApiError
from slack_sdk.socket_mode.request import SocketModeRequest
from slack_sdk.web.slack_response import SlackResponse
from sqlalchemy import select
from test_dm_hub import client, drain
from test_home import validate_view
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import channel_shortcut_blocks, channel_shortcut_modal
from tinylabrat.home import home_state, home_url
from tinylabrat.models import Dashboard, Job, Task, UserHub, Workspace
from tinylabrat.projects import save_section, sections
from tinylabrat.service import (
    Denied,
    create_task,
    enable_dashboard,
    open_project_home,
    refresh_dashboard,
    reset_interfaces,
    set_channel_shortcut,
)


def missing():
    return SlackApiError(
        "missing",
        SlackResponse(
            client=None,
            http_verb="POST",
            api_url="",
            req_args={},
            data={"ok": False, "error": "message_not_found"},
            headers={},
            status_code=200,
        ),
    )


def test_home_project_and_task_edits_never_post_or_pin_channel_messages(db):
    c = client()
    with db.begin() as s:
        open_project_home(s, "T1", "A", "C1")
        create_task(s, "T1", "B", data(assignee_ids=["A"], reminders=[]), "new")
        save_section(s, "T1", "A", "C1", "Notes", "note", note="Collection plan")
    drain(db, c)
    c.pins_add.assert_not_called()
    assert all(call.kwargs["channel"].startswith("D-") for call in c.chat_postMessage.call_args_list)
    with db() as s:
        assert home_state(s.get(UserHub, ("T1", "A")))["channel"] == "C1"
        assert not s.get(Dashboard, ("T1", "C1")).shortcut_enabled
        assert not list(s.scalars(select(Job).where(Job.kind == "dashboard")))
    assert c.views_publish.called


def test_restart_retires_legacy_dashboard_once_without_new_posts_or_data_deletion(db):
    c = client()
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts, d.pinned = "old-dashboard", True
        save_section(s, "T1", "A", "C1", "Notes", "note", note="Keep the project")
        reset_interfaces(s, "T1")
    drain(db, c)
    c.pins_remove.assert_called_once_with(channel="C1", timestamp="old-dashboard")
    c.chat_update.assert_called_once_with(
        channel="C1",
        ts="old-dashboard",
        text="Project Dashboard has moved to tinyLabRat → Home.",
        blocks=[],
    )
    c.chat_postMessage.assert_not_called()
    c.chat_delete.assert_not_called()
    with db.begin() as s:
        d = s.get(Dashboard, ("T1", "C1"))
        assert d.message_kind == "retired" and not d.pinned
        assert sections(s, "T1", "C1")[0].note == "Keep the project"
        reset_interfaces(s, "T1")
        refresh_dashboard(s, "T1", "C1")
    drain(db, c)
    assert c.chat_update.call_count == 1
    c.pins_add.assert_not_called()


def test_optional_shortcut_is_one_link_and_is_not_refreshed_or_rotated(db):
    c = client()
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        s.get(Workspace, "T1").app_id = "AAPP001"
        set_channel_shortcut(s, "T1", "C1", True)
    drain(db, c)
    assert c.chat_postMessage.call_count == 1
    posted = c.chat_postMessage.call_args.kwargs
    assert posted["channel"] == "C1" and len(posted["blocks"]) == 1
    assert posted["blocks"][0]["accessory"]["url"] == home_url("T1", "AAPP001")
    assert "Completed" not in json.dumps(posted["blocks"])
    with db.begin() as s:
        d = s.get(Dashboard, ("T1", "C1"))
        d.refreshed_at = time.time() - 100 * 86400
        create_task(s, "T1", "A", data(assignee_ids=["A"], reminders=[]), "later")
        reset_interfaces(s, "T1")
    drain(db, c)
    channel_posts = [call for call in c.chat_postMessage.call_args_list if call.kwargs["channel"] == "C1"]
    assert len(channel_posts) == 1
    assert not [call for call in c.chat_update.call_args_list if call.kwargs["channel"] == "C1"]
    assert c.pins_add.call_count == 1
    with db() as s:
        job = s.scalar(select(Job).where(Job.kind == "dashboard"))
        assert job.done and s.get(Dashboard, ("T1", "C1")).shortcut_enabled
        assert list(s.scalars(select(Task)))


def test_disabling_pending_shortcut_wins_and_existing_post_can_be_reused(db):
    c = client()
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        s.get(Workspace, "T1").app_id = "AAPP001"
        set_channel_shortcut(s, "T1", "C1", True)
        set_channel_shortcut(s, "T1", "C1", False)
    drain(db, c)
    c.chat_postMessage.assert_not_called()
    with db.begin() as s:
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts, d.message_kind, d.pinned = "saved-shortcut", "shortcut", True
        set_channel_shortcut(s, "T1", "C1", False)
    drain(db, c)
    c.pins_remove.assert_called_once_with(channel="C1", timestamp="saved-shortcut")
    with db.begin() as s:
        set_channel_shortcut(s, "T1", "C1", True)
    drain(db, c)
    c.chat_postMessage.assert_not_called()
    c.pins_add.assert_called_once_with(channel="C1", timestamp="saved-shortcut")


def test_expired_legacy_message_is_not_recreated_and_unknown_app_cannot_pin(db):
    c = client()
    c.chat_update.side_effect = missing()
    c.pins_remove.side_effect = missing()
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts = "expired"
        with pytest.raises(Denied):
            set_channel_shortcut(s, "T1", "C1", True)
        reset_interfaces(s, "T1")
    drain(db, c)
    c.chat_postMessage.assert_not_called()
    c.pins_add.assert_not_called()
    with db() as s:
        d = s.get(Dashboard, ("T1", "C1"))
        assert d.message_ts is None and d.message_kind == "retired"
        assert not d.shortcut_enabled


def test_shortcut_editor_checks_live_membership_and_retains_tenant_isolation(db, config, monkeypatch):
    c = client()
    for method in ["conversations_info", "conversations_members", "views_update"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        for team in ["T1", "T2"]:
            enable_dashboard(s, team, "A", "C1")
            s.get(Workspace, team).app_id = "AAPP001"
    app = build_bolt(config, db)
    opened = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="edit",
            payload={
                "type": "block_actions",
                "team": {"id": "T1"},
                "user": {"id": "A"},
                "trigger_id": "trigger",
                "view": {"type": "modal", "id": "EDITOR", "hash": "hash", "callback_id": "project_editor"},
                "actions": [{"action_id": "project_shortcut", "value": "C1"}],
            },
        ),
    )
    assert opened.status == 200
    modal = c.views_update.call_args.kwargs["view"]
    validate_view(modal)
    assert modal["callback_id"] == "channel_shortcut"
    checkbox = modal["blocks"][1]["element"]
    assert "initial_options" not in checkbox

    def submit(user, selected):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="save",
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "view": {
                        **modal,
                        "id": "PREFS",
                        "state": {"values": {"shortcut": {"value": {"selected_options": selected}}}},
                    },
                },
            ),
        )

    assert submit("A", checkbox["options"]).status == 200
    drain(db, c)
    with db() as s:
        assert s.get(Dashboard, ("T1", "C1")).shortcut_enabled
        assert not s.get(Dashboard, ("T2", "C1")).shortcut_enabled
    rejected = submit("OUTSIDER", [])
    assert rejected.status == 200 and "errors" in rejected.body
    with db() as s:
        assert s.get(Dashboard, ("T1", "C1")).shortcut_enabled
    validate_view(channel_shortcut_modal("C1", True))
    validate_view({"blocks": channel_shortcut_blocks("T1", "C1", "AAPP001")})


def test_section_shortcut_selects_home_project_without_an_extra_modal(db, config, monkeypatch):
    c = client()
    for method in ["conversations_info", "conversations_members", "views_open"]:
        monkeypatch.setattr(
            "slack_sdk.WebClient." + method, lambda self, _method=method, **kw: getattr(c, _method)(**kw)
        )
    with db.begin() as s:
        enable_dashboard(s, "T1", "A", "C1")
        s.get(Workspace, "T1").app_id = "AAPP001"
    app = build_bolt(config, db)
    response = run_bolt_app(
        app,
        SocketModeRequest(
            type="interactive",
            envelope_id="link",
            payload={
                "type": "block_actions",
                "team": {"id": "T1"},
                "user": {"id": "A"},
                "trigger_id": "trigger",
                "message": {"blocks": channel_shortcut_blocks("T1", "C1", "AAPP001")},
                "actions": [{"action_id": "open_home_project", "value": "C1"}],
            },
        ),
    )
    assert response.status == 200
    c.views_open.assert_not_called()
    with db() as s:
        state = home_state(s.get(UserHub, ("T1", "A")))
        assert state["view"] == "project" and state["channel"] == "C1"
    drain(db, c)
    c.views_publish.assert_called()
    c.chat_postMessage.assert_not_called()
