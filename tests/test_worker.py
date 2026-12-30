import time
from types import SimpleNamespace
from unittest.mock import Mock

from slack_sdk.errors import SlackApiError
from slack_sdk.web.slack_response import SlackResponse
from sqlalchemy import select
from test_service import data

from tinylabrat.models import Dashboard, Job, Workspace
from tinylabrat.service import change_status, create_task, enable_dashboard, set_channel_shortcut
from tinylabrat.worker import tick


def fake_client():
    c = Mock()
    c.conversations_info.return_value = {"channel": {"is_member": True}}
    c.conversations_members.return_value = {"members": ["A", "B", "BOT", "MEMBER", "LEAD"]}
    c.chat_postMessage.return_value = {"ts": "123.45"}
    c.conversations_open.return_value = {"channel": {"id": "D1"}}
    c.chat_getPermalink.return_value = {"permalink": "https://example.slack.com/archives/C1/p12345"}
    return c


def test_worker_persists_delivery_and_does_not_resend(db):
    c = fake_client()
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(reminders=[]), "v")
    for _ in range(6):
        tick(db, SimpleNamespace(product_name="Test"), lambda *args: c)
    # One reusable hub for the assignee and one for the creator, with no channel cards.
    assert c.chat_postMessage.call_count == 2
    assert c.chat_postMessage.call_args.kwargs["channel"] == "D1"
    c.chat_postEphemeral.assert_not_called()


def test_completed_task_has_no_reminder_delivery(db):
    c = fake_client()
    with db.begin() as s:
        t = create_task(s, "T1", "LEAD", data(), "v")
        change_status(s, "T1", "MEMBER", t.id, "completed", "a")
        for j in s.scalars(select(Job)):
            if j.kind != "reminder":
                j.done = True
    assert tick(db, SimpleNamespace(product_name="Test"), lambda *args: c) is False
    c.chat_postMessage.assert_not_called()


def test_rate_limit_defers_durable_job(db):
    c = fake_client()
    c.chat_postMessage.side_effect = SlackApiError(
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
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(), "v")
    for _ in range(5):
        tick(db, SimpleNamespace(product_name="Test"), lambda *args: c)
    with db() as s:
        failed = s.scalar(select(Job).where(Job.attempts == 1))
        assert not failed.done and failed.run_at > time.time() + 110
        assert failed.last_error == "ratelimited"


def test_explicit_shortcut_request_recovers_deleted_message_without_recurring_job(db):
    c = fake_client()
    with db.begin() as s:
        enable_dashboard(s, "T1", "LEAD", "C1")
        s.get(Workspace, "T1").app_id = "AAPP001"
        set_channel_shortcut(s, "T1", "C1", True)
        d = s.get(Dashboard, ("T1", "C1"))
        d.message_ts, d.refreshed_at = "old", time.time()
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
    tick(db, SimpleNamespace(product_name="Test"), lambda *args: c)
    c.pins_add.assert_called_once_with(channel="C1", timestamp="123.45")
    with db() as s:
        assert s.get(Dashboard, ("T1", "C1")).message_ts == "123.45"
        j = s.scalar(select(Job))
        assert j.done


def test_postgres_locked_tenant_is_skipped_by_other_worker(db):
    import pytest

    from tinylabrat.service import workspace

    if db.kw["bind"].dialect.name != "postgresql":
        pytest.skip("Row-lock behavior requires PostgreSQL")
    c = fake_client()
    with db.begin() as s:
        create_task(s, "T1", "LEAD", data(reminders=[]), "v")
    with db.begin() as held:
        workspace(held, "T1")
        assert tick(db, SimpleNamespace(product_name="Test"), lambda *args: c) is False
        c.chat_postMessage.assert_not_called()
    assert tick(db, SimpleNamespace(product_name="Test"), lambda *args: c) is True
