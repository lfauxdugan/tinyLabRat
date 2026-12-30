"""Private Socket Mode storage: SQLCipher and platform-protected credential envelopes.

No plaintext fallback for a configured encrypted profile. Never log keys, SQL or
credential content. This module only works with the explicitly selected profile.
"""

import base64
import ctypes
import getpass
import json
import os
import re
import secrets
import sys
from contextlib import closing
from pathlib import Path

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

FORMAT = "tinylabrat-protected-v1"
SQLITE_HEADER = b"SQLite format 3\x00"


class StorageError(ValueError):
    """A safe, actionable storage error without credentials or content."""


def private_directory(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    if os.name != "nt":
        if directory.stat().st_uid != os.getuid():
            raise StorageError("The data directory must belong to the dedicated bot account.")
        directory.chmod(0o700)
    return directory


def private_file(path):
    if path.is_symlink():
        raise StorageError("Unexpected symbolic link in local storage. Stop and review the profile.")
    if path.exists() and os.name != "nt":
        if path.stat().st_uid != os.getuid():
            raise StorageError("Local storage must belong to the dedicated bot account.")
        path.chmod(0o600)


def atomic_bytes(path, data):
    private_directory(path.parent)
    private_file(path)
    temp = path.with_name("." + path.name + "." + secrets.token_hex(8) + ".pending")
    try:
        with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        temp.replace(path)
        private_file(path)
    finally:
        temp.unlink(missing_ok=True)


def _dpapi(value, decrypt):
    """DPAPI CurrentUser, no UI and no machine-wide protection scope."""
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("data", ctypes.POINTER(ctypes.c_ubyte))]

    buf = (ctypes.c_ubyte * len(value)).from_buffer_copy(value)
    source = Blob(len(value), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    output = Blob()
    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    # CRYPTPROTECT_UI_FORBIDDEN, no CRYPTPROTECT_LOCAL_MACHINE.
    function = crypt.CryptUnprotectData if decrypt else crypt.CryptProtectData
    function.argtypes = [
        ctypes.POINTER(Blob),
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(Blob),
    ]
    function.restype = wintypes.BOOL
    if not function(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(output)):
        raise StorageError("Windows could not unlock this profile with the current Windows account.")
    try:
        return ctypes.string_at(output.data, output.size)
    finally:
        ctypes.memset(output.data, 0, output.size)
        kernel.LocalFree(output.data)


_cached_secret = None


def _unlock_secret(create=False):
    global _cached_secret
    if _cached_secret is not None:
        return _cached_secret
    # An approved systemd credential is an alternative to an interactive passphrase.
    # The operator must protect the external secret independently of the data media.
    credentials = os.environ.get("CREDENTIALS_DIRECTORY")
    if credentials:
        path = Path(credentials) / "tinylabrat-unlock"
        if not path.is_file():
            raise StorageError("The service unlock credential is missing.")
        value = path.read_bytes().rstrip(b"\r\n")
        if len(value) < 16:
            raise StorageError("Use an unlock credential of at least 16 bytes.")
        _cached_secret = value
        return value
    if not sys.stdin.isatty():
        raise StorageError("Unlock in a terminal or provide an approved systemd unlock credential.")
    first = getpass.getpass("tinyLabRat storage passphrase (not saved): ").encode()
    if len(first) < 16:
        raise StorageError("Use a strong storage passphrase of at least 16 characters.")
    if create and first != getpass.getpass("Confirm storage passphrase: ").encode():
        raise StorageError("The storage passphrases did not match.")
    _cached_secret = first
    return first


def _passphrase_cipher(secret, salt):
    if len(salt) != 16:
        raise StorageError("Invalid credential envelope.")
    key = Scrypt(salt=salt, length=32, n=2**16, r=8, p=1).derive(secret)
    return Fernet(base64.urlsafe_b64encode(key))


def protect_settings(path, values, create=False):
    raw = json.dumps(values, separators=(",", ":")).encode()
    if os.name == "nt":
        fields = {"method": "dpapi-current-user", "sealed": base64.b64encode(_dpapi(raw, False)).decode()}
    else:
        salt = secrets.token_bytes(16)
        key = _passphrase_cipher(_unlock_secret(create), salt)
        # Cache the actual unlocked passphrase for this process, not on disk.
        fields = {
            "method": "scrypt-fernet",
            "salt": base64.b64encode(salt).decode(),
            "sealed": key.encrypt(raw).decode(),
        }
    envelope = {"format": FORMAT, "configured": bool(values.get("app_token")), **fields}
    atomic_bytes(path, json.dumps(envelope, indent=2).encode())


def read_settings(path):
    private_file(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        # Legacy settings may be inspected by the operator's saved-app identification;
        # production run/setup will refuse to use them until explicitly secured.
        if "token_encryption_key" in data and "app_token" in data and "format" not in data:
            if "database_key" in data:
                raise StorageError("Database keys must never appear in plaintext settings.")
            return data
        raise StorageError("Unknown or damaged local credential format.")
    try:
        if data["method"] == "dpapi-current-user" and os.name == "nt":
            raw = _dpapi(base64.b64decode(data["sealed"], validate=True), True)
        elif data["method"] == "scrypt-fernet" and os.name != "nt":
            salt = base64.b64decode(data["salt"], validate=True)
            # Setup/upgrade may already have obtained and confirmed the secret.
            secret = _unlock_secret(False)
            raw = _passphrase_cipher(secret, salt).decrypt(data["sealed"].encode())
        else:
            raise StorageError("This protected profile is not portable to this operating system.")
        values = json.loads(raw)
        validate_key(values["database_key"])
        return values
    except StorageError:
        raise
    except Exception:
        raise StorageError(
            "Could not unlock the protected profile. Check the passphrase/account; no data was reset."
        ) from None


def validate_key(key):
    if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{64}", key):
        raise StorageError("The local database encryption key is missing or invalid.")
    return key


def cipher_driver():
    try:
        import sqlcipher3
    except ImportError:
        raise StorageError(
            "SQLCipher is required. Run the local dependency setup; plaintext fallback is disabled."
        ) from None
    return sqlcipher3


def plaintext_database(path):
    private_file(path)
    if not path.exists():
        return False
    with path.open("rb") as f:
        return f.read(len(SQLITE_HEADER)) == SQLITE_HEADER


def connect(path, key, *, existing=False, plaintext_source=False):
    """Never open an encrypted profile as regular SQLite or silently create a missing restore."""
    path = Path(path)
    private_directory(path.parent)
    private_file(path)
    if existing and not path.is_file():
        raise StorageError("The expected database is missing; restore it rather than creating empty data.")
    if not plaintext_source and plaintext_database(path):
        raise StorageError(
            "Legacy plaintext database detected. Stop the bot and run the storage encryption upgrade."
        )
    driver = cipher_driver()
    conn = driver.connect(str(path), check_same_thread=False, timeout=30)
    try:
        if not conn.execute("PRAGMA cipher_version").fetchone():
            raise StorageError("SQLCipher encryption is unavailable; the bot will not start.")
        if not plaintext_source:
            # Input restricted to 64 hex chars; raw 256-bit key (not a URL or log).
            conn.execute(f"""PRAGMA key = "x'{validate_key(key)}'" """)
        conn.execute("PRAGMA temp_store = MEMORY")
        conn.execute("PRAGMA secure_delete = ON")
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        private_file(path)
        return conn
    except Exception:
        conn.close()
        raise


def engine(url, key):
    parsed = make_url(url)
    if parsed.drivername != "sqlite" or not parsed.database or parsed.database == ":memory:":
        raise StorageError("Encrypted local storage requires a file-backed SQLite database.")
    path = Path(parsed.database)
    return create_engine(
        url,
        module=cipher_driver(),
        creator=lambda: connect(path, key),
        hide_parameters=True,
    )


def _clean_journals(path):
    for suffix in ("-wal", "-shm", "-journal"):
        if path.with_name(path.name + suffix).exists():
            raise StorageError(
                "A database journal remains. Stop every bot process and review the local profile."
            )


def _snapshot_signature(conn):
    # Include metadata and every row of every application table in a streamed digest.
    # SQLCipher export recreates the SQLite schema; row ordering is stable by rowid.
    import hashlib

    signature = hashlib.sha256()
    for name, sql in conn.execute(
        "SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ):
        signature.update(repr((name, sql)).encode())
        quoted = '"' + name.replace('"', '""') + '"'
        for row in conn.execute(f"SELECT * FROM {quoted} ORDER BY rowid"):
            signature.update(repr(tuple(row)).encode())
    return signature.digest()


def encrypted_snapshot(source, destination, key, *, legacy=False):
    """Export to a NEW encrypted file and verify all tables before returning."""
    source, destination = Path(source), Path(destination)
    if destination.exists() or destination.is_symlink():
        raise StorageError("Refusing to overwrite an existing encrypted recovery file.")
    if not source.is_file():
        raise StorageError("The source database is missing.")
    private_file(source)
    key = validate_key(key)
    try:
        with closing(connect(source, key, existing=True, plaintext_source=legacy)) as conn:
            # caller holds the instance lock and there are no active sessions
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
            if conn.execute("PRAGMA journal_mode=DELETE").fetchone()[0].lower() != "delete":
                raise StorageError("Could not close the database journal before encryption.")
            if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise StorageError("Source database integrity check failed; no replacement made.")
            expected = _snapshot_signature(conn)
            user_version = conn.execute("PRAGMA user_version").fetchone()[0]
            conn.execute(f"""ATTACH DATABASE ? AS sealed KEY "x'{key}'" """, (str(destination),))
            try:
                conn.execute("SELECT sqlcipher_export('sealed')").fetchone()
                conn.execute(f"PRAGMA sealed.user_version={int(user_version)}")
                conn.commit()
            finally:
                conn.execute("DETACH DATABASE sealed")
        private_file(destination)
        _clean_journals(source)
        _clean_journals(destination)
        if plaintext_database(destination):
            raise StorageError("Encryption verification failed; no replacement made.")
        with closing(connect(destination, key, existing=True)) as check:
            if (
                check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
                or _snapshot_signature(check) != expected
                or check.execute("PRAGMA user_version").fetchone()[0] != user_version
            ):
                raise StorageError("Encrypted recovery did not match the source; no replacement made.")
        with destination.open("r+b") as handle:
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        # This is a newly generated encrypted candidate, not user data.
        destination.unlink(missing_ok=True)
        raise


def encrypt_legacy_file(path, key):
    if not plaintext_database(path):
        return
    temp = path.with_name("." + path.name + "." + secrets.token_hex(8) + ".encrypted")
    try:
        encrypted_snapshot(path, temp, key, legacy=True)
        temp.replace(path)
        private_file(path)
    finally:
        temp.unlink(missing_ok=True)


def legacy_snapshots(directory):
    return sorted(Path(directory).glob("tasks.db.before-*-backup"))


def require_secure_profile(directory, key):
    if not key:
        raise StorageError(
            "Legacy storage must be encrypted first. Stop the bot and run Secure-tinyLabRat.cmd (or local secure on Linux)."
        )
    validate_key(key)
    directory = Path(directory)
    pending = directory / "settings.pending.json"
    if pending.exists() and read_settings(pending).get("database_key") != key:
        raise StorageError("An interrupted legacy settings file remains. Run the storage encryption upgrade.")
    for path in [directory / "tasks.db", *legacy_snapshots(directory)]:
        if plaintext_database(path):
            raise StorageError(
                "Unencrypted legacy storage remains. Run the explicit storage encryption upgrade first."
            )


def _recovery_cipher(passphrase, salt):
    if not isinstance(passphrase, bytes) or len(passphrase) < 16:
        raise StorageError("Use a strong backup passphrase of at least 16 characters.")
    return _passphrase_cipher(passphrase, salt)


def portable_backup(source, destination, values, passphrase):
    """Stopped-profile recovery bundle; no plaintext credential or database output."""
    destination = Path(destination)
    key = validate_key(values.get("database_key"))
    salt = secrets.token_bytes(16)
    cipher = _recovery_cipher(passphrase, salt)
    # Refuse to reuse any existing directory, even an empty one.
    try:
        destination.mkdir(mode=0o700)
    except FileExistsError:
        raise StorageError("Choose a new backup directory; existing backups are never overwritten.") from None
    database = destination / "tasks.db"
    encrypted_snapshot(source, database, key)
    envelope = {
        "format": "tinylabrat-recovery-v1",
        "salt": base64.b64encode(salt).decode(),
        "sealed": cipher.encrypt(json.dumps(values, separators=(",", ":")).encode()).decode(),
    }
    atomic_bytes(destination / "recovery.json", json.dumps(envelope, indent=2).encode())
    # A bundle without valid credentials is not considered a completed backup.
    if read_recovery(destination, passphrase) != values:
        raise StorageError("Recovery credentials did not match the original.")


def read_recovery(directory, passphrase):
    path = Path(directory) / "recovery.json"
    private_file(path)
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        if envelope["format"] != "tinylabrat-recovery-v1":
            raise StorageError("The recovery bundle format is not recognized.")
        cipher = _recovery_cipher(passphrase, base64.b64decode(envelope["salt"], validate=True))
        values = json.loads(cipher.decrypt(envelope["sealed"].encode()))
        validate_key(values["database_key"])
        return values
    except StorageError:
        raise
    except Exception:
        raise StorageError("Could not unlock the backup. Check its passphrase and integrity.") from None


def recover_into(source, destination, passphrase):
    """Restore to a different EMPTY profile; never overwrite an existing installation."""
    source, destination = Path(source), Path(destination)
    if (
        (destination / "settings.json").exists()
        or (destination / "tasks.db").exists()
        or legacy_snapshots(destination)
    ):
        raise StorageError("Restore requires a new, empty profile. Existing data was not modified.")
    values = read_recovery(source, passphrase)
    key = values["database_key"]
    with closing(connect(source / "tasks.db", key, existing=True)) as check:
        if check.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise StorageError("The backup database failed verification.")
    private_directory(destination)
    # Write protected keys first so an interruption cannot strand a database without its key.
    # No Slack connection is made, even on a successful restore.
    protect_settings(destination / "settings.json", values, create=True)
    encrypted_snapshot(source / "tasks.db", destination / "tasks.db", key)
