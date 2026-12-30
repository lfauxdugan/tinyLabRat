# Install tinyLabRat

## Before you start

- Obtain the complete source ZIP and extract it into a folder on your computer. Do not run a launcher from inside the ZIP.
- Choose a Slack test workspace where custom apps are allowed. Check workplace/institution approval before using a real project.
- You will create **your own** Slack app and copy two tokens. The tokens are private credentials: paste only into local hidden prompts or fields; do not post them in Slack, email, chat or code.

## Windows

1. Double-click **Start-tinyLabRat.cmd** in the extracted folder. It prepares local Python and a private environment if needed, then opens the setup window. The first run may take a few minutes.
2. **Add to Slack**: click **Copy settings & open Slack**, choose **Paste a manifest**, paste the supplied settings, select the correct workspace and create the app. Follow the [Slack steps](#create-your-private-slack-app) below to install it; if approval is required, wait for that approval.
3. **Paste two keys**: copy the Bot User OAuth Token (`xoxb-`) and App-level Token (`xapp-`) from your app settings. Paste them into the corresponding hidden fields and select **Connect**.
4. **Start bot**: select **Start bot**. Invite `@tinyLabRat` to the project channel; choose the app's Home tab and create a fictional action item. Keep the console open and the computer online.

Next time, double-click **Start-tinyLabRat.cmd**. Use `Setup-tinyLabRat.cmd` to review the saved connection. Once a connection exists, select the existing app instead of creating another one. For more details read [the setup wizard guide](docs/LOCAL_SETUP.md).

## Linux / Raspberry Pi

Use a dedicated non-root account, 64-bit OS, Python 3.11–3.14, and `python3-venv`. For Raspberry Pi OS / Debian, install missing prerequisites via your approved package manager (Internet needed):

```bash
sudo apt update
sudo apt install python3-venv python3-pip
```

From the extracted `tinyLabRat` source directory, prepare an isolated environment:

```bash
bash scripts/setup-linux.sh --install
```

Headless systems do not need a graphical desktop or Tk; optional Windows-wizard tests are skipped when Tk is unavailable. Create/install the Slack app using the next section. From the same directory, connect it once; the hidden prompts request the two tokens and a strong storage passphrase (minimum 16 characters). Save the passphrase in your own secure password manager, not on the Pi alongside its data.

```bash
.venv/bin/python -m tinylabrat.local setup
.venv/bin/python -m tinylabrat.local check
```

The check is local and does not contact Slack. Start in a foreground terminal:

```bash
.venv/bin/python -m tinylabrat.local run
```

Invite the bot in Slack and verify a fictional action item. Stop with Ctrl+C. Use the same `run` command to start next time; it requires your storage passphrase. Never copy a Windows `.venv`, settings file or live database to Linux. For a supported host's foreground, boot-service and recovery requirements see [the Pi/Linux guide](docs/PI_SETUP.md). Do not enable unattended startup until the secret can be protected independently from the data drive.

## Create your private Slack app

These steps are also available in the Windows wizard. See Slack's [official manifest setup](https://docs.slack.dev/app-manifests/configuring-apps-with-app-manifests) and [Socket Mode guide](https://docs.slack.dev/apis/events-api/using-socket-mode/).

1. At [Slack app management](https://api.slack.com/apps), select **Create New App → From an app manifest** and the intended workspace. Paste the JSON from [`slack-manifest-local.json`](slack-manifest-local.json). Review the app and its permissions. Do **not** use the separate hosted manifest. Keep distribution and token rotation disabled for this private-app version.
2. In **OAuth & Permissions**, choose **Install to Workspace**, or request approval if installation is restricted. Once installed, copy the **Bot User OAuth Token** (starts `xoxb-`).
3. In **Basic Information → App-Level Tokens**, generate one token with only the **connections:write** scope. It starts `xapp-`. Both token values belong in your local setup form or terminal hidden prompts; do not share them.
4. After the bot is running, invite it to the intended channel and select **tinyLabRat → Home**. Each authorized channel member can use the editor and assignment functions. If Home is unavailable, verify it is enabled in the existing app's App Home settings.

Do not add other scopes merely to troubleshoot. The manifest requests only `commands`, `chat:write`, `im:write`, `pins:write`, `channels:read`, `groups:read` and `users:read`. Public channel metadata may be available beyond joined channels; the application verifies membership before displaying project records. It does not request message history, file, email or administrator scopes.

## Updates, recovery and safety

Keep the same app, stop it, make an encrypted backup, then install the new code in a separate release folder. See [updates](docs/UPDATING.md) and [backup/restore](docs/STORAGE_SECURITY.md). Do not start two hosts against the same app.

Never enter PHI, participant IDs, participant-identifying data or confidential research records. This is a private self-hosted pilot, not institutional or Slack approval. See [privacy](PRIVACY.md) and [security](SECURITY.md).
