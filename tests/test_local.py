import json
import secrets
import threading
import time
from unittest.mock import Mock

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest
from sqlalchemy import select
from test_service import data
from test_worker import fake_client

from tinylabrat.app import build_bolt
from tinylabrat.local import (
    LocalDatabase,
    LocalError,
    LocalSettings,
    instance_lock,
    load_config,
    migrate,
    save_installation,
)
from tinylabrat.models import HubNotice, Job, UserHub, Workspace
from tinylabrat.service import change_status, create_task, tasks
from tinylabrat.slack import cipher
from tinylabrat.worker import tick


@pytest.fixture
def local(tmp_path, config):
    cfg = LocalSettings(
        database_url="sqlite:///" + (tmp_path / "tasks.db").as_posix(),
        token_encryption_key=config.token_encryption_key,
        app_token="xapp-test",
        database_key=secrets.token_hex(32),
        _env_file=None,
    )
    migrate(cfg)
    db = LocalDatabase(cfg.database_url, cfg.database_key)
    c = Mock()
    c.auth_test.return_value = {"team_id": "T1", "bot_id": "B1", "user_id": "UBOT01"}
    save_installation(db, cfg, "xoxb-test-secret", "UOWNER1", c)
    yield cfg, db
    db.engine.dispose()


def test_config_needs_no_http_credentials(tmp_path, config):
    (tmp_path / "settings.json").write_text(
        json.dumps({"token_encryption_key": config.token_encryption_key, "app_token": "xapp-test"})
    )
    cfg = load_config(tmp_path)
    assert cfg.slack_client_secret == ""
    assert cfg.database_url.startswith("sqlite:///")


def test_local_tokens_encrypted_and_reinstall_preserves_owner(local):
    cfg, db = local
    c = Mock()
    c.auth_test.return_value = {"team_id": "T1", "bot_id": "B1", "user_id": "UBOT01"}
    save_installation(db, cfg, "xoxb-updated", "UOTHER1", c)
    with db() as s:
        w = s.get(Workspace, "T1")
        assert w.owner_id == "UOWNER1"
        assert "xoxb" not in w.token
        assert cipher(cfg).decrypt(w.token.encode()) == b"xoxb-updated"


def test_local_refuses_second_workspace_and_user_token(local):
    cfg, db = local
    c = Mock()
    c.auth_test.return_value = {"team_id": "T2", "bot_id": "B2", "user_id": "UBOT02"}
    with pytest.raises(LocalError, match="another workspace"):
        save_installation(db, cfg, "xoxb-other", "UOWNER1", c)
    c.auth_test.return_value = {"team_id": "T1", "user_id": "UOWNER1"}
    with pytest.raises(LocalError, match="Bot User"):
        save_installation(db, cfg, "user-token", "UOWNER1", c)


def test_socket_command_and_uninstall_without_public_http(local):
    cfg, db = local
    app = build_bolt(cfg, db)
    response = run_bolt_app(
        app,
        SocketModeRequest(
            type="slash_commands",
            envelope_id="env1",
            payload={
                "team_id": "T1",
                "user_id": "UOWNER1",
                "channel_id": "C1",
                "command": "/slackassist",
                "text": "help",
                "trigger_id": "test",
            },
        ),
    )
    assert response.status == 200 and response.body == ""
    with db() as s:
        assert s.get(UserHub, ("T1", "UOWNER1")) is not None
    response = run_bolt_app(
        app,
        SocketModeRequest(
            type="events_api",
            envelope_id="env2",
            payload={
                "type": "event_callback",
                "team_id": "T1",
                "event_id": "e1",
                "event_time": int(time.time()),
                "event": {"type": "app_uninstalled"},
            },
        ),
    )
    assert response.status == 200
    with db() as s:
        assert s.get(Workspace, "T1") is None


