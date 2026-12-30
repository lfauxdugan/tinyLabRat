import json
import time
from types import SimpleNamespace
from unittest.mock import Mock

from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.errors import SlackApiError
from slack_sdk.socket_mode.request import SocketModeRequest
from slack_sdk.web.slack_response import SlackResponse
from sqlalchemy import select
from test_service import data

from tinylabrat.app import build_bolt
from tinylabrat.blocks import hub_blocks
from tinylabrat.models import HubNotice, Job, TaskMember, UserHub
from tinylabrat.service import change_status, create_task, personal_tasks, queue_hub
from tinylabrat.worker import tick

CONFIG = SimpleNamespace(product_name="SlackAssist")


def client():
    c = Mock()
    c.conversations_open.side_effect = lambda users: {"channel": {"id": "D-" + users}}
    counter = iter(range(1, 1000))
    c.chat_postMessage.side_effect = lambda **kw: {"ts": str(next(counter)) + ".000001"}
    c.chat_getPermalink.side_effect = lambda **kw: {
        "permalink": "https://example.slack.com/archives/" + kw["channel"] + "/p1"
    }
    c.conversations_info.return_value = {"channel": {"is_member": True}}
    c.conversations_members.return_value = {"members": ["A", "B", "BOT", "OTHERBOT"]}
    c.users_info.side_effect = lambda user: {"user": {"is_bot": user == "OTHERBOT"}}
    return c


def drain(db, c):
    for _ in range(50):
        if not tick(db, CONFIG, lambda *args: c):
            break


def due_digest(db, user):
    with db.begin() as s:
        s.get(UserHub, ("T1", user)).last_digest_at = time.time() - 86401
        j = s.scalar(select(Job).where(Job.team_id == "T1", Job.key == "hub-digest:" + user))
        j.done, j.run_at = False, time.time() - 1


def test_one_welcome_per_person_across_channels_and_event_retries(db, config):
    c = client()
    app = build_bolt(config, db)

    def join(channel, event_id, user="BOT"):
        payload = {
            "type": "event_callback",
            "team_id": "T1",
            "event_id": event_id,
            "event": {
                "type": "member_joined_channel",
                "channel": channel,
                "channel_type": "G" if channel == "G1" else "C",
                "user": user,
            },
        }
        return run_bolt_app(app, SocketModeRequest(type="events_api", envelope_id=event_id, payload=payload))

    assert join("C1", "e1").status == 200
    assert join("C1", "e1").status == 200
    drain(db, c)
    assert c.chat_postMessage.call_count == 2
    assert join("C2", "e2").status == 200
    drain(db, c)
    assert c.chat_postMessage.call_count == 2
    assert {call.kwargs["channel"] for call in c.chat_postMessage.call_args_list} == {"D-A", "D-B"}
    c.conversations_members.return_value = {"members": ["A", "B", "NEW", "BOT"]}
    assert join("G1", "e3", "NEW").status == 200
    assert join("G1", "e3", "NEW").status == 200
    drain(db, c)
    assert c.chat_postMessage.call_count == 3
    welcome = c.chat_postMessage.call_args.kwargs
    assert welcome["channel"] == "D-NEW"
    controls = {e.get("action_id") for b in welcome["blocks"] for e in b.get("elements", [])}
    assert {"hub_assign", "hub_projects", "hub_dashboard"} <= controls
    assert join("C2", "e4", "NEW").status == 200
    drain(db, c)
    assert c.chat_postMessage.call_count == 3
    c.conversations_info.return_value = {"channel": {"is_member": False}}
    assert join("UNJOINED", "e5", "NEW").status == 200
    drain(db, c)
    assert c.chat_postMessage.call_count == 3
    c.chat_postEphemeral.assert_not_called()


