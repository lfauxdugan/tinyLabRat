import json
import os
import secrets
import sqlite3
from contextlib import closing
from unittest.mock import Mock

import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select

from tinylabrat.local import (
    LocalDatabase,
    LocalSettings,
    configure_local,
    load_config,
    migrate,
    run,
    secure_storage,
)
from tinylabrat.models import ProjectSection, Task, Workspace
from tinylabrat.storage import (
    FORMAT,
    SQLITE_HEADER,
    StorageError,
    _passphrase_cipher,
    connect,
    encrypted_snapshot,
    plaintext_database,
    protect_settings,
    read_settings,
    require_secure_profile,
)

MARKER = "fictional-private-project-content"


@pytest.fixture(autouse=True)
def secret(monkeypatch):
    # Windows performs actual current-user DPAPI round trips.
    # Linux fixtures use an in-memory fictional unlock secret, not a host credential store.
    monkeypatch.setattr("tinylabrat.storage._unlock_secret", lambda *args: b"test-fictional-passphrase")


def legacy(tmp_path):
    config = LocalSettings(
        database_url="sqlite:///" + (tmp_path / "tasks.db").as_posix(),
        token_encryption_key=Fernet.generate_key().decode(),
        app_token="xapp-fictional",
        _env_file=None,
    )
    (tmp_path / "settings.json").write_text(
        json.dumps({"token_encryption_key": config.token_encryption_key, "app_token": config.app_token})
    )
    migrate(config)
    path = tmp_path / "tasks.db"
    # Build fixture values in a real application schema, using no actual workspace.
    with closing(sqlite3.connect(path)) as db:
        db.execute(
            "INSERT INTO workspaces(id, token, bot_id, owner_id, installed_at) VALUES (?, ?, ?, ?, ?)",
            ("T1", "fictional-encrypted-token", "UBOT", "UOWNER", 1),
        )
        db.execute(
            "INSERT INTO dashboards (team_id, channel_id, refreshed_at, pinned) VALUES (?, ?, ?, ?)",
            ("T1", "C1", 0, 0),
        )
        db.execute(
            "INSERT INTO project_sections (id, team_id, channel_id, title, kind, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            ("fake-section", "T1", "C1", "Fictional", "freeform", MARKER, 1),
        )
        db.commit()
        with closing(sqlite3.connect(tmp_path / "tasks.db.before-freeform-backup")) as old_backup:
            db.backup(old_backup)
    return config


def assert_sealed(path, key):
    assert not plaintext_database(path)
    raw = path.read_bytes()
    assert not raw.startswith(SQLITE_HEADER)
    assert MARKER.encode() not in raw
    with closing(sqlite3.connect(path)) as unkeyed:
        with pytest.raises(sqlite3.DatabaseError):
            unkeyed.execute("SELECT * FROM sqlite_master").fetchall()
    with pytest.raises(Exception):
        connect(path, secrets.token_hex(32), existing=True)
    with closing(connect(path, key, existing=True)) as db:
        assert db.execute("PRAGMA cipher_version").fetchone()
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]


def test_new_profile_encrypted_before_any_network_write(tmp_path, monkeypatch):
    c = Mock()
    c.auth_test.return_value = {"team_id": "T1", "bot_id": "B1", "user_id": "UBOT"}
    monkeypatch.setattr("tinylabrat.local.WebClient", lambda **kw: c)
    configure_local(tmp_path, "xapp-fictional", "xoxb-fictional")
    cfg = load_config(tmp_path)
    disk = (tmp_path / "settings.json").read_text()
    assert json.loads(disk)["format"] == FORMAT
    assert cfg.app_token == "xapp-fictional"
    assert cfg.database_key not in disk and cfg.token_encryption_key not in disk
    assert "xapp-fictional" not in disk and "xoxb-fictional" not in disk
    assert_sealed(tmp_path / "tasks.db", cfg.database_key)
    db = LocalDatabase(cfg.database_url, cfg.database_key)
    try:
        with db() as session:
            assert session.get(Workspace, "T1") is not None
    finally:
        db.engine.dispose()


