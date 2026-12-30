# Windows guided setup

The [installation quickstart](../INSTALL.md#windows) covers the whole process. Run **Start-tinyLabRat.cmd** by double-clicking it in the completely extracted source folder. You do not need a separate Python download or a global Python install on a supported Windows computer: the launcher checks for compatible Python, prepares an isolated local environment, and verifies the required security package versions. If compatible Python is unavailable, it downloads the fixed Python installer from python.org, checks its SHA-256 and publisher, and installs for your Windows user only. Your organization may restrict this installation: ask its authorized IT operator if needed.

## Screen 1 — Add to Slack

Choose **Copy settings & open Slack**. The manifest is copied to the clipboard and Slack opens. Follow [Create your private Slack app](../INSTALL.md#create-your-private-slack-app). If your app already exists, choose **Already created the app? Connect it**. For requests, send the [approval note](PI_APPROVAL.md) only after reviewing it. The wizard does not send the note itself.

## Screen 2 — Connect

Paste the Bot User OAuth Token (`xoxb-`) and App-level connection token (`xapp-`, `connections:write` only) into the corresponding hidden fields. Select Connect. The setup verifies the bot's Slack identity and creates encrypted local storage. It does not connect a second workspace to an existing profile. If the check fails, recheck approval and token type in the intended Slack app, rather than creating a duplicate app.

## Screen 3 — Run

Select Start bot. Keep the terminal open and the computer awake; use Ctrl+C to stop. The next launch reuses the saved connection. In Slack, invite `@tinyLabRat`, open **Home**, and create a fictional action item. A new welcome DM may appear. For new Slack users, the Home tab contains both Action Items and Project Dashboard. Slack controls mobile wrapping and notification delivery.

## Later

The same **Start-tinyLabRat.cmd** launches the configured app. To verify installed packages without opening Slack, open PowerShell from the source directory and run:

```powershell
.\scripts\Launch-tinyLabRat.ps1 -Mode check
```

To review an already-connected app, use **Setup-tinyLabRat.cmd → Update existing Slack app**. Do not create a duplicate or change scopes unnecessarily. For Linux or Pi use the [headless commands](PI_SETUP.md), not the Windows GUI.

No PHI or confidential research information. Use an approved workspace; [privacy](../PRIVACY.md), [security](../SECURITY.md), [updates](UPDATING.md).