def test_assignments_update_existing_hub_while_reminder_digest_is_throttled(db):
    c = client()
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(title="First", assignee_ids=["A"], reminders=[]), "v1")
    drain(db, c)
    initial_posts = c.chat_postMessage.call_count
    with db() as s:
        hub_ts = s.get(UserHub, ("T1", "A")).message_ts
    with db.begin() as s:
        for i in range(5):
            create_task(s, "T1", "LEAD", data(title=f"New {i}", assignee_ids=["A"], reminders=[]), f"new{i}")
    drain(db, c)
    assert c.chat_postMessage.call_count == initial_posts
    alerts = [
        call.kwargs
        for call in c.chat_update.call_args_list
        if call.kwargs.get("metadata", {}).get("event_type") == "notification"
    ]
    assert len(alerts) == 5 and all(alert["channel"] == "D-A" for alert in alerts)
    assert all(alert["ts"] == hub_ts for alert in alerts)
    with db.begin() as s:
        assert s.get(UserHub, ("T1", "A")).message_ts == hub_ts
        assert len(list(s.scalars(select(HubNotice).where(HubNotice.user_id == "A")))) == 5
        for t in personal_tasks(s, "T1", "A"):
            if t.title.startswith("New"):
                queue_hub(s, "T1", "A", t.id, "reminder")
    due_digest(db, "A")
    drain(db, c)
    assert c.chat_postMessage.call_count == initial_posts + 1
    assert "5 task update(s)" in c.chat_postMessage.call_args.kwargs["text"]
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "another")
        queue_hub(s, "T1", "A", t.id, "reminder")
        j = s.scalar(select(Job).where(Job.key == "hub-digest:A"))
        j.run_at = time.time() - 1  # Even an accidentally early job cannot send twice in 24 hours.
    drain(db, c)
    assert c.chat_postMessage.call_count == initial_posts + 1
    assert not any(call.kwargs["ts"] == hub_ts for call in c.chat_delete.call_args_list)


def test_completion_has_banner_and_no_message_or_stale_notification(db):
    c = client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "v")
        task_id = t.id
    drain(db, c)
    count = c.chat_postMessage.call_count
    with db.begin() as s:
        change_status(s, "T1", "A", task_id, "completed", "a")
        hub = s.get(UserHub, ("T1", "A"))
        assert hub.banner
        assert not list(s.scalars(select(HubNotice).where(HubNotice.user_id == "A")))
    drain(db, c)
    assert c.chat_postMessage.call_count == count


def test_reminders_off_updates_assignments_without_new_messages(db):
    c = client()
    with db.begin() as s:
        h = queue_hub(s, "T1", "A")
        h.notification_mode = "off"
    drain(db, c)
    before = sum(call.kwargs["channel"] == "D-A" for call in c.chat_postMessage.call_args_list)
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "v")
        queue_hub(s, "T1", "A", t.id, "reminder")
        assert s.get(HubNotice, ("T1", "A", "anything")) is None
        assert not list(s.scalars(select(HubNotice).where(HubNotice.user_id == "A")))
    drain(db, c)
    assert sum(call.kwargs["channel"] == "D-A" for call in c.chat_postMessage.call_args_list) == before
    assert any(
        call.kwargs.get("metadata", {}).get("event_type") == "notification"
        for call in c.chat_update.call_args_list
    )


def test_digest_excludes_completed_tasks_and_replaces_previous_short_notice(db):
    c = client()
    with db.begin() as s:
        queue_hub(s, "T1", "A")
    drain(db, c)
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "first")
        first = t.id
        queue_hub(s, "T1", "A", t.id, "reminder")
    due_digest(db, "A")
    drain(db, c)
    with db.begin() as s:
        old_digest = s.get(UserHub, ("T1", "A")).digest_ts
        change_status(s, "T1", "A", first, "completed", "done")
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "next")
        queue_hub(s, "T1", "A", t.id, "reminder")
    due_digest(db, "A")
    drain(db, c)
    digests = [
        call.kwargs["text"]
        for call in c.chat_postMessage.call_args_list
        if call.kwargs["text"].startswith("Your daily task digest:")
    ]
    assert len(digests) == 2 and all("1 task update(s)" in text for text in digests)
    c.chat_delete.assert_any_call(channel="D-A", ts=old_digest)


