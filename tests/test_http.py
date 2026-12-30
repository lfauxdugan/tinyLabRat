import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlencode, urlparse

from fastapi.testclient import TestClient
from sqlalchemy import select

from tinylabrat.app import build_app
from tinylabrat.models import OAuthState, UserHub, Workspace


def signed(config, body, timestamp=None, content_type="application/json"):
    stamp = str(timestamp or int(time.time()))
    digest = hmac.new(
        config.slack_signing_secret.encode(), f"v0:{stamp}:{body}".encode(), hashlib.sha256
    ).hexdigest()
    return {
        "x-slack-request-timestamp": stamp,
        "x-slack-signature": "v0=" + digest,
        "content-type": content_type,
    }


def test_signature_replay_and_challenge(db, config):
    client = TestClient(build_app(config, db), base_url="https://testserver")
    body = json.dumps({"type": "url_verification", "challenge": "hello"})
    assert client.post("/slack/events", content=body).status_code == 401
    assert (
        client.post(
            "/slack/events", content=body, headers=signed(config, body, int(time.time()) - 600)
        ).status_code
        == 401
    )
    assert client.post("/slack/events", content=body, headers=signed(config, body)).json() == {
        "challenge": "hello"
    }


def test_oauth_state_cookie_expiry_and_one_use(db, config, monkeypatch):
    calls = []

    def oauth(self, **kwargs):
        calls.append(kwargs)
        return {
            "team": {"id": "T3"},
            "access_token": "secret-bot-token",
            "bot_user_id": "B3",
            "authed_user": {"id": "OWNER"},
        }

    monkeypatch.setattr("tinylabrat.app.WebClient.oauth_v2_access", oauth)
    client = TestClient(build_app(config, db), base_url="https://testserver")
    result = client.get("/slack/install", follow_redirects=False)
    state = parse_qs(urlparse(result.headers["location"]).query)["state"][0]
    assert "HttpOnly" in result.headers["set-cookie"] and "Secure" in result.headers["set-cookie"]
    assert client.get("/slack/oauth_redirect?state=wrong&code=x").status_code == 400
    result = client.get("/slack/oauth_redirect", params={"state": state, "code": "x"})
    assert result.status_code == 200
    assert client.get("/slack/oauth_redirect", params={"state": state, "code": "x"}).status_code == 400
    assert len(calls) == 1
    with db() as s:
        assert "secret-bot-token" not in s.get(Workspace, "T3").token
        assert list(s.scalars(select(OAuthState))) == []


def test_uninstall_signed(db, config):
    client = TestClient(build_app(config, db), base_url="https://testserver")
    body = json.dumps({"team_id": "T1", "event": {"type": "app_uninstalled"}})
    for _ in range(2):
        assert client.post("/slack/events", content=body, headers=signed(config, body)).status_code == 200
    with db() as s:
        assert s.get(Workspace, "T1") is None
        assert s.get(Workspace, "T2") is not None


def test_bolt_signed_command(db, config):
    client = TestClient(build_app(config, db), base_url="https://testserver")
    body = urlencode(
        {
            "team_id": "T1",
            "user_id": "LEAD",
            "channel_id": "C1",
            "command": "/slackassist",
            "text": "help",
            "trigger_id": "trigger",
        }
    )
    result = client.post(
        "/slack/events",
        content=body,
        headers=signed(config, body, content_type="application/x-www-form-urlencoded"),
    )
    assert result.status_code == 200
    assert result.text == ""  # The channel stays quiet; the reusable DM hub is queued.
    with db() as s:
        assert s.get(UserHub, ("T1", "LEAD")) is not None


def test_bolt_signed_submission_and_action_end_to_end(db, config, monkeypatch):
    from tinylabrat.service import tasks

    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_info",
        lambda *a, **kw: {"channel": {"is_member": True, "is_private": False}},
    )
    monkeypatch.setattr(
        "slack_sdk.WebClient.conversations_members", lambda *a, **kw: {"members": ["LEAD", "MEMBER"]}
    )
    client = TestClient(build_app(config, db), base_url="https://testserver")
    values = {
        "title": {"value": "Test assignment"},
        "description": {"value": "Test"},
        "assignee": {"selected_users": ["MEMBER"]},
        "due": {"selected_date_time": int(time.time() + 600)},
        "priority": {"selected_option": {"value": "high"}},
        "reminders": {"selected_options": [{"value": "due"}]},
    }
    payload = {
        "type": "view_submission",
        "team": {"id": "T1"},
        "user": {"id": "LEAD"},
        "view": {
            "type": "modal",
            "id": "V1",
            "callback_id": "create_task",
            "private_metadata": "C1",
            "state": {"values": {k: {"value": v} for k, v in values.items()}},
        },
    }

    def send(payload):
        body = urlencode({"payload": json.dumps(payload)})
        return client.post(
            "/slack/events",
            content=body,
            headers=signed(config, body, content_type="application/x-www-form-urlencoded"),
        )

    assert send(payload).status_code == 200
    assert send(payload).status_code == 200
    with db() as s:
        items = tasks(s, "T1")
        assert len(items) == 1
        task_id = items[0].id
    action = {
        "type": "block_actions",
        "team": {"id": "T1"},
        "user": {"id": "MEMBER"},
        "actions": [{"action_id": "status_completed", "value": task_id, "action_ts": "123.45"}],
    }
    assert send(action).status_code == 200
    with db() as s:
        assert tasks(s, "T1")[0].status == "completed"


def test_expired_state_rejected(db, config):
    client = TestClient(build_app(config, db), base_url="https://testserver")
    response = client.get("/slack/install", follow_redirects=False)
    state = parse_qs(urlparse(response.headers["location"]).query)["state"][0]
    with db.begin() as s:
        for record in s.scalars(select(OAuthState)):
            record.expires = time.time() - 1
    assert client.get("/slack/oauth_redirect", params={"state": state, "code": "x"}).status_code == 400


def test_stale_uninstall_does_not_delete_reinstallation(db, config):
    client = TestClient(build_app(config, db), base_url="https://testserver")
    body = json.dumps(
        {"team_id": "T1", "event_time": int(time.time()) - 60, "event": {"type": "app_uninstalled"}}
    )
    assert client.post("/slack/events", content=body, headers=signed(config, body)).status_code == 200
    with db() as s:
        assert s.get(Workspace, "T1") is not None
