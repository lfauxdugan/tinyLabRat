# Persistent design rules

Apply these rules to Home, setup, task forms, project views and notifications. They are evidence-informed design requirements, not claims that tinyLabRat has been validated with lab members. The [evidence register](DESIGN_RESEARCH.md) distinguishes research, accessibility standards, practitioner guidance and project decisions. Existing safety/authorization rules still apply.

## Layout and comprehension

**D01 — Give each screen a clear purpose.** Use one main heading, recognizable navigation and an obvious next action. Keep the selected project visible. Identify personal versus shared information. Remove duplicated headings, redundant zero counters and page-one-of-one labels. [E3, E5, E8]

**D02 — Make groups visible.** Place related text and its controls inside the same native group. Separate project progress, notes/roles and action items with clear boundaries and space. Use one boundary per group; avoid nested decorative borders or one continuous button-heavy stack. Grouping research supports this direction, not a particular card style. [E1]

**D03 — Design for recognition.** Show task title, assignee names, project and due/status information in a consistent order. Use persistent field labels, familiar language and verb-led controls. Users should not need to remember commands, interpret raw IDs or guess an icon's meaning. [E2, E3]

**D04 — Prioritize without hiding essential work.** Make the current task's main action visually prominent. Keep assigning, finding details and completing work easy to discover. Put infrequent settings/administration in secondary menus. One prominent primary action per decision area is a project default, not a universal numerical law. [E4, E8]

**D05 — Reveal details when needed.** Collapsed sections retain a useful summary and a clear expansion control. Task forms start with required information; advanced priority/reminder options open on request. Preserve entered values when revealing options. Do not hide current errors or required choices. [E4]

**D16 — Establish consistent visual hierarchy across screens.** Use equal-height native controls for peer navigation, an explicit selected state, one semantic level-one page heading and level-two list/section headings. Separate navigation, filters, data and actions in that order. Put controls with the content they modify; distinguish adjacent task rows with native dividers or another visible grouping. Treat undocumented alignment, font or spacing options as unsupported. Inspect actual client screenshots before asserting visual alignment or sizing.

**D17 - Use one shared Home design system.** Action Items and Project Dashboard use the same native level-one heading, one compact top Actions toolbar with two stable tab buttons, contextual project picker, and settings overflow, full-width titled containers with header divider and inset disclosure rows, and matching task rows. A single checkbox precedes each actionable title; Assigned to and Due use aligned native fields, followed by a separate Status row with trailing overflow; omit redundant channel and completion labels; use real dividers between tasks and avoid duplicate Add action item controls. Keep the selected top navigation button green; filters show selection with a check, ordinary add/edit/list/paging/disclosure controls use neutral Slack buttons, and danger styling is reserved for destructive confirmed actions. Do not use a green routine button just because it is available. Make changes to corresponding components together unless the user specifies otherwise; preserve unrelated design and behavior.

## Trust, control and motivation

**D06 — Show truthful feedback.** Distinguish pending, queued, saved, failed and completed states. Confirm a durable save without implying a queued Slack message was delivered. Keep errors beside the relevant input, explain recovery plainly, and preserve the user's work. [E3, E5]

**D07 — Make action scope explicit.** Put controls beside the content they affect. Before a broad assignment or destructive action, show who/what is affected. Keep permissions, audiences and irreversible effects visible before commitment. Clearly separate completing my part, completing the team's task, hiding completed items and deleting data. Offer Cancel and recovery/Undo where the underlying operation supports it; do not imply reversibility that does not exist. For a future bulk or consequential action, present a compact review of the affected items and before/after values before confirming; keep ordinary single-item completion one click with a clear saved confirmation. [E3, E5]

**D08 — Protect attention.** Refresh routine information quietly. Respect notification preferences and the chosen combined daily digest. Do not introduce per-edit DM streams, cosmetic unread indicators, urgency inflation or repeated celebrations. An explicit per-person opt-in may send one generic DM per new assignment instead of an Activity update; do not send another DM when a task is edited or completed. Notification studies support evaluating batching, not a claim that once daily is optimal for this lab. [E6]

**D09 — Encourage without pressure.** Completion feedback may be brief, warm and specific, such as “Your part is complete—nice work.” Keep it secondary to confirmation. Respect autonomy; avoid guilt, shame, coercive streaks, public rankings or fabricated urgency. If adding elaborate celebrations, provide control over them. Psychological theory informs this direction; the effect of our wording remains untested. [E7]

**D10 — Represent progress honestly.** Show current/goal values with clear units and named visits/populations. Do not add visit totals and label the result as distinct participants. A missing/zero goal is “No goal set,” not automatic 100% completion. Keep personal and team completion separate. Exact deadlines must be available when relative labels are ambiguous. [E3; project data-integrity decision]

## Accessibility and platform fit

**D11 — Use multiple understandable cues.** Pair color/emoji with text such as “High” or “Overdue.” Provide meaningful labels, logical keyboard order and usable focus/error states. Avoid hover-only actions, tiny icon-only targets and pictures of interactive text. Check long names, narrow layouts, light/dark themes and assistive use. Apply relevant WCAG criteria to app-controlled content without claiming control over Slack's entire client. [E3, E9]

**D12 — Verify Slack's actual rendering.** Use supported native components. Validate the exact payload and inspect the actual target surface before promising its appearance. Slack controls margins, widths and wrapping. Keep essential content available in any supported fallback; do not substitute a styled web mockup as proof. Preview access must follow the existing account/workspace approval boundaries. [E8; project verification decision]

**D13 — Keep interactions stable.** Use consistent names and control locations. Preserve form values and the user's browsing context during interaction; a background refresh should not silently change the project or interrupt editing. Validate what Slack preserves rather than assuming it. Startup presentation resets follow the agreed product behavior. [E3; project interaction decision]

## Review and evidence

**D14 — Measure useful work.** For substantial changes, evaluate finding a task, identifying assignees, assigning work, completing one's part, finding a note and updating a named recruitment visit. Compare task success, mistakes, help needed and clarity with the previous version. Use consenting users and fictional/aggregate data. Do not add tracking, read Slack history or contact lab members without authorization.

**D15 — Avoid psychology slogans.** Do not derive a universal menu/button limit from “7 ± 2,” choice overload or a single study. Do not claim a color, card, animation or praise message guarantees productivity or well-being. Record design choices as hypotheses until tested with the intended users. [E10]

For a material design change, record the affected D-rules, exact surface/payload, representative states checked, evidence level and unresolved limits. Check empty/typical/large lists, multiple assignees, long text, overdue work, missing goals, save failures and narrow wrapping. A small qualitative check can reveal problems; it does not establish a population-wide effect or accessibility certification.