def test_assignment_retries_are_per_recipient_and_duplicate_submissions_do_not_renotify(db):
    c = client()
    with db.begin() as s:
        for user in ["A", "B", "LEAD"]:
            queue_hub(s, "T1", user)
    drain(db, c)
    accepted, b_attempts = [], []

    def send(**kw):
        if "metadata" in kw:
            if kw["channel"] == "D-B":
                b_attempts.append(kw["metadata"]["event_payload"]["source"]["ref_id"])
                if len(b_attempts) == 1:
                    raise SlackApiError(
                        "rate limited",
                        SlackResponse(
                            client=None,
                            http_verb="POST",
                            api_url="",
                            req_args={},
                            data={"ok": False, "error": "ratelimited"},
                            headers={"Retry-After": "120"},
                            status_code=429,
                        ),
                    )
            accepted.append(kw)
        return {"ok": True}

    c.chat_update.side_effect = send
    posts_before = c.chat_postMessage.call_count
    with db.begin() as s:
        t = create_task(
            s, "T1", "LEAD", data(title="Group assignment", assignee_ids=["A", "B"], reminders=[]), "new"
        )
        task_id = t.id
    drain(db, c)
    assert [kw["channel"] for kw in accepted] == ["D-A"]
    with db.begin() as s:
        failed = s.scalar(select(Job).where(Job.kind == "assignment_notice", Job.attempts == 1))
        assert not failed.done and failed.last_error == "ratelimited"
        failed.run_at = time.time() - 1
    drain(db, c)
    assert [kw["channel"] for kw in accepted] == ["D-A", "D-B"]
    assert len(set(b_attempts)) == 1
    with db.begin() as s:
        assert create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"]), "new").id == task_id
    drain(db, c)
    assert len(accepted) == 2
    assert c.chat_postMessage.call_count == posts_before
    assert all("Group assignment" not in json.dumps(kw["metadata"]) for kw in accepted)
    assert all(kw["metadata"]["event_payload"]["title"] == "New task in your Task Hub" for kw in accepted)


def test_assignment_activity_request_is_suppressed_if_completed_before_delivery(db):
    c = client()
    with db.begin() as s:
        queue_hub(s, "T1", "A")
    drain(db, c)
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "new")
        change_status(s, "T1", "A", t.id, "completed", "done")
    drain(db, c)
    assert not any("metadata" in call.kwargs for call in c.chat_update.call_args_list)


def test_hub_dropdown_details_are_private_and_tenant_scoped(db, config, monkeypatch):
    views = []
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *a, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["A", "BOT"]}
    )
    monkeypatch.setattr("slack_sdk.WebClient.views_open", lambda self, **kw: views.append(kw) or {"ok": True})
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "v")
        task_id = t.id
        other = create_task(s, "T2", "LEAD", data(assignee_ids=["A"], reminders=[]), "other")
        other_id = other.id
    app = build_bolt(config, db)

    def select_item(task_id, verb="details"):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id="x",
                payload={
                    "type": "block_actions",
                    "team": {"id": "T1"},
                    "user": {"id": "A"},
                    "trigger_id": "trigger",
                    "actions": [
                        {
                            "action_id": "hub_task",
                            "selected_option": {"value": verb + ":" + task_id},
                            "action_ts": "action",
                        }
                    ],
                },
            ),
        )

    assert select_item(task_id).status == 200
    assert views[-1]["view"]["callback_id"] == "hub_detail"
    count = len(views)
    assert select_item(other_id).status == 200
    assert len(views) == count + 1 and views[-1]["view"]["title"]["text"] == "Task unavailable"
    assert select_item(task_id, "completed").status == 200
    with db() as s:
        assert not personal_tasks(s, "T1", "A")


def test_hub_pagination_is_compact_and_each_task_has_dropdown(db):
    with db.begin() as s:
        for i in range(14):
            create_task(s, "T1", "LEAD", data(title=f"Task-{i}", assignee_ids=["A"], reminders=[]), f"v{i}")
        hub = s.get(UserHub, ("T1", "A"))
        hub.page = 0
        items = personal_tasks(s, "T1", "A")
        blocks = hub_blocks(items, "A", hub)
        assert len([b for b in blocks if b.get("accessory", {}).get("action_id") == "hub_task"]) == 8
        assert len(blocks) <= 50
        assert "Notes:" not in json.dumps(blocks)
        hub.page = 1
        blocks = hub_blocks(items, "A", hub)
        assert len([b for b in blocks if b.get("accessory", {}).get("action_id") == "hub_task"]) == 6


