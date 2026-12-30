# Troubleshooting and local setup details

Start with the [installation guide](../INSTALL.md). The local Socket Mode app does not require a web server, AI service or HTTP OAuth credentials. It operates only while the host software is running and connected to Slack.

## Common setup problems

| Problem | What to check |
| --- | --- |
| Windows launcher opens then stops | Extract the **whole** source folder; open the launcher from File Explorer. Check the error shown in the console. Python/package downloads may be restricted by organization policy; use the authorized IT process. Do not bypass it. |
| Slack requires app approval | Confirm the intended workspace and submit the ordinary approval request. Only an authorized approver can approve. Keep the same Slack app. |
| Token rejected | Copy the bot's Bot User OAuth Token (`xoxb-`) after installation and the app-level token (`xapp-`) with only `connections:write`, from the exact same app. Paste only into local hidden fields/prompts. Never paste tokens into an issue. |
| Home tab absent | Verify Home is enabled under the existing app's App Home settings, interactivity and Socket Mode are enabled, and the manifest includes app_home_opened, member_joined_channel and app_uninstalled. Use the supplied `slack-manifest-local.json`. |
| Project missing | Invite the bot to an active unshared channel you belong to. The channel picker is limited by both memberships. |
| Phone does not show an alert | Verify that the assignment appears in Action Items. The recipient can enable immediate private DM under Notification settings; they must opt in before a new assignment. Slack may delay or suppress mobile pushes according to its settings. |
| Storage shows legacy files or wrong passphrase | Stop, do not run Setup to replace keys; use the documented [storage encryption and recovery process](STORAGE_SECURITY.md). Restore a backup only to an empty new profile. |
| Another instance is running | Stop the other instance. Do not start two computers with the same Slack app and separate databases. |

## Verify and locate data

Windows: use `scripts/Launch-tinyLabRat.ps1 -Mode check` from PowerShell in the source directory. It prepares/verifies dependencies, not the live connection. The default profile is `%LOCALAPPDATA%\tinyLabRat`, outside the source folder. Setup and start use the profile's runtime path, recorded in `runtime.json`.

Linux: run `bash scripts/setup-linux.sh --check` from the source directory. It validates the environment and encrypted SQLite driver, without contacting Slack. The default profile is `$HOME/.local/share/tinylabrat`. Use `.venv/bin/python -m tinylabrat.local check` for the configured profile check, with your private passphrase. A `--data-dir` argument selects an alternative profile; use the same argument on setup, check, backup, restore and run as appropriate. See [Pi guide](PI_SETUP.md).

Local storage includes `tasks.db` (SQLCipher ciphertext), `settings.json` (OS/passphrase-protected keys), and `running.lock` (process lock). Do not upload or share them even though they are encrypted. Never sync the state folder or live database through a cloud drive. The portable backup procedure preserves data in a separately passphrase-protected bundle and requires a stopped instance.

## Availability, access and notification limits

You do not need the Slack desktop app running on the host, but tinyLabRat itself must be online. During downtime, commands may need to be retried after reconnect; saved tasks remain. Reminder delivery coalesces missed stages and daily digests do not replay all missed days. A crash near external delivery may still duplicate a Slack message: Slack and the local database are not one transaction.

Every member of an authorized project channel can assign tasks and edit project sections. Each assignee changes only their own progress. Private Home and project details still go through Slack, which controls display, caches and retention. Keep your own workspace/device security settings and use approved non-sensitive task information only.

For existing app updates, backups, restore and upgrades, use [UPDATING.md](UPDATING.md) and [STORAGE_SECURITY.md](STORAGE_SECURITY.md). Security reports must not include tokens, real task records, participant data or personal information.