def test_legacy_upgrade_and_backups_preserve_data_and_are_idempotent(tmp_path):
    cfg = legacy(tmp_path)
    path = tmp_path / "tasks.db"
    assert plaintext_database(path)
    with pytest.raises(StorageError):
        run(tmp_path)  # refuses plaintext before any Slack connection
    secure = secure_storage(tmp_path)
    assert secure.token_encryption_key == cfg.token_encryption_key
    assert secure.app_token == cfg.app_token
    assert secure.database_key
    for name in ["tasks.db", "tasks.db.before-freeform-backup", "tasks.db.before-encryption-backup"]:
        copy = tmp_path / name
        assert_sealed(copy, secure.database_key)
        with closing(connect(copy, secure.database_key, existing=True)) as db:
            assert db.execute("SELECT note FROM project_sections").fetchone() == (MARKER,)
    settings = (tmp_path / "settings.json").read_bytes()
    original = path.read_bytes()
    assert secure_storage(tmp_path).database_key == secure.database_key
    assert (tmp_path / "settings.json").read_bytes() == settings
    assert path.read_bytes() == original
    db = LocalDatabase(secure.database_url, secure.database_key)
    try:
        with db() as session:
            assert session.scalar(select(ProjectSection)).note == MARKER
            assert session.scalars(select(Task)).all() == []
    finally:
        db.engine.dispose()


def test_wrong_key_or_unprotected_key_fails_closed(tmp_path):
    key = secrets.token_hex(32)
    path = tmp_path / "tasks.db"
    with closing(connect(path, key)) as db:
        db.execute("CREATE TABLE test (value TEXT)")
        db.execute("INSERT INTO test VALUES (?)", (MARKER,))
        db.commit()
    original = path.read_bytes()
    with pytest.raises(Exception):
        connect(path, secrets.token_hex(32), existing=True)
    assert path.read_bytes() == original
    path2 = tmp_path / "settings.json"
    path2.write_text(json.dumps({"database_key": key, "app_token": "", "token_encryption_key": "fixture"}))
    with pytest.raises(StorageError, match="plaintext"):
        read_settings(path2)
    with pytest.raises(StorageError):
        require_secure_profile(tmp_path, None)


def test_encrypted_snapshot_recovery_and_no_overwrite(tmp_path):
    key = secrets.token_hex(32)
    path, backup = tmp_path / "tasks.db", tmp_path / "backup.db"
    with closing(connect(path, key)) as db:
        db.execute("CREATE TABLE test (value TEXT)")
        db.execute("INSERT INTO test VALUES (?)", (MARKER,))
        db.commit()
    encrypted_snapshot(path, backup, key)
    assert_sealed(backup, key)
    with closing(connect(backup, key, existing=True)) as db:
        assert db.execute("SELECT value FROM test").fetchone() == (MARKER,)
    original = backup.read_bytes()
    with pytest.raises(StorageError, match="overwrite"):
        encrypted_snapshot(path, backup, key)
    assert backup.read_bytes() == original


def test_passphrase_protection_authenticates_against_wrong_secret():
    salt = secrets.token_bytes(16)
    token = _passphrase_cipher(b"some-fictional-passphrase", salt).encrypt(MARKER.encode())
    assert MARKER.encode() not in token
    with pytest.raises(Exception):
        _passphrase_cipher(b"other-fictional-passphrase", salt).decrypt(token)


def test_settings_envelope_tamper_is_rejected(tmp_path):
    path = tmp_path / "settings.json"
    values = {
        "database_key": secrets.token_hex(32),
        "app_token": "xapp-fictional",
        "token_encryption_key": Fernet.generate_key().decode(),
    }
    protect_settings(path, values, create=True)
    assert read_settings(path) == values
    envelope = json.loads(path.read_text())
    sealed = envelope["sealed"]
    envelope["sealed"] = ("A" if sealed[0] != "A" else "B") + sealed[1:]
    path.write_text(json.dumps(envelope))
    with pytest.raises(StorageError):
        read_settings(path)


def test_portable_recovery_reencrypts_credentials_and_refuses_overwrite(tmp_path):
    from tinylabrat.storage import portable_backup, recover_into

    source = tmp_path / "source"
    source.mkdir()
    legacy(source)
    cfg = secure_storage(source)
    values = read_settings(source / "settings.json")
    backup = tmp_path / "new-backup"
    secret = b"fictional-backup-passphrase-123"
    portable_backup(source / "tasks.db", backup, values, secret)
    assert_sealed(backup / "tasks.db", cfg.database_key)
    raw = (backup / "recovery.json").read_bytes()
    assert cfg.database_key.encode() not in raw
    assert cfg.app_token.encode() not in raw
    with pytest.raises(StorageError, match="never overwritten"):
        portable_backup(source / "tasks.db", backup, values, secret)
    dest = tmp_path / "restored"
    with pytest.raises(StorageError, match="unlock"):
        recover_into(backup, dest, b"not-the-backup-passphrase")
    assert not dest.exists()
    recover_into(backup, dest, secret)
    restored = load_config(dest)
    assert restored.database_key == cfg.database_key
    assert restored.app_token == cfg.app_token
    assert_sealed(dest / "tasks.db", restored.database_key)
    with closing(connect(dest / "tasks.db", restored.database_key, existing=True)) as db:
        assert db.execute("SELECT note FROM project_sections").fetchone() == (MARKER,)
    before = (dest / "settings.json").read_bytes()
    with pytest.raises(StorageError, match="empty profile"):
        recover_into(backup, dest, secret)
    assert (dest / "settings.json").read_bytes() == before


