# Update, back up or move tinyLabRat

Keep your existing Slack app and encrypted data directory. **Never create another app merely to update code.** Releases contain source, not credentials or profile data. Do not run two independent copies of the same app.

## 1. Stop and protect the existing profile

Stop using Ctrl+C, or `sudo systemctl stop tinylabrat.service` if you have a reviewed Linux service. Make a portable encrypted stopped-state backup into a new directory on approved separate storage, following [STORAGE_SECURITY.md](STORAGE_SECURITY.md). If upgrading an old unencrypted installation, the explicit encryption migration must succeed first (`Secure-tinyLabRat.cmd` on Windows or `tinylabrat.local secure` on Linux). Leave the old release and backup intact; do not copy a database while running.

## 2. Prepare the updated code

Download the complete release ZIP from its trusted repository, verify its published SHA-256 if provided, and extract into a new folder. Separate folders make rollback easier. Do not overwrite the old source directory, copy a virtual environment between computers, or install a hidden update service.

**Windows:** Double-click `Start-tinyLabRat.cmd` in the new folder; the launcher checks/installs only required packages into a local isolated environment. It reuses the saved connection and data directory. If you want an offline readiness check first (no Slack), run `scripts/Launch-tinyLabRat.ps1 -Mode check` from PowerShell.

**Linux/Pi:** From the new folder run `bash scripts/setup-linux.sh --install` then `bash scripts/setup-linux.sh --check`. Start with the same profile path you used previously:

```bash
.venv/bin/python -m tinylabrat.local run
```

If a reviewed systemd service starts the old release directory, stop it, update only its `WorkingDirectory`/`ExecStart` to the new source directory and keep its existing state path, then validate the unit, reload and start. Retain current key-protection practices. See [Pi setup](PI_SETUP.md).

## 3. Verify and roll back if needed

Confirm the startup version, Slack identity, Home, project permissions and saved tasks in the approved workspace. Check package advisories, backup restoration and operating-system security on every rollout. If the update fails, stop it and keep the original data/backup. Do not overwrite an existing profile during restore. A downgrade may not support a migrated database: restore the pre-update encrypted backup into a new empty profile first and use the corresponding previous code version; never run both profiles. Restart the existing app only after the backup and correct profile are verified.

## 4. Move to another host or rotate keys

Use the portable encrypted recovery workflow instead of copying platform-specific credential envelopes or live files. Test recovery into a new destination profile and stop the original instance before connecting the new one. Keep the recovery passphrase in a separate protected location.

For existing Slack app changes: use `Setup-tinyLabRat.cmd → Update existing Slack app` to identify the exact saved app. Change the Slack manifest only when the release documents a necessary permissions or event-setting change; the current private manifest requires no additional scopes. Reinstall only if required by Slack. Never rotate or revoke credentials solely to fix a startup issue; use the existing connection or the authorized recovery process. Read [storage security](STORAGE_SECURITY.md) and [Slack security](../SECURITY.md).