def test_all_assignment_and_notification_controls_work_from_hub(db, config, monkeypatch):
    opened, updated = [], []
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_open", lambda self, **kw: opened.append(kw) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.views_update", lambda self, **kw: updated.append(kw) or {"ok": True}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info", lambda *args, **kw: {"channel": {"is_member": True}}
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *args, **kw: {"members": ["LEAD", "A", "BOT"]}
    )
    app = build_bolt(config, db)

    def send(payload):
        return run_bolt_app(app, SocketModeRequest(type="interactive", envelope_id="test", payload=payload))

    body = {
        "type": "block_actions",
        "team": {"id": "T1"},
        "user": {"id": "LEAD"},
        "trigger_id": "trigger",
        "actions": [{"action_id": "hub_assign"}],
    }
    assert send(body).status == 200
    modal = opened[-1]["view"]
    assert any(b.get("block_id") == "project" for b in modal["blocks"])
    values = {
        "title": {"value": "Assigned from hub"},
        "description": {"value": "Notes"},
        "assignee": {"selected_users": ["A"]},
        "project": {"selected_conversation": "C1"},
        "due": {"selected_date_time": int(time.time() + 1000)},
        "priority": {"selected_option": {"value": "normal"}},
        "reminders": {"selected_options": []},
    }
    submission = {
        "type": "view_submission",
        "team": {"id": "T1"},
        "user": {"id": "LEAD"},
        "view": {**modal, "id": "ASSIGN1", "state": {"values": {k: {"value": v} for k, v in values.items()}}},
    }
    assert send(submission).status == 200
    with db() as s:
        assert personal_tasks(s, "T1", "A")[0].title == "Assigned from hub"
        task_id = personal_tasks(s, "T1", "A")[0].id
    settings = {
        "type": "view_submission",
        "team": {"id": "T1"},
        "user": {"id": "A"},
        "view": {
            "type": "modal",
            "callback_id": "hub_settings",
            "private_metadata": "LEAD",
            "state": {"values": {"notifications": {"value": {"selected_option": {"value": "off"}}}}},
        },
    }
    assert send(settings).status == 200
    with db() as s:
        assert s.get(UserHub, ("T1", "A")).notification_mode == "off"
        assert s.get(UserHub, ("T1", "LEAD")).notification_mode == "daily"
    complete = {
        "type": "block_actions",
        "team": {"id": "T1"},
        "user": {"id": "A"},
        "view": {
            "type": "modal",
            "callback_id": "hub_detail",
            "id": "DETAIL1",
            "hash": "hash",
            "private_metadata": task_id,
        },
        "actions": [{"action_id": "status_completed", "value": task_id, "action_ts": "finish"}],
    }
    assert send(complete).status == 200
    assert updated[-1]["view"]["callback_id"] == "hub_detail"
    assert "Completed" in json.dumps(updated[-1]["view"])


def test_legacy_dm_cleanup_only_touches_recorded_bot_cards(db):
    c = client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "v")
        t.members[0].dm_channel, t.members[0].dm_ts = "D-A", "old-card"
    drain(db, c)
    c.chat_delete.assert_called_once_with(channel="D-A", ts="old-card")
    with db() as s:
        m = s.scalar(select(TaskMember).where(TaskMember.user_id == "A"))
        assert m.dm_ts is None


