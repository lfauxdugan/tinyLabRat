# Pilot readiness and self-hosted release

## Release goal

A small, reliable Slack action-item and project-note tool, first validated in a private test workspace, then piloted in an approved lab workspace, then made available as a self-hosted open-source project. This is a draft acceptance plan, not a claim of deployment or approval.

Avoid redesigning the app or adding features before these acceptance checks. The Send to Odoo menu control is a read-only coming-soon preview only. Do not configure an alias in tinyLabRat, connect an external service, send an email or create external records unless the relevant project owner and institutional permissions explicitly authorize the integration. Use a single source of truth for action items; keep research protocols and processing/QC logs in their current approved systems. Shared notes should contain no participant records, PHI, identifiers, confidential research data, or private conversation excerpts.

## 1. Polish the core experience

The intended default journey is Home > Action Items or Project Dashboard. Keep this navigation, rather than adding more tabs. Onboard with one short explanation, then make three common actions obvious: add/assign a task (title, one accountable owner, due date), find/update my task, and find shared notes. Advanced priority/reminder options belong behind their existing secondary control. Keep recruitment and data-collection-role templates optional/beta during the pilot; an action-item app does not need duplicate research trackers.

Use the existing native controls and design rules. Check the following in the actual installed desktop and iOS/Android clients, with fictional tasks and a consenting tester:

- [ ] A first-time user finds Home, understands Action Items versus Project Dashboard, and finds the correct project without instructions.
- [ ] A user assigns a task to one eligible member with a due date; the assignee finds it, sees the deadline and status, and completes their own task.
- [ ] A user can immediately report a dependency/blocker using the existing task details or agreed update convention; avoid adding a new workflow until the pilot identifies a real gap.
- [ ] A user finds and edits an important note without navigating unrelated settings or templates.
- [ ] Team versus personal completion, clearing completed items and shared notes are unambiguous.
- [ ] Long titles, large text, dark mode, mobile date/time selection, save errors and filters remain usable.
- [ ] Routine task changes are quiet, notification preferences work, and reminders are not duplicated; actual Slack push/unread behavior is observed rather than assumed.
- [ ] A tester completes the first three core actions unassisted in a short session. Record task success, errors, and help needed; fix the highest-friction problems first.

The December 29 local candidate (view build 2026.12.29.1) moves creation controls above task/note lists and clarifies the existing task menu. The working Windows runtime was recovered, and 151 tests passed, 103 skipped; lint passed. Live mobile/client acceptance and Linux/ARM runtime validation remain outstanding. See VALIDATION.md, MOBILE.md and DESIGN_RULES.md.

## 2. Raspberry Pi hosting (proposed, not tested)

Use [PI_SETUP.md](PI_SETUP.md), the Linux setup script and the systemd example for the candidate workflow.

Prefer the existing single-process Socket Mode + SQLCipher-encrypted SQLite runtime for a small private pilot. The CPU architecture and installed OS/Python version need checking. This repository already has a POSIX file lock and default Linux data path; the Windows launcher is not required. Raspberry Pi OS with Python 3.11 or newer and a local virtual environment should be the first configuration to validate. Do not assume dependencies install on every ARM model or that a personal device is approved for workplace data.

The bot initiates its Slack connection outbound. No HTTP server, domain, paid cloud service, exposed inbound port or public OAuth app is necessary for Socket Mode.

After host approval and using a fresh **separate test Slack app/profile**, an operator could place a clean checkout at $HOME/tinyLabRat on the Pi under a dedicated non-root account. Example commands (review before use):

    cd "$HOME/tinyLabRat"
    python3 --version
    python3 -m venv .venv
    .venv/bin/python -m pip install -e '.[dev]'
    .venv/bin/python -m pytest -q
    .venv/bin/python -m ruff check .
    .venv/bin/python -m ruff format --check .
    install -d -m 700 "$HOME/.local/share/tinylabrat-pilot"

Ensure TEST_DATABASE_URL is unset for disposable SQLite/mocked tests. Only after the specific test workspace/app is approved, the operator runs:

    umask 077
    .venv/bin/python -m tinylabrat.local setup --data-dir "$HOME/.local/share/tinylabrat-pilot"

