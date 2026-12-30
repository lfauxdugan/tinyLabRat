# Mobile use and verification

Use tinyLabRat inside Slack on iPhone or Android. The bot still runs on the connected host, which must stay awake and online. Initial setup and Python run on that host; a separate phone installation of tinyLabRat is not needed.

1. Open the existing workspace in Slack on your phone.
2. Find **tinyLabRat** under apps/search and open **Home**.
3. Choose **Action Items** or **Project Dashboard**.

## What this update checks and changes

- Build 2026.12.29.24 uses native Assigned to/Due fields with labels and values in their own columns, a Status row with trailing overflow, and leading title checkbox. Slack wraps fields on narrow clients; two-task cards respect its ten-child limit. Installed-client visual acceptance remains pending.

- Build 2026.12.29.23 puts the native completion checkbox before the task title, followed by details and overflow. Long titles remain visible in details, with dividers between rows and three-item compact card pages. There is one Add action item per personal screen. Actual mobile rendering is pending.

- Build 2026.12.29.22 consolidates both tabs into one native Actions toolbar with project picker when relevant and settings overflow last. It retains the large page title; Slack wraps controls on narrow clients. No isolated blank rows. Installed-client visual testing is pending.

- Pilot build 2026.12.29.20 uses matching headers, settings and cards across Action Items and Project Dashboard. Both use neutral disclosure/create/edit controls and green selected main navigation, with selected filters checked. Slack App Home is per user, not per device; one Slack account shares its selected tab across desktop and phone, while different users have independent navigation. Installed-client acceptance remains pending.

- Pilot build 2026.12.29.19 uses one text block for short expanded note title/body, a label-free project picker, indented visit rows with trailing current-milestone stars, and the same cards and disclosure controls. Actual device spacing needs visual acceptance.

- Pilot build 2026.12.29.18 restores the same native level-one title as My Action Items, with a separate full-width project-selector section. Every Project Dashboard overview card has consistent right-side subsection disclosure buttons; note rows open independently inside a single Project notes card. Current Milestone is a separate preview with a legend in expanded visits. Slack controls accessory positioning and mobile wrapping; installed-client rendering remains unverified.

- Pilot build 2026.12.29.17 uses a single full-width Section for the dashboard title and selector accessory. Recruitment again has a separate bordered header, compact focus summary and right-side disclosure button; Action items is a native collapsible card with its own title and status subtitle, with a Project notes header card followed by individually collapsed notes. Slack owns mobile wrapping and desktop accessory positioning; installed .17 rendering is not yet verified.

- Pilot build 2026.12.29.16 restores the same native Container disclosure arrow to every dashboard card. Project notes are individually collapsed, with Add note beside the heading. Native recruitment title carries a compact focus summary; expanded population groups mark all selected goals. The selector is a Section accessory anchored to the far-right header cell, while settings are on the navigation row. Slack handles mobile stacking.

- Pilot build 2026.12.29.15: Manage Project includes Add section, Edit section and danger-confirmed Delete section for all section types, with controls before section details. Actual native dialog and mobile wrapping require installed-client acceptance.

- Pilot build 2026.12.29.14 removes the repetitive Home privacy/Shared with lines, retains no-PHI notices before data entry, and positions the project selector/tools in an end-aligned native layout cell alongside the page title. Slack stacks the title then controls on mobile; the fallback keeps both accessible as Section accessories.

- Pilot build 2026.12.29.13 defaults all overview project/task/note/recruitment/collection groups closed. Ordinary cards use Slack native disclosure arrows; recruitment and notes use explicit compact arrow controls so their content and collapsed previews update privately. Project picker intersects independently paginated bot and viewer memberships; never reads channel history. Native client controls display; old-client fallback shows retained content if container rendering is unsupported.

- Pilot build 2026.12.29.12 adds native small population subheadings and indented rich-text visit lists. The detail editor uses individually editable compact rows. Long lists use a bounded structured rich-text fallback. Native Slack controls actual typography and wrapping.

- Pilot build 2026.12.29.11: Recruitment groups visits by population, one compact blue/neutral progress row with count and actual percentage per visit. Expanded card previews 12 visit goals; collapsed shows only focus, detail opens all populations and retains filters and edit controls. Slack controls narrow wrapping.

- Pilot build 2026.12.29.9: Recruitment uses full-width blue/neutral marks, a viewer-private Expand/Collapse visits toggle and focus-only compact summary. Shared focus milestones are edited with a saved form in Manage Project; the previous single focus survives migration. Native Slack controls wrapping on narrow phone screens.

- Pilot build 2026.12.29.8: wider progress bars, plain-title fallback for structured emoji, overflow anchored to task footer, and project dropdowns show verified shared memberships only. One shared focus milestone remains visible even when all visit goals collapse. Real mobile wrapping and native appearance still need acceptance.