@pytest.mark.skipif(os.name != "nt", reason="Starts with a real Windows DPAPI envelope")
def test_portable_windows_backup_can_rewrap_with_linux_envelope(tmp_path, monkeypatch):
    # DPAPI is real; the destination platform branch is simulated. This does not
    # establish actual ARM/Linux hardware or filesystem acceptance.
    from tinylabrat import storage

    source = tmp_path / "source"
    source.mkdir()
    legacy(source)
    cfg = secure_storage(source)
    source_envelope = json.loads((source / "settings.json").read_text())
    assert source_envelope["method"] == "dpapi-current-user"
    values = read_settings(source / "settings.json")
    backup = tmp_path / "backup"
    passphrase = b"fictional-recovery-passphrase-123"
    storage.portable_backup(source / "tasks.db", backup, values, passphrase)

    class SimulatedPosix:
        name = "posix"

        def getuid(self):
            return tmp_path.stat().st_uid

        def __getattr__(self, name):
            return getattr(os, name)

    monkeypatch.setattr(storage, "os", SimulatedPosix())
    destination = tmp_path / "linux"
    storage.recover_into(backup, destination, passphrase)
    envelope = json.loads((destination / "settings.json").read_text())
    assert envelope["method"] == "scrypt-fernet"
    assert storage.read_settings(destination / "settings.json") == values
    assert cfg.database_key.encode() not in (destination / "settings.json").read_bytes()
    assert_sealed(destination / "tasks.db", cfg.database_key)
    with closing(connect(destination / "tasks.db", cfg.database_key, existing=True)) as db:
        assert db.execute("SELECT note FROM project_sections").fetchone() == (MARKER,)


def test_interrupted_legacy_upgrade_keeps_key_and_can_resume(tmp_path, monkeypatch):
    legacy(tmp_path)
    from tinylabrat import local

    original = local.encrypt_legacy_file

    def stop_before_replacement(*args):
        raise OSError("fictional interruption")

    monkeypatch.setattr(local, "encrypt_legacy_file", stop_before_replacement)
    with pytest.raises(OSError):
        secure_storage(tmp_path)
    saved = load_config(tmp_path)
    assert saved.database_key
    assert plaintext_database(tmp_path / "tasks.db")
    with pytest.raises(StorageError):
        run(tmp_path)
    monkeypatch.setattr(local, "encrypt_legacy_file", original)
    assert secure_storage(tmp_path).database_key == saved.database_key
    assert_sealed(tmp_path / "tasks.db", saved.database_key)


def test_encrypted_schema_upgrade_has_encrypted_previous_revision(tmp_path):
    from alembic import command
    from alembic.config import Config

    from tinylabrat.storage import engine

    path = tmp_path / "tasks.db"
    cfg = LocalSettings(
        database_url="sqlite:///" + path.as_posix(),
        database_key=secrets.token_hex(32),
        token_encryption_key=Fernet.generate_key().decode(),
        _env_file=None,
    )
    migration = Config("alembic.ini")
    migration.attributes["database_url"] = cfg.database_url
    db = engine(cfg.database_url, cfg.database_key)
    try:
        with db.begin() as connection:
            migration.attributes["connection"] = connection
            command.upgrade(migration, "0012")
    finally:
        db.dispose()
    with closing(connect(path, cfg.database_key, existing=True)) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0012",)
    migrate(cfg)
    with closing(connect(path, cfg.database_key, existing=True)) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0013",)
    backup = tmp_path / "tasks.db.before-multiple-focus-backup"
    assert_sealed(backup, cfg.database_key)
    with closing(connect(backup, cfg.database_key, existing=True)) as con:
        assert con.execute("SELECT version_num FROM alembic_version").fetchone() == ("0012",)


def test_missing_key_with_existing_encrypted_database_does_not_overwrite_settings(tmp_path):
    config = legacy(tmp_path)
    secure_storage(tmp_path)
    path = tmp_path / "settings.json"
    original = json.dumps(
        {"token_encryption_key": config.token_encryption_key, "app_token": config.app_token}
    ).encode()
    path.write_bytes(original)  # fictional mismatched restore
    with pytest.raises(StorageError, match="key is missing"):
        secure_storage(tmp_path)
    assert path.read_bytes() == original
