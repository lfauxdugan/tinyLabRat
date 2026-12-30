import json
import time
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import pytest
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest

from tinylabrat.app import build_bolt
from tinylabrat.local import PENDING_OWNER, LocalDatabase, OwnerClaim, configure_local, load_config
from tinylabrat.models import Workspace
from tinylabrat.onboarding import creation_url
from tinylabrat.service import Denied


def test_prefilled_link_matches_local_manifest_and_has_no_credentials():
    url = creation_url()
    parsed = urlparse(url)
    assert parsed.scheme == "https" and parsed.netloc == "api.slack.com"
    query = parse_qs(parsed.query)
    manifest = json.loads(query["manifest_json"][0])
    assert query["new_app"] == ["1"]
    assert manifest["settings"]["socket_mode_enabled"] is True
    assert manifest["oauth_config"]["scopes"]["bot"] == [
        "commands",
        "chat:write",
        "im:write",
        "pins:write",
        "channels:read",
        "groups:read",
        "users:read",
    ]
    assert "xoxb-" not in url and "xapp-" not in url


@pytest.fixture
def onboarding(tmp_path, monkeypatch):
    monkeypatch.setattr("tinylabrat.storage._unlock_secret", lambda *args: b"fictional-test-passphrase")
    c = Mock()
    c.auth_test.return_value = {"bot_id": "B1", "team_id": "T1", "user_id": "UBOT01"}
    monkeypatch.setattr("tinylabrat.local.WebClient", lambda **kw: c)
    assert configure_local(tmp_path, "xapp-test", "xoxb-secret") == "T1"
    cfg = load_config(tmp_path)
    db = LocalDatabase(cfg.database_url, cfg.database_key)
    yield cfg, db
    db.engine.dispose()


def test_owner_claim_requires_local_secret_and_is_one_use(onboarding):
    _, db = onboarding
    claim = OwnerClaim(db)
    with pytest.raises(Denied):
        claim("T1", "UWRONG", "wrong")
    with pytest.raises(Denied):
        claim("T2", "UOTHER", claim.code)
    with db() as s:
        assert s.get(Workspace, "T1").owner_id == PENDING_OWNER
    claim("T1", "ULEAD01", claim.code)
    with pytest.raises(Denied):
        claim("T1", "UOTHER", claim.code)
    with db() as s:
        assert s.get(Workspace, "T1").owner_id == "ULEAD01"


def test_expired_code_cannot_assign_owner(onboarding):
    _, db = onboarding
    claim = OwnerClaim(db)
    claim.expires = time.time() - 1
    with pytest.raises(Denied):
        claim("T1", "ULEAD01", claim.code)


def test_claim_code_does_not_transfer_existing_owner(onboarding):
    _, db = onboarding
    with db.begin() as s:
        s.get(Workspace, "T1").owner_id = "UOWNER1"
    claim = OwnerClaim(db)
    with pytest.raises(Denied):
        claim("T1", "UOTHER", claim.code)


def test_owner_can_link_from_socket_command_without_member_id_lookup(onboarding):
    cfg, db = onboarding
    claim = OwnerClaim(db)
    app = build_bolt(cfg, db, claim_owner=claim)
    payload = {
        "team_id": "T1",
        "user_id": "ULEAD01",
        "channel_id": "C1",
        "command": "/slackassist",
        "text": "connect wrong",
    }
    response = run_bolt_app(app, SocketModeRequest(type="slash_commands", envelope_id="1", payload=payload))
    assert response.status == 200 and "invalid" in response.body
    payload["text"] = "connect " + claim.code
    response = run_bolt_app(app, SocketModeRequest(type="slash_commands", envelope_id="2", payload=payload))
    assert response.status == 200 and "Connected!" in response.body
    with db() as s:
        assert s.get(Workspace, "T1").owner_id == "ULEAD01"


def test_token_reconfiguration_does_not_reset_linked_owner(onboarding, tmp_path):
    _, db = onboarding
    claim = OwnerClaim(db)
    claim("T1", "ULEAD01", claim.code)
    configure_local(tmp_path, "xapp-new", "xoxb-new")
    with db() as s:
        assert s.get(Workspace, "T1").owner_id == "ULEAD01"


