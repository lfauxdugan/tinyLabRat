import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import select
from test_service import data
from test_worker import fake_client

from tinylabrat.blocks import assignment_modal, dashboard_blocks, task_blocks
from tinylabrat.models import Dashboard, HubNotice, Job, UserHub
from tinylabrat.service import DEFAULT_REMINDERS, Denied, change_status, create_task, enable_dashboard, tasks
from tinylabrat.slack import everyone_in_channel
from tinylabrat.worker import tick

CONFIG = SimpleNamespace(product_name="SlackAssist")


def drain(db, client, limit=30):
    for _ in range(limit):
        if not tick(db, CONFIG, lambda *args: client):
            break


def test_group_progress_is_individual_and_completion_waits_for_everyone(db):
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B", "A"]), "group")
        assert len(t.members) == 2
        change_status(s, "T1", "A", t.id, "completed", "a1")
        assert t.status == "in_progress"
        assert any(not j.done for j in s.scalars(select(Job).where(Job.kind == "reminder")))
        assert not any(
            e["action_id"].startswith("status_")
            for b in task_blocks(t, "A")
            if b["type"] == "actions"
            for e in b["elements"]
        )
        assert any(b["type"] == "actions" for b in task_blocks(t, "B"))
        change_status(s, "T1", "B", t.id, "blocked", "b1")
        assert t.status == "blocked"
        change_status(s, "T1", "B", t.id, "completed", "b2")
        assert t.status == "completed"
        assert all(j.done for j in s.scalars(select(Job).where(Job.kind == "reminder")))
        change_status(s, "T1", "B", t.id, "completed", "b3")
        assert (
            s.get(UserHub, ("T1", "A")).banner
            == "Your part is complete. The action item remains open for other assignees."
        )
        assert s.get(UserHub, ("T1", "B")).banner == "Action item complete. Nice work!"
        assert not list(s.scalars(select(Job).where(Job.kind == "encouragement")))
        assert len(tasks(s, "T1", user="B")) == 1
        with pytest.raises(Denied):
            change_status(s, "T2", "A", t.id, "completed", "other")


def test_default_reminders_and_all_toggles_checked(db):
    modal = assignment_modal("C1", advanced=True)
    element = next(b["element"] for b in modal["blocks"] if b.get("block_id") == "reminders")
    assert {o["value"] for o in element["options"]} == set(DEFAULT_REMINDERS)
    assert element["initial_options"] == element["options"]
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(due_at=time.time() + 30 * 86400), "v")
        reminders = list(s.scalars(select(Job).where(Job.kind == "reminder", Job.task_id == t.id)))
        assert {json.loads(j.payload)["label"] for j in reminders} == {"weekly", "48h", "24h", "daily"}
        assert all(json.loads(j.payload)["creator"] for j in reminders)
        assert (
            next(j for j in reminders if json.loads(j.payload)["label"] == "48h").run_at == t.due_at - 172800
        )


def test_task_card_has_clear_labels_and_private_personal_status(db):
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(priority="high"), "v")
        blocks = task_blocks(t, "MEMBER")
        text = "\n".join(
            obj["text"] for b in blocks if b["type"] == "section" for obj in [b["text"], *b.get("fields", [])]
        )
        for label in ["*Action item:*", "*Assignee(s):*", "*Status:*", "*Priority:*", "*Due:*", "*Notes:*"]:
            assert label in text
        assert "🔴 High" in text
        assert "{date_short_pretty} at {time}" in text


def test_private_delivery_never_posts_details_publicly_and_retries_update_dm(db):
    c = fake_client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=[]), "v")
        task_id = t.id
    drain(db, c)
    assert c.chat_postMessage.call_count == 3  # A, B and creator each receive their hub once.
    assert all(call.kwargs["channel"] == "D1" for call in c.chat_postMessage.call_args_list)
    c.chat_postEphemeral.assert_not_called()
    with db.begin() as s:
        change_status(s, "T1", "A", task_id, "in_progress", "a")
    drain(db, c)
    assert c.chat_postMessage.call_count == 3
    assert c.chat_update.call_count >= 2


def test_completed_assignee_is_not_reminded_while_teammate_is(db):
    c = fake_client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=["daily"]), "v")
        change_status(s, "T1", "A", t.id, "completed", "a")
        for j in s.scalars(select(Job)):
            if j.kind == "reminder":
                j.run_at = time.time() - 1
            else:
                j.done = True
    assert tick(db, CONFIG, lambda *args: c)
    c.conversations_open.assert_not_called()
    with db() as s:
        assert {n.user_id for n in s.scalars(select(HubNotice))} == {"B"}
        reminder = s.scalar(select(Job).where(Job.kind == "reminder"))
        assert not reminder.done and reminder.run_at > time.time() + 86300


