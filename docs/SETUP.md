# Private test workspace setup

**This is the optional HTTP/PostgreSQL path. For the current personal bot, use [LOCAL_SETUP.md](LOCAL_SETUP.md) and `slack-manifest-local.json` instead. You do not need an HTTPS tunnel or Docker for that mode.**

No public distribution or hosting is needed for your first workspace. Keep the app private while testing. Commands below run from this repository in PowerShell.

## 1. Prepare the local runtime

Install Docker Desktop with Docker Compose, or install PostgreSQL 17 and Python 3.11+ for the native path. Docker is not currently installed on the development computer used to create this project.

```powershell
Copy-Item .env.example .env
```

Do not overwrite an existing `.env`. Generate a Fernet key using the project virtual environment (dependencies must be installed first):

```powershell
.\.venv\Scripts\python.exe -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Put that value in `TOKEN_ENCRYPTION_KEY` in `.env`. Keep a secure backup; losing it makes installed tokens unreadable. Never commit `.env`. The sample database password is only for the private Compose development network; use a strong unique password for any eventual server.

## 2. Create your Slack developer app

1. Sign in to your new free test workspace. At [Slack app management](https://api.slack.com/apps), select **Create New App → From a manifest**, then select that workspace.
2. Import `slack-manifest.json`. Replace every `https://YOUR_HOST` with the HTTPS origin you will use for development. A tunnel can be established before the application starts, using whichever tunnel tool you already trust (for example, `ngrok http 8000` if ngrok is installed and configured). No Cloudflare account or permissions are needed by this project.
3. Review the seven scopes before installing. No extra scopes are needed. After installation and channel invitation, the bot introduces its reusable DM hub once per eligible member.

| Bot scope | Purpose | Resources covered |
| --- | --- | --- |
| `commands` | Receive the namespaced slash command | Commands users invoke for this app |
| `chat:write` | Post/update task and dashboard messages; send DMs | Messages sent by this bot in channels it joins and app DMs |
| `im:write` | Open a private conversation for assignment/reminders | DMs between this bot and task participants |
| `pins:write` | Optional pinned Home shortcuts and old dashboard retirement | Only the app's recorded pins in channels where it is a member |
| `channels:read` | Check public channel details and membership | Public channel metadata/member IDs; no message text/history |
| `groups:read` | Verify private project membership | Basic details and member IDs for private channels the bot has joined |
| `users:read` | Welcome channel members and exclude bots/deactivated accounts | Basic member profiles; no email scope |

4. Under **Basic Information → App Credentials**, copy the **Client ID**, **Client Secret** and **Signing Secret** into the matching `.env` entries. You do not need a hardcoded bot token or app-level token.
5. Set `PUBLIC_BASE_URL=https://your-tunnel-host` without a trailing slash. Optionally set `ALLOWED_TEAM_IDS=T0123456789` to restrict installations to your test workspace. Find the team ID in your workspace's `app.slack.com/client/T...` URL. This is a local allowlist, not a Slack permission.

## 3. Start the application and verify URLs

```powershell
docker compose up --build -d
docker compose ps
Invoke-RestMethod http://localhost:8000/healthz
```

Compose runs the migration before starting web and worker processes. Keep the tunnel pointing at `http://localhost:8000`. Slack must reach the HTTPS hostname, not localhost.

If Slack could not verify the event URL during app creation, finish verification now in app settings. Confirm:

- **OAuth & Permissions → Redirect URLs**: `https://your-host/slack/oauth_redirect`
- **Slash Commands → /tinylabrat → Request URL**: `https://your-host/slack/events`
- **Interactivity & Shortcuts**: enabled; request URL `https://your-host/slack/events`
- **Event Subscriptions**: enabled; request URL `https://your-host/slack/events`; bot events `app_uninstalled`, `member_joined_channel` and `app_home_opened`; enable the Home and Messages tabs under App Home.
- **Socket Mode**: off. **Token rotation**: off. **Org-wide deployment**: off.

If a temporary tunnel hostname changes, update `.env`, all four URL settings and restart `web` and `worker` using `docker compose up -d --force-recreate web worker`.

### Native alternative

Create a local PostgreSQL database and role, then set `DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/tinylabrat` in `.env`. URL-encode reserved password characters. Install dependencies as in README, then run:

```powershell
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\uvicorn.exe tinylabrat.app:create_app --factory --host 127.0.0.1 --port 8000 --no-access-log
```

