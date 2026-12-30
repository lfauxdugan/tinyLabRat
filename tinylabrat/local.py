"""Private, single-process Socket Mode runner with SQLite storage. No HTTP server."""

import argparse
import getpass
import hmac
import logging
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import urlencode

from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from pydantic import Field
from slack_bolt.adapter.socket_mode import SocketModeHandler
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from .app import build_bolt
from .branding import NAME, UI_BUILD
from .config import Settings
from .logging import vendor_logger
from .models import Workspace
from .service import reset_interfaces
from .slack import cipher
from .storage import (
    StorageError,
    connect,
    encrypt_legacy_file,
    encrypted_snapshot,
    legacy_snapshots,
    plaintext_database,
    portable_backup,
    private_directory,
    protect_settings,
    read_settings,
    recover_into,
    require_secure_profile,
)
from .storage import engine as encrypted_engine
from .upgrade import prepare_directory, state_directory
from .worker import tick

PENDING_OWNER = "__pending__"


class OwnerClaim:
    """Legacy account-link compatibility; unused by startup and grants no extra access."""

    def __init__(self, db):
        self.db = db
        self.code = secrets.token_urlsafe(12)
        self.expires = time.time() + 600
        self.used = False

    def __call__(self, team, user, code):
        with self.db.begin() as s:
            w = s.get(Workspace, team)
            if (
                self.used
                or time.time() > self.expires
                or not hmac.compare_digest(code.encode(), self.code.encode())
                or not w
                or w.owner_id != PENDING_OWNER
            ):
                from .service import Denied

                raise Denied(
                    "This connection code is invalid, expired or already used. Check the bot's window."
                )
            w.owner_id = user
            from .service import queue_hub

            queue_hub(s, team, user)
            self.used = True


class LocalError(ValueError):
    """Actionable error text owned by this module; safe to show without secrets."""


class LocalSettings(Settings):
    # HTTP OAuth credentials are not needed for a private Socket Mode installation.
    slack_client_id: str = ""
    slack_client_secret: str = ""
    slack_signing_secret: str = ""
    public_base_url: str = "https://localhost"
    app_token: str = Field(default="", repr=False)
    database_key: str | None = Field(default=None, repr=False)


class LocalDatabase:
    """Serialize ALL sessions, including worker delivery, within the single local process."""

    def __init__(self, url, database_key=None):
        self.engine = (
            encrypted_engine(url, database_key)
            if database_key
            else create_engine(url, connect_args={"check_same_thread": False, "timeout": 30})
        )
        self._sessions = sessionmaker(self.engine, expire_on_commit=False)
        self._lock = threading.RLock()

    @contextmanager
    def __call__(self):
        with self._lock, self._sessions() as s:
            yield s

    @contextmanager
    def begin(self):
        with self._lock, self._sessions.begin() as s:
            yield s


@contextmanager
def instance_lock(directory):
    """OS releases this lock on exit/crash; file existence alone never means locked."""
    private_directory(directory)
    with (directory / "running.lock").open("a+b") as handle:
        handle.seek(0, 2)
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise LocalError(f"{NAME} is already running here. Stop the other copy first.") from None
        try:
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def load_config(directory):
    path = directory / "settings.json"
    if not path.exists():
        raise LocalError(
            "Run Setup-tinyLabRat.cmd first to connect your private Slack app."
            if os.name == "nt"
            else "Run .venv/bin/python -m tinylabrat.local setup with this profile first."
        )
    values = read_settings(path)
    values.setdefault("database_key", None)  # Never accept an environment override for legacy profiles.
    return LocalSettings(
        database_url="sqlite:///" + (directory / "tasks.db").as_posix(), _env_file=None, **values
    )


def connected_app_info(directory, client=None):
    """Identify the configured Slack app with read-only calls; never expose tokens."""
    config = load_config(directory)
    database = (directory / "tasks.db").resolve()
    if not database.exists():
        raise LocalError("Connect the bot before updating its Slack settings.")
    connection = (
        connect(database, config.database_key, existing=True)
        if config.database_key
        else sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)
    )
    with closing(connection) as db:
        rows = db.execute("SELECT id,token,bot_id FROM workspaces").fetchall()
    if len(rows) != 1:
        raise LocalError("Select the saved connection for the workspace you want to update.")
    team, encrypted, user = rows[0]
    client = client or WebClient(
        token=cipher(config).decrypt(encrypted.encode()).decode(), timeout=8, logger=vendor_logger
    )
    identity = client.auth_test()
    if identity.get("team_id") != team or identity.get("user_id") != user or not identity.get("bot_id"):
        raise LocalError("The saved connection does not match this Slack bot. Check its connection keys.")
    bot = client.bots_info(bot=identity["bot_id"])["bot"]
    app_id = bot.get("app_id", "")
    if not re.fullmatch(r"A[A-Z0-9]+", app_id):
        raise LocalError("Slack did not return a valid app identity. No app settings were opened.")
    return {
        "app_id": app_id,
        "name": bot.get("name") or NAME,
        "settings_url": f"https://api.slack.com/apps/{app_id}",
        "home_url": "slack://app?" + urlencode({"team": team, "id": app_id, "tab": "home"}),
    }