def test_weekly_reminders_stop_before_final_week(db):
    c = fake_client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(due_at=time.time() + 30 * 86400, reminders=["weekly"]), "v")
        task_id = t.id
        for j in s.scalars(select(Job)):
            if j.kind == "reminder":
                j.run_at = time.time() - 1
            else:
                j.done = True
    tick(db, CONFIG, lambda *args: c)
    with db.begin() as s:
        job = s.scalar(select(Job).where(Job.kind == "reminder"))
        assert not job.done and job.run_at > time.time() + 6 * 86400
        tasks(s, "T1")[0].due_at = time.time() + 8 * 86400
        job.run_at = time.time() - 1
    tick(db, CONFIG, lambda *args: c)
    with db() as s:
        assert s.scalar(select(Job).where(Job.task_id == task_id, Job.kind == "reminder")).done


def test_dashboard_no_longer_reposts_at_89_days_and_keeps_only_five_completed(db):
    c = fake_client()
    with db.begin() as s:
        for i in range(9):
            t = create_task(s, "T1", "LEAD", data(title=f"Done {i}", reminders=[]), f"v{i}")
            change_status(s, "T1", "MEMBER", t.id, "completed", f"a{i}")
            t.completed_at = time.time() + i
        text = next(
            b["text"]["text"]
            for b in dashboard_blocks(tasks(s, "T1"), "Lab")
            if b.get("type") == "section" and "Recently completed" in b["text"]["text"]
        )
        assert text.count("• ") == 5
        assert "Done 8" in text and "Done 0" not in text
        for j in s.scalars(select(Job)):
            j.done = True
        enable_dashboard(s, "T1", "LEAD", "C1")
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts, d.refreshed_at = "old", time.time() - 89 * 86400 - 1
    tick(db, CONFIG, lambda *args: c)
    c.pins_remove.assert_not_called()
    c.pins_add.assert_not_called()
    c.chat_postMessage.assert_not_called()


def test_everyone_snapshot_excludes_bots_and_deactivated_accounts():
    c = Mock()
    c.conversations_info.return_value = {"channel": {"is_member": True}}
    c.conversations_members.return_value = {"members": ["A", "B", "BOT", "OTHERBOT", "OLD"]}
    c.users_info.side_effect = lambda user: {"user": {"is_bot": user == "OTHERBOT", "deleted": user == "OLD"}}
    assert everyone_in_channel(c, "C1", "A", "BOT") == ["A", "B"]


def test_everyone_request_expands_durably_in_worker(db):
    from tinylabrat.service import enqueue

    c = fake_client()
    c.conversations_info.return_value = {"channel": {"is_member": True}}
    c.conversations_members.return_value = {"members": ["LEAD", "A", "BOT"]}
    c.users_info.return_value = {"user": {"is_bot": False}}
    with db.begin() as s:
        enqueue(
            s,
            "T1",
            "expand:view",
            "everyone_request",
            payload={"data": data(assignee_ids=[], reminders=[]), "creator": "LEAD", "request": "view"},
        )
    drain(db, c)
    with db() as s:
        t = tasks(s, "T1")[0]
        assert {m.user_id for m in t.members} == {"LEAD", "A"}
        assert len(tasks(s, "T2")) == 0


def test_old_public_detail_card_is_removed_and_replaced_privately(db):
    c = fake_client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(reminders=[]), "v")
        t.message_ts = "old-public"
    drain(db, c)
    c.chat_delete.assert_called_once_with(channel="C1", ts="old-public")
    assert all(call.kwargs["channel"] == "D1" for call in c.chat_postMessage.call_args_list)


def test_reminder_replay_coalesces_one_notice_per_person_and_task(db):
    c = fake_client()
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=["24h"]), "v")
        for job in s.scalars(select(Job)):
            if job.kind == "reminder":
                job.run_at = time.time() - 1
            else:
                job.done = True
    tick(db, CONFIG, lambda *args: c)
    with db.begin() as s:
        job = s.scalar(select(Job).where(Job.kind == "reminder"))
        assert {n.user_id for n in s.scalars(select(HubNotice))} == {"A", "B"}
        job.done, job.run_at = False, time.time() - 1
        for other in s.scalars(select(Job).where(Job.kind == "hub_refresh")):
            other.done = True
    tick(db, CONFIG, lambda *args: c)
    with db() as s:
        assert len(list(s.scalars(select(HubNotice)))) == 2
    c.chat_postMessage.assert_not_called()
