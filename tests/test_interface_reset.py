import json
import time

from slack_sdk.errors import SlackApiError
from slack_sdk.web.slack_response import SlackResponse
from sqlalchemy import select
from test_dm_hub import client, drain
from test_service import data

from tinylabrat.branding import UI_BUILD
from tinylabrat.models import Dashboard, Job, Task, TaskMember, UserHub
from tinylabrat.projects import save_section
from tinylabrat.service import change_status, clear_completed, create_task, enable_dashboard, reset_interfaces


def prepare(s):
    task = create_task(s, "T1", "LEAD", data(assignee_ids=["A"]), "open")
    change_status(s, "T1", "A", task.id, "in_progress", "start")
    done = create_task(s, "T1", "LEAD", data(assignee_ids=["A"]), "done")
    change_status(s, "T1", "A", done.id, "completed", "finish")
    clear_completed(s, "T1", "A")
    enable_dashboard(s, "T1", "LEAD", "C1")
    group = save_section(s, "T1", "LEAD", "C1", "Notes", "notes", note="Saved project notes")
    dashboard = s.get(Dashboard, ("T1", "C1"))
    dashboard.section_id, dashboard.section_page = group.id, 3
    dashboard.message_ts, dashboard.refreshed_at, dashboard.pinned = "saved-pin", time.time(), True
    for hub in s.scalars(select(UserHub).where(UserHub.team_id == "T1")):
        hub.mode, hub.page, hub.banner, hub.notification_mode = "delegated", 2, "Old banner", "off"
        hub.channel_id, hub.message_ts = "D-" + hub.user_id, "saved-" + hub.user_id
        hub.created_at, hub.welcomed_at, hub.last_digest_at = time.time(), 123, 456
    # A Home-only user must not receive a welcome just because the UI resets.
    s.add(UserHub(team_id="T1", user_id="HOMEONLY", home_enabled=True))
    s.add(UserHub(team_id="T2", user_id="A", mode="completed", page=4, banner="Other team"))
    s.flush()
    for job in s.scalars(select(Job)):
        job.done = True
        if job.kind == "hub_refresh":
            job.attempts, job.last_error, job.run_at = 20, "old_failure", time.time() + 86400
    return task.id, done.id, group


def test_reset_defaults_and_requeues_existing_views_without_changing_tasks_or_preferences(db):
    with db.begin() as s:
        task_id, done_id, group = prepare(s)
        schedule = [(j.id, j.run_at, j.done) for j in s.scalars(select(Job).where(Job.kind == "reminder"))]
        assert reset_interfaces(s, "T1") == (3, 1)
        ids = set(s.scalars(select(Job.id)))
        assert reset_interfaces(s, "T1") == (3, 1)
        assert set(s.scalars(select(Job.id))) == ids
        for hub in s.scalars(select(UserHub).where(UserHub.team_id == "T1")):
            assert (hub.mode, hub.page, hub.banner, hub.home_enabled) == ("active", 0, "", True)
        a = s.get(UserHub, ("T1", "A"))
        assert (a.message_ts, a.notification_mode, a.welcomed_at, a.last_digest_at) == (
            "saved-A",
            "off",
            123,
            456,
        )
        other = s.get(UserHub, ("T2", "A"))
        assert (other.mode, other.page, other.banner) == ("completed", 4, "Other team")
        assert s.get(Task, task_id).status == "in_progress"
        assert s.get(Task, done_id).status == "completed"
        assert s.get(TaskMember, ("T1", done_id, "A")).hidden
        assert group.note == "Saved project notes"
        dashboard = s.get(Dashboard, ("T1", "C1"))
        assert (dashboard.section_id, dashboard.section_page, dashboard.population, dashboard.message_ts) == (
            None,
            0,
            None,
            "saved-pin",
        )
        assert [
            (j.id, j.run_at, j.done) for j in s.scalars(select(Job).where(Job.kind == "reminder"))
        ] == schedule
        job = s.scalar(select(Job).where(Job.team_id == "T1", Job.key == "hub-refresh:A"))
        assert not job.done and job.attempts == 0 and job.last_error is None
        assert json.loads(job.payload)["reset"]


def test_reset_publishes_home_before_first_open_and_updates_the_same_dm_and_pin(db):
    c = client()
    with db.begin() as s:
        prepare(s)
        reset_interfaces(s, "T1")
    drain(db, c)
    assert {call.kwargs["user_id"] for call in c.views_publish.call_args_list} == {"A", "LEAD", "HOMEONLY"}
    assert any(UI_BUILD in json.dumps(call.kwargs) for call in c.views_publish.call_args_list)
    c.chat_postMessage.assert_not_called()
    c.chat_delete.assert_not_called()
    dm_updates = [call.kwargs for call in c.chat_update.call_args_list if call.kwargs["text"] == "Task Hub"]
    assert {call["ts"] for call in dm_updates} == {"saved-A", "saved-LEAD"}
    assert all(call["metadata"] == {} for call in dm_updates)
    assert any(call.kwargs["ts"] == "saved-pin" for call in c.chat_update.call_args_list)
    with db() as s:
        job = s.scalar(select(Job).where(Job.team_id == "T1", Job.key == "hub-refresh:A"))
        assert "reset" not in json.loads(job.payload)


def test_disabled_home_gives_one_actionable_notice_and_keeps_dm_refresh_working(db, caplog):
    c = client()
    c.views_publish.side_effect = SlackApiError(
        "not enabled",
        SlackResponse(
            client=None,
            http_verb="POST",
            api_url="",
            req_args={},
            data={"ok": False, "error": "not_enabled"},
            headers={},
            status_code=200,
        ),
    )
    with db.begin() as s:
        prepare(s)
        reset_interfaces(s, "T1")
    drain(db, c)
    assert c.views_publish.call_count == 1
    assert caplog.text.count("Home tab is disabled") == 1
    assert "Home Tab: ON" in caplog.text
    c.chat_postMessage.assert_not_called()
    assert any(call.kwargs["ts"] == "saved-A" for call in c.chat_update.call_args_list)
    with db() as s:
        assert not any(h.home_enabled for h in s.scalars(select(UserHub).where(UserHub.team_id == "T1")))