def migrate(config):
    # The local process lock is acquired before this function. Preserve a stopped-data snapshot
    # before adding per-member assignments; never overwrite an existing backup.
    import sqlite3

    from sqlalchemy.engine import make_url

    url = make_url(config.database_url)
    if url.drivername == "sqlite" and url.database and url.database != ":memory:":
        path = Path(url.database)
        if path.exists():
            source_conn = (
                connect(path, config.database_key, existing=True)
                if getattr(config, "database_key", None)
                else sqlite3.connect(path)
            )
            with closing(source_conn) as source:
                revision_table = source.execute(
                    "SELECT name FROM sqlite_master WHERE name='alembic_version'"
                ).fetchone()
                revision = (
                    source.execute("SELECT version_num FROM alembic_version").fetchone()
                    if revision_table
                    else None
                )
                if revision and revision[0] in {
                    "0001",
                    "0002",
                    "0003",
                    "0004",
                    "0005",
                    "0006",
                    "0007",
                    "0008",
                    "0009",
                    "0010",
                    "0011",
                    "0012",
                }:
                    backup = path.with_name(
                        path.name
                        + {
                            "0001": ".before-members-backup",
                            "0002": ".before-hub-backup",
                            "0003": ".before-project-sections-backup",
                            "0004": ".before-project-editor-backup",
                            "0005": ".before-freeform-backup",
                            "0006": ".before-channel-access-backup",
                            "0007": ".before-app-home-backup",
                            "0008": ".before-home-workspace-backup",
                            "0009": ".before-native-design-backup",
                            "0010": ".before-home-primary-backup",
                            "0011": ".before-recruitment-focus-backup",
                            "0012": ".before-multiple-focus-backup",
                        }[revision[0]]
                    )
                    if not backup.exists():
                        if getattr(config, "database_key", None):
                            encrypted_snapshot(path, backup, config.database_key)
                        else:
                            with closing(sqlite3.connect(backup)) as target:
                                source.backup(target)
    root = Path(__file__).resolve().parent.parent
    cfg = Config(str(root / "alembic.ini"))
    cfg.set_main_option("script_location", str(root / "migrations"))
    cfg.attributes["database_url"] = config.database_url
    if getattr(config, "database_key", None):
        engine = encrypted_engine(config.database_url, config.database_key)
        try:
            with engine.begin() as connection:
                cfg.attributes["connection"] = connection
                command.upgrade(cfg, "head")
        finally:
            engine.dispose()
    else:
        command.upgrade(cfg, "head")


def save_installation(db, config, bot_token, owner=None, client=None):
    """Verify the token identity before binding the encrypted token to exactly one local workspace."""
    if owner and not re.fullmatch(r"[UW][A-Z0-9]{5,}", owner):
        raise LocalError("Copy your Slack member ID (starts with U or W), not a display name.")
    client = client or WebClient(token=bot_token, timeout=10, logger=vendor_logger)
    identity = client.auth_test()
    if not identity.get("bot_id") or not identity.get("team_id") or not identity.get("user_id"):
        raise LocalError("Use the Bot User OAuth Token (xoxb-), not a user token.")
    with db.begin() as s:
        existing = list(s.scalars(select(Workspace)))
        if existing and any(w.id != identity["team_id"] for w in existing):
            raise LocalError("This database belongs to another workspace. Use a separate data directory.")
        encrypted = cipher(config).encrypt(bot_token.encode()).decode()
        w = s.get(Workspace, identity["team_id"])
        if w:
            if w.bot_id != identity["user_id"]:
                w.app_id = None
            w.token, w.bot_id, w.installed_at = encrypted, identity["user_id"], time.time()
        else:
            s.add(
                Workspace(
                    id=identity["team_id"],
                    token=encrypted,
                    bot_id=identity["user_id"],
                    owner_id=owner or PENDING_OWNER,
                )
            )
    return identity["team_id"]


