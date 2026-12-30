"""Public, credential-free links and copy for private-app onboarding."""

import json
from pathlib import Path
from urllib.parse import urlencode

from .branding import COMMAND, NAME

ROOT = Path(__file__).resolve().parent.parent


def creation_url():
    manifest = json.loads((ROOT / "slack-manifest-local.json").read_text(encoding="utf-8"))
    return "https://api.slack.com/apps?" + urlencode(
        {"new_app": "1", "manifest_json": json.dumps(manifest, separators=(",", ":"))}
    )


PERMISSIONS = (
    "Slack will ask for: commands (the slash command), chat:write (bot messages), "
    "im:write (private hubs/reminders), pins:write (dashboard pins), users:read (basic member profiles to welcome people and exclude bots/deactivated accounts), and channels:read "
    "(public channel details/member IDs), plus groups:read (details/member IDs in joined private channels). Code uses channels you invite it to; channels:read "
    "can expose public-channel metadata more broadly. It does not request message history or admin access."
)

PI_NOTE = f"""May I pilot {NAME}, a Slack task/project bot, subject to our institution's requirements?
I will handle setup and run it on my computer; you do not need Python or connection keys.

It requests seven bot permissions: commands ({COMMAND}), chat:write (bot messages),
im:write (DM hubs/reminders), pins:write (dashboard), channels:read (public metadata/membership),
groups:read (joined private channel metadata/membership), and users:read (basic profiles, no email). No message-history or admin access, and no AI service.

Task/project entries are saved on my computer; task text and credentials use encrypted local storage. Slack receives information for display, and this is not end-to-end encryption.
Channel dashboards show summaries. I will use fictional test data until the required
security/privacy review confirms the workspace and bot are appropriate for our lab.
If approved, please review Slack's installation request and approve if acceptable.
"""