def test_missing_hub_recovery_does_not_repeat_welcome_text(db):
    c = client()
    with db.begin() as s:
        queue_hub(s, "T1", "A")
    drain(db, c)
    with db.begin() as s:
        welcomed_at = s.get(UserHub, ("T1", "A")).welcomed_at
        queue_hub(s, "T1", "A")
    c.chat_update.side_effect = SlackApiError(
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
    drain(db, c)
    assert c.chat_postMessage.call_count == 2
    assert "Welcome" not in c.chat_postMessage.call_args.kwargs["text"]
    with db() as s:
        assert s.get(UserHub, ("T1", "A")).welcomed_at == welcomed_at


def test_departed_private_channel_member_gets_no_task_or_digest_on_refresh(db):
    c = client()
    c.conversations_info.return_value = {"channel": {"is_member": True, "is_private": True}}
    with db.begin() as s:
        create_task(
            s,
            "T1",
            "B",
            data(title="Private example", channel_id="G1", assignee_ids=["A"], reminders=[]),
            "first",
        )
    drain(db, c)
    c.reset_mock()
    with db.begin() as s:
        create_task(
            s,
            "T1",
            "B",
            data(title="Private follow-up", channel_id="G1", assignee_ids=["A"], reminders=[]),
            "second",
        )
        hub = s.get(UserHub, ("T1", "A"))
        hub.banner = "🆕 New task: Private follow-up"
        hub.home_enabled = True
        hub.home_state = json.dumps({"view": "project", "channel": "G1"})
        queue_hub(s, "T1", "A")
    c.conversations_members.return_value = {"members": ["B", "BOT"]}
    due_digest(db, "A")
    drain(db, c)
    view = next(k.kwargs["view"] for k in c.views_publish.call_args_list if k.kwargs["user_id"] == "A")
    assert "Private" not in json.dumps(view) and "G1" not in json.dumps(view)
    updates = [k.kwargs for k in c.chat_update.call_args_list if k.kwargs["channel"] == "D-A"]
    assert updates and "Private" not in json.dumps(updates)
    assert all(k.kwargs["channel"] != "D-A" for k in c.chat_postMessage.call_args_list)
    c.conversations_history.assert_not_called()


def test_optional_assignment_dm_is_per_recipient_private_and_replaces_activity(db, config):
    from tinylabrat.blocks import hub_settings_modal
    from tinylabrat.models import Workspace

    c = client()
    with db.begin() as s:
        s.get(Workspace, "T1").app_id = "AAPP001"
        for person in ("A", "B", "LEAD"):
            queue_hub(s, "T1", person)
    drain(db, c)
    app = build_bolt(config, db)
    modal = hub_settings_modal("daily")
    blocks = {b["block_id"]: b["element"] for b in modal["blocks"] if b["type"] == "input"}
    assert blocks["assignment_alerts"]["initial_option"]["value"] == "activity"
    assert blocks["notifications"]["initial_option"]["value"] == "daily"

    def save(user, alert, digest):
        return run_bolt_app(
            app,
            SocketModeRequest(
                type="interactive",
                envelope_id=f"settings-{user}-{alert}-{digest}",
                payload={
                    "type": "view_submission",
                    "team": {"id": "T1"},
                    "user": {"id": user},
                    "view": {
                        **modal,
                        "state": {
                            "values": {
                                "assignment_alerts": {"value": {"selected_option": {"value": alert}}},
                                "notifications": {"value": {"selected_option": {"value": digest}}},
                            }
                        },
                    },
                },
            ),
        )

    assert save("A", "dm", "daily").status == 200
    with db.begin() as s:
        assert s.get(UserHub, ("T1", "A")).notification_mode == "daily_dm"
        assert s.get(UserHub, ("T1", "B")).notification_mode == "daily"
        t = create_task(
            s, "T1", "LEAD", data(title="Fictional confidential label", assignee_ids=["A", "B"]), "dm"
        )
        task_id = t.id
        assert s.get(HubNotice, ("T1", "A", task_id)) is None
        assert s.get(HubNotice, ("T1", "B", task_id)) is not None
    drain(db, c)
    dms = [
        call.kwargs
        for call in c.chat_postMessage.call_args_list
        if call.kwargs["text"].startswith("You have a new action item")
    ]
    assert len(dms) == 1 and dms[0]["channel"] == "D-A"
    assert "metadata" not in dms[0]
    assert "Fictional confidential label" not in json.dumps(dms[0])
    assert "C1" not in dms[0]["text"] and "B" not in dms[0]["text"]
    assert "tab=home" in json.dumps(dms[0]["blocks"])
    activity = [
        call.kwargs
        for call in c.chat_update.call_args_list
        if call.kwargs.get("metadata", {}).get("event_type") == "notification"
    ]
    assert [a["channel"] for a in activity] == ["D-B"]
    with db.begin() as s:
        assert create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"]), "dm").id == task_id
        queue_hub(s, "T1", "A", task_id, "reminder")
        assert s.get(HubNotice, ("T1", "A", task_id)).reason == "reminder"
    drain(db, c)
    assert (
        len(
            [
                call
                for call in c.chat_postMessage.call_args_list
                if call.kwargs["text"].startswith("You have a new action item")
            ]
        )
        == 1
    )
    assert save("A", "dm", "off").status == 200
    with db.begin() as s:
        assert s.get(UserHub, ("T1", "A")).notification_mode == "off_dm"
        assert s.get(HubNotice, ("T1", "A", task_id)) is None
        task = create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "dm-off")
        assert s.get(HubNotice, ("T1", "A", task.id)) is None
    drain(db, c)
    assert (
        len(
            [
                call
                for call in c.chat_postMessage.call_args_list
                if call.kwargs["text"].startswith("You have a new action item")
            ]
        )
        == 2
    )