def _settings_values(config):
    return {
        "token_encryption_key": config.token_encryption_key,
        "database_key": config.database_key,
        "app_token": config.app_token,
        "product_name": config.product_name,
        "slash_command": config.slash_command,
    }


def secure_storage(directory):
    """Explicit stopped-profile upgrade: no Slack API, no plaintext recovery copies."""
    config = load_config(directory)
    path = directory / "settings.json"
    database = directory / "tasks.db"
    if not database.is_file() and config.app_token:
        raise StorageError("The existing database is missing. Restore it before upgrading.")
    if not config.database_key:
        if database.exists() and not plaintext_database(database):
            raise StorageError(
                "The database is not a recognized plaintext legacy file and its key is missing. Restore the matching protected profile."
            )
        config.database_key = secrets.token_hex(32)
        # Persist the protected key BEFORE changing database bytes; never generate a
        # replacement key on retry after an interrupted upgrade.
        protect_settings(path, _settings_values(config), create=True)
    if plaintext_database(database):
        recovery = database.with_name("tasks.db.before-encryption-backup")
        if not recovery.exists():
            encrypted_snapshot(database, recovery, config.database_key, legacy=True)
        # A previous interrupted attempt may already have created its recovery file.
        with closing(connect(recovery, config.database_key, existing=True)) as check:
            if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise StorageError("The encrypted recovery snapshot is invalid; no replacement was made.")
        encrypt_legacy_file(database, config.database_key)
    for snapshot in legacy_snapshots(directory):
        encrypt_legacy_file(snapshot, config.database_key)
    pending = directory / "settings.pending.json"
    if pending.exists():
        values = read_settings(pending)
        if not values.get("database_key"):
            values["database_key"] = config.database_key
            protect_settings(pending, values)
    require_secure_profile(directory, config.database_key)
    for snapshot in legacy_snapshots(directory):
        with closing(connect(snapshot, config.database_key, existing=True)) as check:
            if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise StorageError("A recovery snapshot failed verification. Do not restart.")
    if database.exists():
        with closing(connect(database, config.database_key, existing=True)) as check:
            if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise StorageError("Database verification failed. Do not restart the bot.")
    return config


def configure_local(directory, app_token, bot_token, owner=None):
    if not app_token.startswith("xapp-") or not bot_token.startswith("xoxb-"):
        raise LocalError("Check the two token fields: app-level starts xapp-, bot starts xoxb-.")
    directory = private_directory(directory)
    path = directory / "settings.json"
    if path.exists():
        config = load_config(directory)
        require_secure_profile(directory, config.database_key)
        if config.app_token and not (directory / "tasks.db").is_file():
            raise StorageError("The saved database is missing. Restore the profile instead of resetting it.")
    else:
        if (directory / "tasks.db").exists() or legacy_snapshots(directory):
            raise StorageError(
                "A database exists without its credentials; restore the profile, do not reset it."
            )
        config = LocalSettings(
            database_url="sqlite:///" + (directory / "tasks.db").as_posix(),
            token_encryption_key=Fernet.generate_key().decode(),
            database_key=secrets.token_hex(32),
            _env_file=None,
        )
        protect_settings(path, _settings_values(config), create=True)
    migrate(config)
    db = LocalDatabase(config.database_url, config.database_key)
    try:
        team = save_installation(db, config, bot_token, owner)
        config.app_token = app_token
        protect_settings(path, _settings_values(config))
        return team
    finally:
        db.engine.dispose()


def setup(directory):
    print("Connect your own private Slack app. Nothing is published or hosted.")
    print("Bot scopes: commands (slash command), chat:write (bot messages), im:write (reminder DMs),")
    print(
        "pins:write (optional channel shortcuts), channels:read (public channel metadata/membership), groups:read (joined private channel metadata/membership)."
    )
    print(
        "users:read (basic member profiles to exclude bots/deactivated users from everyone assignments; no email scope)."
    )
    print("App-token scope: connections:write, only to open this app's Socket Mode connection.")
    print("Paste tokens into the hidden prompts below, never into chat.")
    app_token = getpass.getpass("App-level token (xapp-; connections:write only): ").strip()
    bot_token = getpass.getpass("Bot User OAuth Token (xoxb-): ").strip()
    team = configure_local(directory, app_token, bot_token)
    next_step = (
        "Run Start-tinyLabRat.cmd"
        if os.name == "nt"
        else "Run .venv/bin/python -m tinylabrat.local run (same data directory)"
    )
    print(f"Saved workspace {team}. {next_step}, then invite the bot to your channel.")


