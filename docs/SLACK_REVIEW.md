# Official Slack documentation review

Reviewed December 14, 2026. These are design checks, not a Slack certification or Marketplace approval. No permissions have been requested from a Slack workspace by the development work itself; installing the manifest is the point where you review and grant scopes.

For the revised personal-use requirement, [Bolt Socket Mode](https://docs.slack.dev/tools/bolt-python/concepts/socket-mode/) supports commands and interactive payloads over an outbound WebSocket without a public HTTP URL. The private runner uses a manually installed bot token and an app token with only `connections:write`. This changes the personal setup, while preserving the HTTP/OAuth runtime for possible future hosting. [Slack's Socket Mode guide](https://docs.slack.dev/apis/events-api/using-socket-mode/) notes that Socket Mode apps cannot currently appear in the public Marketplace.

## Architecture and free-plan compatibility

- [Free-workspace usage limits](https://slack.com/help/articles/115002422943-Usage-limits-for-free-workspaces): up to ten custom/third-party apps, 90 days of visible message history, and deletion after one year (or shorter configured retention). A database-backed bot message/dashboard avoids dependence on paid Lists or workflows, but cannot override message retention.
- [Bolt Python OAuth](https://docs.slack.dev/tools/bolt-python/concepts/authenticating-oauth/): multi-workspace apps must securely store installation information. We use Bolt with a database-backed authorize callback and explicit FastAPI OAuth routes rather than the example filesystem installation store.
- [OAuth v2](https://docs.slack.dev/authentication/installing-with-oauth/): request bot scopes, bind and consume state, exchange codes with `oauth.v2.access`, persist encrypted tokens, use an HTTPS redirect URL. Do not request user scopes. Reinstalling adds permissions; reducing scopes may require revoking and reinstalling.
- [Request verification](https://docs.slack.dev/authentication/verifying-requests-from-slack/): validate the raw body using the signing secret and reject old timestamps. Bolt handles commands/actions; the explicit events ingress also validates before handling URL verification/uninstall.

## Methods and minimal scopes

| Scope | Methods used / reason |
| --- | --- |
| `commands` | Namespaced slash command |
| `chat:write` | `chat.postMessage`, [`chat.update`](https://docs.slack.dev/reference/methods/chat.update/) for bot-owned messages |
| `im:write` | [`conversations.open`](https://docs.slack.dev/reference/methods/conversations.open/) for private reminders |
| `pins:write` | [`pins.add`](https://docs.slack.dev/reference/methods/pins.add/), `pins.remove` for dashboards |
| `channels:read` | `conversations.info`, [`conversations.members`](https://docs.slack.dev/reference/methods/conversations.members/) to validate public project channel membership |
| `groups:read` | Verify joined private project channels and their members |
| `users:read` | [`users.info`](https://docs.slack.dev/reference/methods/users.info/) to exclude bots/deactivated profiles from everyone assignments; no email scope |

`views.open` uses the bot token for the command's short-lived trigger. No history, chat:write.public, email, admin or personal user-token scope is needed. Users explicitly invite the bot. Events are app_uninstalled and [member_joined_channel](https://docs.slack.dev/reference/events/member_joined_channel), which uses the existing channels:read scope for public channels and groups:read for private channels. Join events onboard each eligible member to a per-person DM hub, excluding bots/deactivated profiles via users:read. No unrelated message events are subscribed to.

The quiet DM-hub runtime updates one message via [chat.update](https://docs.slack.dev/reference/methods/chat.update/) and opens private detail/form modals. It does not assume edits deliver new notifications. A new short chat.postMessage digest is used at most once per 24 hours, subject to user Slack preferences. No automatic per-task ephemeral messages are sent. Historical [ephemeral messages](https://docs.slack.dev/reference/methods/chat.postEphemeral/) cannot be removed or updated with normal message timestamps; dismiss/reload them. [Multi-user selectors](https://docs.slack.dev/reference/block-kit/block-elements/multi-select-menu-element/) still support multiple assignees. The manifest enables the Messages tab of [App Home](https://docs.slack.dev/surfaces/app-home/); the Home tab is now implemented with views.publish, a per-user opening event, and the same tenant/task controls.

[Rate limits](https://docs.slack.dev/apis/web-api/rate-limits/) apply per method/workspace; delivery jobs persist retry timing from HTTP 429 Retry-After. The app avoids `conversations.history` and `conversations.replies`, so distribution-specific restrictions on those methods do not affect task storage. Interactive Slack requests have a short acknowledgment deadline: remote membership validation can still time out under slow/rate-limited conditions; use a small test channel for the pilot.

## Distribution and eventual publication

[App lifecycle and distribution](https://docs.slack.dev/app-management/distribution/) distinguishes internal, unlisted and Marketplace installs. An undistributed app works only in its associated workspace. A second-workspace install of the same app requires OAuth and enabling distribution. Unlisted distribution can support pilots; commercial distribution should go through Marketplace review. A public GitHub repository is separate from Slack distribution and has not been created.

Future public release needs live multi-workspace testing, support/contact URLs, operator-specific privacy and retention commitments, an installation site, operational monitoring, and review against the then-current [Slack Marketplace requirements](https://docs.slack.dev/slack-marketplace/). Those are deferred for the private app. Do not claim Marketplace approval or activate distribution from these files.
