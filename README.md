# tinyLabRat

**Keep lab projects moving, right inside Slack.** Assign action items, set due dates, track recruitment goals and share project notes. Self-host your own private Slack app for free; no separate cloud hosting account, external AI service or tinyLabRat subscription is required.

## Start here

Before installing: use a workspace where custom apps are allowed. Get the workspace/organization's approval if required. Use fictional data while testing.

| Your computer | Setup |
| --- | --- |
| **Windows** | Download the complete source ZIP, extract it, then double-click **Start-tinyLabRat.cmd**. Follow the three guided screens. |
| **Linux / Raspberry Pi (64-bit)** | Download and extract the source, then follow the [Linux quickstart](INSTALL.md#linux--raspberry-pi). |

The guided setup helps you create a Slack app using the supplied manifest, connect the two private Slack tokens, and run the bot. No separate app server or public web address is needed. Your workspace administrator may need to approve the app. Setup cannot bypass that requirement.

After starting the bot, invite **@tinyLabRat** to an approved project channel. Open its **Home** tab in Slack, choose **Action Items** or **Project Dashboard**, and add a fictional action item to confirm it works. Open Home on your phone too. Leave the host running; stop with Ctrl+C when needed.

**[Installation and Slack setup, step by step](INSTALL.md)** • **[Update or move to another computer](docs/UPDATING.md)** • **[Troubleshooting](docs/LOCAL_REFERENCE.md)**

## What you get

- Action items organized by project, including assignees, due dates, status and personal completion checkboxes.
- A shared Project Dashboard with configurable goals, progress, roles and notes; project members can edit it.
- Private Home and reminder preferences. New assignments request an Activity alert by default; each person can opt in to an immediate generic DM. Slack and device settings determine push delivery.
- Optional daily reminders and optional channel shortcut links; no automatic channel task-summary posts.

## Your data and your responsibilities

The local Socket Mode edition uses outbound TLS to Slack, a SQLCipher-encrypted local database, protected credentials and encrypted portable backups. Slack still receives information for display, may retain it, and controls client layout. Anyone authorized to use the running host or workspace may be able to access the information. This is not end-to-end encryption.

**Never enter protected health information (PHI), participant names/IDs, identifiable health or research records, or confidential research data.** Use aggregate, approved non-sensitive project information only. Always confirm workplace and research requirements independently before deployment. Do not run two hosts against the same Slack app and database profile.

This self-hosted pilot is not a Slack Marketplace-listed service, is not reviewed by Slack, and is not a certified or managed hosting product. Windows desktop installation and Linux/Pi installation have different requirements; actual platform and workspace acceptance remain necessary. Mobile rendering is controlled by Slack.

Read [Privacy](PRIVACY.md), [Security](SECURITY.md), [backup and recovery](docs/STORAGE_SECURITY.md), and [pilot readiness](docs/PILOT_READINESS.md).

## Developers

Use Python 3.11–3.14 and an isolated environment. Do not use a real Slack token or database in tests. See [contributing](CONTRIBUTING.md), [architecture](docs/ARCHITECTURE.md), [scope review](docs/SLACK_REVIEW.md) and [validation](docs/VALIDATION.md). The optional HTTP/OAuth/PostgreSQL implementation is experimental, needs separate security assessment, and is not part of the supported private Socket Mode path on this page.

License: [MIT](LICENSE).