def test_immediate_dm_retry_is_recipient_scoped_and_respects_revocation(db):
    c = client()
    with db.begin() as s:
        for user in ("A", "B", "LEAD"):
            hub = queue_hub(s, "T1", user)
            if user in ("A", "B"):
                hub.notification_mode = "off_dm"
    drain(db, c)
    original_post = c.chat_postMessage.side_effect
    attempts = []

    def send(**kw):
        if kw["text"].startswith("You have a new action item"):
            attempts.append((kw["channel"], kw["client_msg_id"]))
            if kw["channel"] == "D-B" and sum(channel == "D-B" for channel, _ in attempts) == 1:
                raise SlackApiError(
                    "rate limited",
                    SlackResponse(
                        client=None,
                        http_verb="POST",
                        api_url="",
                        req_args={},
                        data={"ok": False, "error": "ratelimited"},
                        headers={"Retry-After": "120"},
                        status_code=429,
                    ),
                )
        return original_post(**kw)

    c.chat_postMessage.side_effect = send
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=[]), "retry-dm")
        task_id = t.id
    drain(db, c)
    assert sorted(channel for channel, _ in attempts) == ["D-A", "D-B"]
    with db.begin() as s:
        retry = s.scalar(select(Job).where(Job.key == f"assignment-notice:{task_id}:B"))
        assert not retry.done and retry.attempts == 1
        retry.run_at = time.time() - 1
    drain(db, c)
    assert [channel for channel, _ in attempts].count("D-A") == 1
    b_ids = [key for channel, key in attempts if channel == "D-B"]
    assert len(b_ids) == 2 and len(set(b_ids)) == 1
    with db.begin() as s:
        task = create_task(s, "T1", "LEAD", data(assignee_ids=["A", "B"], reminders=[]), "revoke")
        s.get(UserHub, ("T1", "A")).notification_mode = "off"
        change_status(s, "T1", "B", task.id, "completed", "done-before-dm")
    drain(db, c)
    assert len(attempts) == 3
    assert not [
        call
        for call in c.chat_update.call_args_list
        if call.kwargs.get("metadata", {}).get("event_type") == "notification"
    ]


def test_opt_in_does_not_resend_preexisting_assignment_as_dm(db):
    c = client()
    with db.begin() as s:
        for user in ("A", "LEAD"):
            queue_hub(s, "T1", user)
    drain(db, c)
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(assignee_ids=["A"], reminders=[]), "old-route")
        s.get(UserHub, ("T1", "A")).notification_mode = "daily_dm"
    drain(db, c)
    assert not [
        call
        for call in c.chat_postMessage.call_args_list
        if call.kwargs["text"].startswith("You have a new action item")
    ]
    assert [
        call.kwargs["channel"]
        for call in c.chat_update.call_args_list
        if call.kwargs.get("metadata", {}).get("event_type") == "notification"
    ] == ["D-A"]