Enter both tokens only at the hidden interactive prompts. Do not copy live state, test credentials or databases into the repository, Slack or support chat. Never run two hosts against the same installation.

Candidate systemd **system** service (review, substitute the dedicated local user and absolute paths; do not install until approved):

    [Unit]
    Description=tinyLabRat private Slack pilot
    Wants=network-online.target
    After=network-online.target

    [Service]
    Type=simple
    User=REPLACE_WITH_DEDICATED_USER
    WorkingDirectory=/home/REPLACE_WITH_DEDICATED_USER/tinyLabRat
    ExecStart=/home/REPLACE_WITH_DEDICATED_USER/tinyLabRat/.venv/bin/python -m tinylabrat.local run --data-dir /home/REPLACE_WITH_DEDICATED_USER/.local/share/tinylabrat-pilot
    Restart=on-failure
    RestartSec=15
    KillSignal=SIGINT
    TimeoutStopSec=45
    UMask=0077
    NoNewPrivileges=true
    Environment=PYTHONUNBUFFERED=1

    [Install]
    WantedBy=multi-user.target

SIGINT follows the runner's existing KeyboardInterrupt and cleanup path. Confirm service syntax and runtime on the actual Pi; a process running is not evidence the bot is connected or reminders work.

- [ ] Install and run offline tests on actual target architecture; note dependency/version failures.
- [ ] Test service start, boot, shutdown/restart, network loss/recovery, and duplicate-instance rejection in the approved private test app.
- [ ] Verify tasks and reminders persist; exercise failure/retry without exposing secrets in logs.
- [ ] Verify SQLCipher and credential protection on actual host, decide independently protected unlock method, use encrypted portable stopped-state backup, test an isolated restore, and define retention/deletion. Review [storage security](STORAGE_SECURITY.md); no PHI.
- [ ] Identify the operator, what happens if the host is down, and how to roll back to the previous release. Never run another host simultaneously.

References: [Slack Socket Mode](https://docs.slack.dev/apis/events-api/using-socket-mode/), [Raspberry Pi OS/Python environments](https://www.raspberrypi.com/documentation/computers/os.html), [systemd service documentation](https://www.freedesktop.org/software/systemd/man/latest/systemd.service.html).

## 3. Small lab pilot

Obtain PI, institutional information security/research privacy and workspace-app approval for the exact workspace, host, permissions, retention and operator. Review PI_APPROVAL.md, SECURITY.md and PRIVACY.md. Do not use a personal Pi for institutional data unless approved. Use separate lab credentials/profile and a single agreed project channel. No participant information, PHI or sensitive study material. Leave experimental templates optional and channel posts off by default.

Once approved, pilot for two meeting cycles. Establish one authoritative action-item tracker during the trial; avoid requiring duplicate entry into Slack and other systems. Keep the existing meeting agenda for decisions and logs for QC. An example success measure is whether owners can independently find next tasks, meet or renegotiate dates, flag blockers early and find notes without the lead repeatedly chasing them. Record aggregate/task-level usability feedback only as approved; no surveillance. At the end, decide whether to retain the tool, streamline it or stop.

## 4. Free GitHub release

- [ ] Confirm code ownership and any university software-release requirements; do not publish workplace material or imply institutional endorsement.
- [ ] Verify the actual outgoing source and Git history contain no keys, tokens, real workspace IDs, private paths/notes, databases, backups or user data. Ignore rules alone are insufficient.
- [ ] Run clean-checkout CI and applicable Linux/Windows offline tests, with disposable PostgreSQL only if supporting that separate runtime.
- [ ] Add a concise fresh-install Windows and Linux/Pi guide, current scope list, clear onboarding examples, failure/recovery instructions, accurate support limits and privacy/security documentation. Existing MIT license is present; confirm authorization to release before tagging.
- [ ] Clearly label unverified platforms, self-hosting responsibilities and private beta limitations. Publish only the reviewed release after explicit approval.

Users can download the free source and create/host their own Slack app with their own keys. Socket Mode is not eligible for the public Slack Marketplace under the current Slack documentation; a Marketplace-listed app or centralized hosted service is a different future project and not required for a GitHub release. Do not add public hosting or a subscription.
