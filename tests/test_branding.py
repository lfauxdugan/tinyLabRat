import json
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from slack_bolt.adapter.socket_mode.internals import run_bolt_app
from slack_sdk.socket_mode.request import SocketModeRequest

from tinylabrat.app import build_bolt
from tinylabrat.branding import COMMAND, LEGACY_COMMAND, NAME
from tinylabrat.config import SCOPES
from tinylabrat.local import load_config, state_directory
from tinylabrat.models import UserHub


def test_both_manifests_use_only_the_current_identity_and_keep_permissions():
    root = Path(__file__).resolve().parent.parent
    for filename in ["slack-manifest-local.json", "slack-manifest.json"]:
        manifest = json.loads((root / filename).read_text(encoding="utf-8"))
        assert manifest["display_information"]["name"] == NAME
        assert manifest["features"]["bot_user"]["display_name"] == NAME
        assert [c["command"] for c in manifest["features"]["slash_commands"]] == [COMMAND]
        assert manifest["oauth_config"]["scopes"] == {"bot": SCOPES}
        assert set(manifest["settings"]["event_subscriptions"]["bot_events"]) == {
            "app_uninstalled",
            "app_home_opened",
            "member_joined_channel",
        }
        assert manifest["features"]["app_home"]["home_tab_enabled"]


def test_legacy_connection_is_rebranded_without_rewriting_secrets_or_tasks(tmp_path):
    key = Fernet.generate_key().decode()
    old_values = {
        "token_encryption_key": key,
        "app_token": "xapp-saved",
        "product_name": "SlackAssist",
        "slash_command": "/slackassist",
    }
    settings_path, database_path = tmp_path / "settings.json", tmp_path / "tasks.db"
    settings_path.write_text(json.dumps(old_values), encoding="utf-8")
    database_path.write_bytes(b"existing database is never migrated by a branding read")
    original_settings = settings_path.read_bytes()
    config = load_config(tmp_path)
    assert config.product_name == NAME
    assert config.slash_command == COMMAND
    assert config.token_encryption_key == key and config.app_token == "xapp-saved"
    assert settings_path.read_bytes() == original_settings
    assert database_path.read_bytes() == b"existing database is never migrated by a branding read"
    old_values.update(product_name="Custom Lab", slash_command="/customlab")
    settings_path.write_text(json.dumps(old_values), encoding="utf-8")
    custom = load_config(tmp_path)
    assert custom.product_name == "Custom Lab" and custom.slash_command == "/customlab"
    assert state_directory().name in {"tinyLabRat", "tinylabrat"}


@pytest.mark.parametrize("configured", [COMMAND, LEGACY_COMMAND, "/customlab"])
def test_new_old_and_custom_commands_reuse_the_same_private_hub(db, config, configured):
    app = build_bolt(config.model_copy(update={"slash_command": configured}), db)
    for command in sorted({COMMAND, LEGACY_COMMAND, configured}):
        response = run_bolt_app(
            app,
            SocketModeRequest(
                type="slash_commands",
                envelope_id="rename",
                payload={
                    "command": command,
                    "team_id": "T1",
                    "user_id": "MEMBER",
                    "channel_id": "C1",
                    "text": "help",
                    "trigger_id": "trigger",
                },
            ),
        )
        assert response.status == 200 and response.body == ""
        with db() as s:
            assert s.get(UserHub, ("T1", "MEMBER")) is not None