def test_existing_app_update_identifies_the_bot_instead_of_using_its_display_name(onboarding, tmp_path):
    from tinylabrat.local import connected_app_info

    c = Mock()
    c.auth_test.return_value = {"team_id": "T1", "user_id": "UBOT01", "bot_id": "B1"}
    c.bots_info.return_value = {"bot": {"name": "tinyLabRat", "app_id": "ACONNECTED123"}}
    settings_before = (tmp_path / "settings.json").read_bytes()
    database_before = (tmp_path / "tasks.db").read_bytes()
    info = connected_app_info(tmp_path, c)
    assert info["app_id"] == "ACONNECTED123"
    assert info["settings_url"] == "https://api.slack.com/apps/ACONNECTED123"
    assert info["home_url"] == "slack://app?team=T1&id=ACONNECTED123&tab=home"
    assert [call[0] for call in c.method_calls] == ["auth_test", "bots_info"]
    assert (tmp_path / "settings.json").read_bytes() == settings_before
    assert (tmp_path / "tasks.db").read_bytes() == database_before


def test_app_identity_rejects_a_mismatched_connection_or_an_invalid_app_url(onboarding, tmp_path):
    from tinylabrat.local import LocalError, connected_app_info

    c = Mock()
    c.auth_test.return_value = {"team_id": "OTHER", "user_id": "UBOT01", "bot_id": "B1"}
    with pytest.raises(LocalError, match="does not match"):
        connected_app_info(tmp_path, c)
    c.bots_info.assert_not_called()
    c.auth_test.return_value["team_id"] = "T1"
    c.bots_info.return_value = {"bot": {"name": "tinyLabRat", "app_id": "../wrong-app"}}
    with pytest.raises(LocalError, match="valid app identity"):
        connected_app_info(tmp_path, c)


def test_setup_opens_the_identified_app_and_never_the_new_app_or_app_list(monkeypatch, tmp_path):
    import queue
    from types import SimpleNamespace

    pytest.importorskip("tkinter")
    from tinylabrat.setup_wizard import SetupWizard

    opened, prompts = [], []
    info = {
        "app_id": "ACONNECTED123",
        "name": "tinyLabRat",
        "settings_url": "https://api.slack.com/apps/ACONNECTED123",
        "home_url": "slack://app?team=T1&id=ACONNECTED123&tab=home",
    }
    monkeypatch.setattr("tinylabrat.setup_wizard.connected_app_info", lambda directory: info)
    monkeypatch.setattr(
        "tinylabrat.setup_wizard.threading.Thread", lambda **kw: SimpleNamespace(start=kw["target"])
    )
    monkeypatch.setattr("tinylabrat.setup_wizard.webbrowser.open", opened.append)
    monkeypatch.setattr("tinylabrat.setup_wizard.messagebox.showinfo", lambda *args: prompts.append(args))
    wizard = SetupWizard.__new__(SetupWizard)
    wizard.root, wizard.status, wizard.directory = Mock(), Mock(), tmp_path
    wizard.results, wizard.busy = queue.Queue(), False
    wizard.update_existing_app()
    assert wizard.busy and not opened
    wizard.poll()
    assert not wizard.busy
    assert opened == [info["settings_url"]]
    assert "ACONNECTED123" in prompts[0][1]
    manifest = json.loads(wizard.root.clipboard_append.call_args.args[0])
    assert manifest["features"]["app_home"]["home_tab_enabled"]
    wizard.identify_app("app_home")
    wizard.poll()
    assert opened == [info["settings_url"], info["home_url"]]
    assert wizard.root.clipboard_append.call_count == 1


def test_saved_installation_redirects_creation_and_manifest_copy_to_the_existing_app(
    onboarding, tmp_path, monkeypatch
):
    pytest.importorskip("tkinter")
    from tinylabrat.setup_wizard import SetupWizard

    browser = Mock()
    monkeypatch.setattr("tinylabrat.setup_wizard.webbrowser.open", browser)
    wizard = SetupWizard.__new__(SetupWizard)
    wizard.directory, wizard.root = tmp_path, Mock()
    wizard.update_existing_app = Mock()
    assert wizard.has_saved_connection()
    wizard.open_slack()
    wizard.copy_manifest()
    assert wizard.update_existing_app.call_count == 2
    browser.assert_not_called()
    wizard.root.clipboard_append.assert_not_called()