def test_reminders_persist_across_local_database_restart(local):
    cfg, db = local
    with db.begin() as s:
        t = create_task(s, "T1", "UOWNER1", data(reminders=["due"]), "v1")
        for job in s.scalars(select(Job)):
            if job.kind != "reminder":
                job.done = True
            else:
                job.run_at = time.time() - 1
        task_id = t.id
    db.engine.dispose()
    restarted = LocalDatabase(cfg.database_url, cfg.database_key)
    c = fake_client()
    try:
        assert tick(restarted, cfg, lambda *args: c)
        for _ in range(6):
            tick(restarted, cfg, lambda *args: c)
        c.chat_postMessage.assert_called_once()
        with restarted() as s:
            assert tasks(s, "T1")[0].id == task_id
    finally:
        restarted.engine.dispose()


def test_local_completion_and_reminder_delivery_are_serialized(local):
    cfg, db = local
    with db.begin() as s:
        t = create_task(s, "T1", "UOWNER1", data(reminders=["due"]), "v1")
        task_id = t.id
        for job in s.scalars(select(Job)):
            if job.kind != "reminder":
                job.done = True
            else:
                job.run_at = time.time() - 1
        # Exercise actual digest delivery while the local transaction lock is held.
        hub = s.get(UserHub, ("T1", "MEMBER"))
        hub.channel_id, hub.message_ts, hub.created_at, hub.welcomed_at, hub.last_digest_at = (
            "D1",
            "hub",
            time.time(),
            1,
            0,
        )
        notice = s.get(HubNotice, ("T1", "MEMBER", task_id))
        notice.reason = "reminder"
        for job in s.scalars(select(Job)):
            job.done = True
        from tinylabrat.service import enqueue

        enqueue(s, "T1", "test-digest", "hub_digest", payload={"user": "MEMBER"}, run_at=time.time() - 1)
    entered, release, completed = threading.Event(), threading.Event(), threading.Event()
    c = fake_client()

    def slow_send(**kwargs):
        entered.set()
        assert release.wait(5)
        return {"ts": "123.45"}

    c.chat_postMessage.side_effect = slow_send
    worker = threading.Thread(target=lambda: tick(db, cfg, lambda *args: c))

    def complete():
        with db.begin() as s:
            change_status(s, "T1", "MEMBER", task_id, "completed", "action")
        completed.set()

    worker.start()
    assert entered.wait(3)
    mutation = threading.Thread(target=complete)
    mutation.start()
    try:
        assert not completed.wait(0.1)
    finally:
        release.set()
        worker.join(5)
        mutation.join(5)
    assert completed.is_set()
    c.chat_postMessage.assert_called_once()


def test_single_instance_lock_releases_after_exit(tmp_path):
    with instance_lock(tmp_path):
        with pytest.raises(LocalError, match="already running"):
            with instance_lock(tmp_path):
                pass
    with instance_lock(tmp_path):
        pass


def test_missing_configuration_has_actionable_message(tmp_path):
    with pytest.raises(LocalError, match="Setup-tinyLabRat.cmd|tinylabrat.local setup"):
        load_config(tmp_path)


def test_missed_reminders_coalesced_on_restart(local):
    cfg, db = local
    with db.begin() as s:
        create_task(s, "T1", "UOWNER1", data(reminders=["24h", "due", "overdue"]), "v1")
        for job in s.scalars(select(Job)):
            if job.kind != "reminder":
                job.done = True
            else:
                offsets = {"24h": 300, "due": 200, "overdue": 100}
                job.run_at = time.time() - offsets[json.loads(job.payload)["label"]]
    c = fake_client()
    for _ in range(4):
        tick(db, cfg, lambda *args: c)
    c.chat_postMessage.assert_called_once()
    assert "Task Hub" in c.chat_postMessage.call_args.kwargs["text"]


def test_windows_start_wrapper_detaches_console_before_run():
    from pathlib import Path

    path = Path(__file__).resolve().parents[1] / "Start-tinyLabRat.cmd"
    commands = [line.strip() for line in path.read_text(encoding="utf-8").splitlines()]
    launch = next(
        i for i, line in enumerate(commands) if line.startswith('start "tinyLabRat" powershell.exe')
    )
    assert "-Mode run" in commands[launch]
    assert commands[launch + 1] == "exit /b %errorlevel%"
    assert not any(line == "pause" for line in commands[launch + 1 :])