- Pilot build 2026.12.29.4: personal unfinished assignments have a native Complete or Complete my part checkbox below their compact row. The overflow remains for details, start and blocker. Completed assignments move to Completed by me; unticking a stale control never reopens a saved completion.

- Pilot build 2026.12.29.3: actual completion uses a native success alert with plain-text fallback. Named recruitment progress and compact action-item detail metadata use Section fields; Slack controls column wrapping. Long titles and notes remain single-column.

- Pilot build 2026.12.29.2: default My Action Items shows expandable vertical project groups. Open, Assigned by me, and Completed by me are direct buttons. Large projects have a full-list action rather than hiding all projects behind a selector.
- Recruitment appears first in each Project Dashboard with actual current/goal bars for named populations and visits (never an aggregate unique-person total). Notes default to collapsed titled cards, with a confirmed Delete note action in the editing form. Colored emoji markers distinguish categories with text labels; Slack themes and native accessory placement remain client-controlled.
- Action item text has compact title, assignee and due/status lines. No custom CSS or unsupported accessory alignment is claimed. The native container fallback expands content on clients without container support.


- Add task and Add note appear before their lists in Home, including full project action items, so creation stays easy to discover even when lists are long. Open tasks explain how to use the existing task menu to report blockers and update personal status. The changes preserve the same underlying permissions, actions, reminders and data.

- Home uses a pair of native navigation buttons with an active state, followed by a level-one page heading. Slack wraps the navigation row on narrow screens. The mode buttons precede expandable project groups. The list has a level-two heading, task separators, and task actions below its rows. [Navigation layout](https://docs.slack.dev/reference/block-kit/blocks/layout-block/) · [Actions layout documentation](https://docs.slack.dev/reference/block-kit/blocks/actions-block/)
- Tasks show assignees, the date **and time**, with project/status on the same line as the deadline. Detailed task views remain available from the task menu.
- Home has one main heading. Single-page lists no longer show “Page 1 of 1.” Completed work remains in the task filter, with Clear completed available in the completed view.
- Task creation keeps Slack's native datetime picker. Current Slack documentation explicitly supports device-native mobile date/time pickers, so it has not been replaced based on older compatibility assumptions. The server stores the submitted UNIX timestamp rather than interpreting a phone's local date string. [Datetime picker documentation](https://docs.slack.dev/reference/block-kit/block-elements/datetime-picker-element/)
- Missing, cleared, expired, nonnumeric or out-of-range deadlines produce a field error. New everyone assignments are validated before being queued, so invalid deadlines do not silently close the form.
- Existing Home links include both workspace/app IDs and `tab=home`. Slack documents this URI scheme for iPhone and Android as well as desktop. The destination and actual app launch still need a real-device check. [Deep-link documentation](https://docs.slack.dev/interactivity/deep-linking/)
- Project section buttons have descriptive accessibility labels. Native Slack handles touch targets, wrapping and picker presentation; the app does not control every client-level accessibility behavior.

## Evidence level

| Check | Status |
| --- | --- |
| Current Slack documentation for native datetime picker, wrapping and mobile Home links | Reviewed |
| Exact production Home/form payloads validated with the Slack SDK | Passed |
| Long task titles, multiple assignees, all 17 items across pages, empty lists and deadline time visibility | Passed in offline fixtures |
| Task creation/retry, deadline correction, everyone assignment, advanced options, personal completion, project views and notification regression checks | Mocked automated checks; see VALIDATION.md for current totals |
| Touch interaction, actual wrapping, keyboards, screen reader and link opening in installed iOS Slack | Not tested on a physical device |
| The same checks in installed Android Slack | Not tested on a physical device |

Offline tests establish payload and application behavior, not pixel-accurate rendering, push notifications or complete mobile acceptance. Home now uses native cards on the project overview and personal task list. Installed phone rendering of these cards still needs a device check. If Slack rejects the card payload, the app retries using ordinary sections with the same controls. No live Slack test messages, settings changes, account creation, dependency changes or extra scopes were used for this work.

## Short real-phone check

Use fictional data in the approved existing test project; assign the first task to yourself to avoid unnecessary notifications to teammates.

1. Open Home from the existing hub/shortcut. Confirm the correct workspace and project.
2. Create a task with a due time. Open **Priority & reminders**, confirm earlier entries remain, then save. Check the displayed time against the picker.
3. Open details, acknowledge/start and complete your own task. Confirm personal versus team completion is clear.
4. In Project Dashboard, open a note and a recruitment population/visit. Confirm controls wrap, values remain readable and edits save.
5. Switch mode buttons/pages, open Completed by me and try its clear confirmation. Verify group data remains visible to the appropriate users.
6. Check dark mode, large text and keyboard/screen-reader navigation where available. Record the OS/Slack version and any clipped controls or incorrect link destinations.

If Home is missing, enable it on the verified existing app using [UPDATING.md](UPDATING.md). Do not create another app/workspace to resolve a mobile display issue. A stopped/asleep host will prevent fresh actions even though cached Home content may remain visible.