In a second terminal, start the persistent reminder worker:

```powershell
.\.venv\Scripts\python.exe -m tinylabrat.worker
```

## 4. Connect your test workspace

Visit `https://your-host/slack/install` **in your browser**. This starts OAuth and stores the encrypted token. Select your test workspace, review the seven permissions above, then allow installation. Use this link even if Slack says the app is installed; Slack's install button alone does not populate this application's token store.

Create `#tinylabrat-test`, invite `/invite @tinyLabRat`, and add a second test member. Both members can assign tasks and edit projects without roles or passwords. Workspace-admin privileges are not requested or inferred.

## 5. Manual acceptance tests

1. After inviting the bot, expect one reusable DM hub per eligible channel member. Add the bot to a second channel with the same people; there should be no second welcome. Create a task from the hub or `/tinylabrat assign`; it should update the hub without new per-task messages.
2. As an assignee, click **Acknowledge**, **Start task**, then **Report blocker**. The DM card should update. An unrelated member cannot update the task. For a group, each person updates only their own progress.
3. As the installer, run `/tinylabrat dashboard`. Expect a pinned bot dashboard, with the blocked task and completion percentage. Run the command again: the same message should update.
4. Leave a task incomplete past its deadline. Reminder stages become pending notices and are batched into the next daily digest. The digest interval is at least 24 hours after the welcome/prior digest, subject to bot uptime and Slack preferences. No public/per-task reminder should be sent.
5. Complete it. Confirm the task message and dashboard update and the overdue view excludes it. Create another task and complete it before its deadline; no pending reminders should arrive. Select creator copies and daily reminders on a separate task if you want to test those choices.
6. Opening projects and editing tasks must create no channel dashboard or pin. In Home, use **Project Dashboard → Edit projects → Channel shortcut** to opt in to one pinned Home link. Task edits and restarts must not update/repost it. Turn it off to unpin it; save it again to restore a missing shortcut. Tracked legacy dashboard posts should be unpinned and shortened once. Pin failures such as channel restrictions are recorded as failed jobs.
7. Restart the worker before another deadline (`docker compose restart worker`). The persisted reminder should still arrive once. A task with a deadline over 24 hours away schedules the 24-hour reminder; use automated tests for fast timing checks rather than changing production clocks.
8. `/tinylabrat tasks` shows channel task controls; `/tinylabrat mine` shows assigned and delegated tasks. Note the current 10-item display limit.
9. Reinstall via `/slack/install`: existing tasks and owner should persist. Uninstall from Slack app settings: the signed uninstall event should delete that workspace's records. Reinstall starts a new dataset.

## 6. Optional second-workspace isolation test (deferred)

Do not enable distribution for the private pilot. Slack restricts an undistributed app to its associated workspace. Installing **the same app** into a second workspace therefore needs a separate decision to enable unlisted distribution. No such setting has been changed by this project.

If you later authorize that step: complete Slack's **Manage Distribution** requirements, enable distribution yourself, add both team IDs to `ALLOWED_TEAM_IDS`, restart the services, and visit `/slack/install` while selecting the second workspace. Assign different tasks in each; verify `tasks`, `mine`, dashboards and DMs never include the other workspace. An action using a task UUID from the other tenant must be denied. Uninstall the second workspace and verify the first remains intact. This is also covered by database tests. Creating a separate private Slack developer app in workspace two can test separate deployments without distribution, but does not verify the same app's multi-workspace OAuth flow.

## Operator tools

Use these on the machine/container with database access. Verify requester identity outside the application before exporting data. These operations require only this application's database, not Slack admin scopes. In-Slack functionality is available to every channel member; manager grants are retired.

```powershell
docker compose exec web python -m tinylabrat.admin retry-failed T0123456789
```

Native commands may use `.\.venv\Scripts\python.exe -m tinylabrat.admin` instead. To export from a container, write to `/tmp/export.json` with `export TEAM --output /tmp/export.json`, then `docker compose cp web:/tmp/export.json ./export.json`. Treat this file as sensitive and delete it when no longer needed. Export deliberately omits tokens and delivery internals.

`delete TEAM --confirm-team TEAM` permanently deletes that workspace's database records and cancels work. It does not remove Slack messages or uninstall the Slack app; uninstall it separately. Prefer uninstalling in Slack, which also revokes access. Do not use `docker compose down -v` unless you intend to destroy the entire development database.