def run(directory):
    config = load_config(directory)
    if not config.app_token.startswith("xapp-"):
        raise LocalError("Setup is incomplete. Run Setup-tinyLabRat.cmd first.")
    require_secure_profile(directory, config.database_key)
    if not (directory / "tasks.db").is_file():
        raise StorageError("The saved database is missing. Restore the profile before restarting.")
    migrate(config)
    db = LocalDatabase(config.database_url, config.database_key)
    handler = None
    stop = threading.Event()
    thread = None
    try:
        with db.begin() as s:
            installations = list(s.scalars(select(Workspace)))
            if len(installations) != 1:
                raise LocalError("No private workspace is installed. Run setup again.")
            cipher(config).decrypt(installations[0].token.encode())
            hub_count, dashboard_count = reset_interfaces(s, installations[0].id)
        handler = SocketModeHandler(
            build_bolt(config, db), config.app_token, logger=vendor_logger, concurrency=1
        )
        handler.connect()

        def reminders():
            while not stop.is_set():
                try:
                    worked = tick(db, config)
                except Exception:
                    logging.getLogger(__name__).warning("Local reminder worker paused; retrying.")
                    worked = False
                if not worked:
                    stop.wait(config.worker_poll_seconds)

        thread = threading.Thread(target=reminders, name="tinylabrat-reminders", daemon=True)
        thread.start()
        print(f"{config.product_name} is running. View build: {UI_BUILD}")
        print(f"Refreshing {hub_count} saved Task Hub(s); {dashboard_count} project(s) available in Home.")
        print(f"Open {config.product_name} → Home in Slack. Task views restart on To do.")
        if not hub_count:
            print(f"Invite @{config.product_name} to your project channel to get started.")
        print("Keep this window open and this computer awake and online. Press Ctrl+C to stop.")
        while not stop.wait(0.5):
            if not thread.is_alive():
                raise LocalError(f"Reminder worker stopped; restart {NAME}.")
    finally:
        stop.set()
        if handler:
            handler.close()
        if thread:
            thread.join(timeout=30)
        if not thread or not thread.is_alive():
            db.engine.dispose()


def _backup_passphrase(create):
    if not sys.stdin.isatty():
        raise StorageError("Backup and restore require a private interactive terminal.")
    secret = getpass.getpass("Portable backup passphrase (not saved): ").encode()
    if create and secret != getpass.getpass("Confirm backup passphrase: ").encode():
        raise StorageError("The backup passphrases did not match.")
    return secret


def main():
    if os.name != "nt":
        os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["setup", "run", "check", "secure", "backup", "restore"])
    parser.add_argument("--data-dir", type=Path, default=state_directory())
    parser.add_argument("--backup-dir", type=Path, help="New backup destination or existing restore bundle")
    args = parser.parse_args()
    try:
        directory = prepare_directory(args.data_dir)
        if args.action == "check":
            config = load_config(directory)
            print(f"Local configuration found. Data directory: {directory}")
            print("App token configured." if config.app_token.startswith("xapp-") else "Setup is incomplete.")
            require_secure_profile(directory, config.database_key)
            print("Protected local credential format; no plaintext legacy SQLite files detected.")
            return
        with instance_lock(directory):
            if args.action == "setup":
                setup(directory)
            elif args.action == "secure":
                secure_storage(directory)
                print("Local storage encrypted and verified. No Slack connection was opened.")
            elif args.action == "backup":
                if not args.backup_dir:
                    parser.error("backup requires --backup-dir pointing to a new directory")
                config = load_config(directory)
                require_secure_profile(directory, config.database_key)
                portable_backup(
                    directory / "tasks.db",
                    args.backup_dir,
                    _settings_values(config),
                    _backup_passphrase(True),
                )
                print("Encrypted portable backup verified. Keep its passphrase separately.")
            elif args.action == "restore":
                if not args.backup_dir:
                    parser.error("restore requires --backup-dir pointing to an existing bundle")
                recover_into(args.backup_dir, directory, _backup_passphrase(False))
                print("Encrypted backup restored to this separate profile. No Slack connection was opened.")
            else:
                run(directory)
    except KeyboardInterrupt:
        print(f"{NAME} stopped. Saved tasks will be here when you restart.")
    except SlackApiError as error:
        print(
            f"Slack refused the connection ({error.response.get('error', 'slack_error')}). Check app settings and tokens."
        )
        raise SystemExit(1) from None
    except (LocalError, StorageError) as error:
        print(str(error))
        raise SystemExit(1) from None
    except Exception:
        # Do not print third-party exceptions, request bodies or secret configuration.
        print(
            f"{NAME} could not start. Check setup, the saved encryption key, and whether another copy is running."
        )
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
