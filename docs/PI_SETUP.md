# Raspberry Pi and Linux private pilot

Use the [Linux / Raspberry Pi quickstart](../INSTALL.md#linux--raspberry-pi) to install automatically into an isolated environment, configure your own private Slack app and test it with fictional data. The local runner uses outbound Socket Mode, no public server or inbound firewall port. A 64-bit Linux OS, Python 3.11–3.14, venv support and Internet access are required.

Run under a dedicated, non-root account. Install code in a private source folder such as `$HOME/tinyLabRat`; keep the default state path `$HOME/.local/share/tinylabrat` outside the code. For a separate test instance pass `--data-dir "$HOME/.local/share/tinylabrat-pilot"` consistently on every command. Never reuse the same Slack app with two independent live profiles.

## Install and verify

From the source directory:

```bash
bash scripts/setup-linux.sh --install
bash scripts/setup-linux.sh --check
```

The script creates `.venv`, installs fixed security-reviewed installer/build tools, installs runtime dependencies through PyPI, checks exact security-sensitive dependency versions, validates the SQLCipher driver and the local CLI help. It never connects to Slack, edits system Python or installs a boot service. Optional developer tests are `bash scripts/setup-linux.sh --test`; fictional fixtures only, external PostgreSQL disabled. Headless Linux does not require Tk; the two Windows setup-wizard tests skip when `tkinter` is unavailable. Install your distribution's optional Python Tk package only if you intentionally want to exercise those GUI-module tests. Actual hardware, dependency resolution and package advisory status need separate acceptance.

Follow [Slack app setup](../INSTALL.md#create-your-private-slack-app) once. Then use the interactive local commands, with your private tokens and a strong storage passphrase entered in hidden prompts:

```bash
.venv/bin/python -m tinylabrat.local setup
.venv/bin/python -m tinylabrat.local check
.venv/bin/python -m tinylabrat.local run
```

`check` and `run` each request the storage passphrase when started; `check` does not contact Slack. Test Home, action items, reminders, network interruption/reconnection and persistence in the approved test workspace. Stop the foreground bot with Ctrl+C before an update, backup or host transfer.

## Unattended operation (advanced)

First pass foreground, hardware-security and backup/restore acceptance. A strong unlock passphrase stored on the same unencrypted SD card is not independent protection; a host-bound systemd secret alone does not protect against full-card theft. Continue manual passphrase entry after each reboot unless you have an independently protected unlock credential with an approved operator. See [storage security](STORAGE_SECURITY.md).

The example service [scripts/tinylabrat.service.example](../scripts/tinylabrat.service.example) is not enabled by the installer. The operator can review it, replace `USERNAME`, verify that its working directory and state path match the correct release/profile, and provision its independently protected `tinylabrat-unlock` credential. The sample uses non-root execution and validates via `systemd-analyze verify`. Only after this has been approved and tested, a host administrator can install the reviewed unit and run:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now tinylabrat.service
systemctl status tinylabrat.service
journalctl -u tinylabrat.service -n 30
```

Verify Slack integration separately; a green service status alone does not prove connectivity. Test restart, boot, disconnect/reconnect and a recoverable encrypted backup. For updates and rollback use [UPDATING.md](UPDATING.md). Never expose a public port or run two host instances with the same app. Use no PHI, participant IDs or sensitive records.
