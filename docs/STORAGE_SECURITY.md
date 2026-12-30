# Local storage encryption and recovery

This applies only to private Socket Mode, build 2026.12.29.10 and later. It is not HIPAA compliance, PHI authorization or proof that the host itself is secure. Use fictional test data and authorized non-sensitive, aggregate project coordination only.

## Existing Windows test profile

1. Stop the running bot using Ctrl+C. Do not run another copy at the same time.
2. Open `Secure-tinyLabRat.cmd` from the updated source. It verifies/installs missing dependencies including pinned SQLCipher, obtains the profile lock, and performs the one-time local migration without connecting to Slack. It must finish successfully before restart. The existing Windows account unlocks credentials through DPAPI; no new Slack keys or scopes are needed.
3. Start using `Start-tinyLabRat.cmd`. Confirm the updated build, saved tasks in the approved test workspace.

The upgrade seals the existing keys and app token first, keeps an encrypted pre-encryption recovery snapshot, converts the main database and recognized old version snapshots (`tasks.db.before-*-backup`), and compares the schema, row data and integrity before replacement. An interrupted upgrade can be retried using the same key. It never resets the profile. If there is a missing/damaged key, database, journal or old backup, stop and recover instead of creating a new profile. Conversion is not secure erasure of historical blocks, old copies outside the profile, backups, or cloud copies. Verify full-device encryption separately.

## New Windows or Linux installation

New setups create an encrypted database directly. Windows saves a DPAPI CurrentUser credential envelope with the database key, Fernet bot-token key and app-level token. Linux uses Scrypt + Fernet with a strong minimum-16-character storage passphrase; use a long random passphrase, never place it on the Pi's unencrypted card, in the repository or chat. Interactive CLI setup asks you to confirm it. Starting a fresh Linux process prompts for it; losing the passphrase without a portable backup can make the profile unrecoverable. The local runtime refuses to start with a legacy plaintext database/settings or recognized plaintext snapshots.

On Linux, after dependencies are installed, the offline explicit migration command is:

    .venv/bin/python -m tinylabrat.local secure --data-dir "$HOME/.local/share/tinylabrat-pilot"

For unattended operation, the example service expects a `tinylabrat-unlock` credential in systemd's CREDENTIALS_DIRECTORY (provided by LoadCredentialEncrypted). The credential must contain the same storage passphrase used during setup, independently protected and provisioned by the approved host administrator. Systemd host-only encryption on the same SD card is not equivalent to independent key protection; when the entire card is stolen, an external secret or suitable hardware-backed protection is needed. Do not enable automatic boot unless this tradeoff is resolved and tested. A normal non-root foreground launch can use the prompt instead.

## Stopped-state portable backups

The profile owner can use the same interpreter as the app, with the bot stopped. Choose a **new** directory on approved separate encrypted storage and a strong, separate recovery passphrase (minimum 16 characters). The command writes an encrypted SQLCipher snapshot and a Scrypt/Fernet-protected recovery envelope, not plaintext JSON or raw keys. It never overwrites backups. This is separate from automatic encrypted schema snapshots; there is no periodic backup scheduler.

    python -m tinylabrat.local backup --data-dir PROFILE --backup-dir NEW_BACKUP_DIRECTORY

### Windows operator example

From the source directory, after stopping the bot, choose an unused backup directory on approved separate encrypted storage (the path below is a placeholder):

```powershell
$profile = Join-Path $env:LOCALAPPDATA 'tinyLabRat'
$runtime = (Get-Content (Join-Path $profile 'runtime.json') -Raw | ConvertFrom-Json).python
& $runtime -m tinylabrat.local backup --data-dir $profile --backup-dir 'D:\SecureBackups\tinyLabRat-new'
```

The runtime path is read from the local launcher record, not the secret settings. Enter the new recovery passphrase in the hidden prompt, not on the command line. If you used a custom profile, substitute its actual path. Use an empty separate profile when restoring and stop the original before ever connecting the restored copy.

### Linux/Pi operator example

```bash
.venv/bin/python -m tinylabrat.local backup --backup-dir /path/to/separate/encrypted/storage/tinylabrat-new
```

Keep the recovery passphrase separate from the backup. If setup used `--data-dir`, include the same option on backup.

To test restoration, select a different, empty profile directory and supply the backup passphrase:

    python -m tinylabrat.local restore --data-dir EMPTY_PROFILE --backup-dir BACKUP_DIRECTORY

The restore verifies data and rewraps credentials for the destination OS/account; Linux asks for a destination storage passphrase. The commands do not connect to Slack. If a backup/restore fails, leave the original intact, inspect the result, and retry in a new directory. Never launch a restored instance while the original is running. For actual host migration, separate approval and acceptance testing are required. Keep the portable recovery passphrase separate from the bundle, in an approved password manager / recovery process. Test recovery before relying on it, and decide the backup schedule, retention and incident procedure with the lab's authorized operator.

An authorized Windows account or Linux process with the passphrase can access task content. Storage encryption cannot hide data from the running process, Slack, a compromised account, logs outside this app, or already copied plaintext. No PHI or participant-identifiable content is allowed. Optional PostgreSQL hosting is outside this change and requires its own verified storage encryption.
