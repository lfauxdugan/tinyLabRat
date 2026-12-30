import json
import math
import time
from datetime import datetime, timezone

from .branding import NAME, UI_BUILD
from .service import COMPLETION_BANNERS, STATUSES, daily_digest_enabled, immediate_dm_enabled

STATUS_ICONS = {
    "not_started": "⚪",
    "acknowledged": "👀",
    "in_progress": "🔵",
    "blocked": "🚧",
    "completed": "✅",
}
PRIORITY_ICONS = {"low": "🟢", "normal": "🟡", "high": "🔴"}


def safe(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def section(text):
    return {"type": "section", "text": {"type": "mrkdwn", "text": text}}


def privacy_notice():
    """Show a visible reminder before entering project or task content."""
    return section(
        "*Privacy: Do not enter protected health information (PHI).* "
        "No participant names, IDs, or identifiable health data. Use aggregate counts only for recruitment."
    )


def feedback_block(message):
    """Use a native success alert only for a confirmed completion, not pending work."""
    if message in COMPLETION_BANNERS:
        return {"type": "alert", "level": "success", "text": {"type": "plain_text", "text": message}}
    return section(safe(message))


def button(label, action, value="", **extra):
    return {
        "type": "button",
        "text": {"type": "plain_text", "text": label},
        "action_id": action,
        "value": value,
        **extra,
    }


def header(title):
    return {"type": "header", "text": {"type": "plain_text", "text": title}}


def clear_completed_button():
    return button(
        "Clear completed",
        "hub_clear_completed",
        "clear",
        confirm={
            "title": {"type": "plain_text", "text": "Clear your completed list?"},
            "text": {
                "type": "plain_text",
                "text": "Hides your completed tasks from your personal list. Project history and teammates' tasks are kept.",
            },
            "confirm": {"type": "plain_text", "text": "Clear my list"},
            "deny": {"type": "plain_text", "text": "Cancel"},
        },
    )


def assignee_mentions(t, limit=20):
    mentions = ", ".join(f"<@{m.user_id}>" for m in t.members[:limit]) or f"<@{t.assignee_id}>"
    if len(t.members) > limit:
        mentions += f" and {len(t.members) - limit} others"
    return mentions


def task_blocks(t, viewer=None, show_personal_link=True):
    personal = next((m for m in t.members if m.user_id == viewer), None) if viewer else None
    status = personal.status if personal else t.status
    mentions = assignee_mentions(t)
    blocks = [
        {
            **section(f"*Action item:* {safe(t.title)}"),
            "fields": [
                {"type": "mrkdwn", "text": f"*Assignee(s):* {mentions}"},
                {
                    "type": "mrkdwn",
                    "text": f"*Due:* <!date^{int(t.due_at)}^{{date_short_pretty}} at {{time}}|deadline>",
                },
                {
                    "type": "mrkdwn",
                    "text": f"*{'Your status' if len(t.members) > 1 and personal else 'Status'}:* {STATUS_ICONS[status]} {STATUSES[status]}",
                },
                {"type": "mrkdwn", "text": f"*Priority:* {PRIORITY_ICONS[t.priority]} {t.priority.title()}"},
            ],
        },
        section(f"*Notes:* {safe(t.description) if t.description else 'None'}"),
    ]
    if len(t.members) > 1:
        blocks.append(
            section(
                f"*Team progress:* {sum(m.status == 'completed' for m in t.members)}/{len(t.members)} finished"
            )
        )
    elements = []
    if status != "completed" and (viewer is None or personal):
        elements = [
            {
                "type": "button",
                "text": {"type": "plain_text", "text": label},
                "action_id": f"status_{status}",
                "value": t.id,
            }
            for status, label in [
                ("acknowledged", "Acknowledge"),
                ("in_progress", "Start action item"),
                ("completed", "Mark complete"),
                ("blocked", "Report blocker"),
            ]
        ]
    if show_personal_link and viewer:
        elements.append(
            {
                "type": "button",
                "text": {"type": "plain_text", "text": "Action Items"},
                "action_id": "open_mine",
                "value": "active",
            }
        )
    if elements:
        blocks.append({"type": "actions", "elements": elements})
    return blocks


def personal_tasks_modal(items, user, page=0, mode="active"):
    mode = mode if mode in {"active", "completed", "delegated"} else "active"
    page_size = 6
    pages = max(1, math.ceil(len(items) / page_size))
    page = max(0, min(int(page), pages - 1))

    def option(label, value):
        return {"text": {"type": "plain_text", "text": label}, "value": value}

    choices = [
        option("Open action items", "active"),
        option("Completed by me", "completed"),
        option("Assigned by me", "delegated"),
    ]
    overdue = sum(t.due_at < time.time() for t in items) if mode != "completed" else 0
    blocked = sum(
        t.status == "blocked"
        if mode == "delegated"
        else any(m.user_id == user and m.status == "blocked" for m in t.members)
        for t in items
    )
    blocks = [
        section(
            f"{len(items)} {'completed' if mode == 'completed' else 'outstanding'}"
            + (f" · {overdue} overdue" if overdue else "")
            + (f" · {blocked} blocked" if blocked else "")
            + "\nAcross all your project channels."
        ),
        {
            "type": "actions",
            "elements": [
                {
                    "type": "static_select",
                    "action_id": "mine_filter",
                    "options": choices,
                    "initial_option": next(o for o in choices if o["value"] == mode),
                },
                {
                    "type": "button",
                    "action_id": "mine_refresh",
                    "text": {"type": "plain_text", "text": "Refresh"},
                    "value": str(page),
                },
            ],
        },
    ]
    if mode == "completed" and items:
        blocks.append({"type": "actions", "elements": [clear_completed_button()]})
    if not items:
        blocks.append(
            section("You're all caught up! 🎉" if mode == "active" else "No tasks to show here yet.")
        )
    for t in items[page * page_size : (page + 1) * page_size]:
        blocks.append({"type": "divider"})
        blocks.append(
            {"type": "context", "elements": [{"type": "mrkdwn", "text": f"Project: <#{t.channel_id}>"}]}
        )
        blocks.extend(task_blocks(t, user, show_personal_link=False))
    nav = []
    if page:
        nav.append(
            {
                "type": "button",
                "action_id": "mine_previous",
                "text": {"type": "plain_text", "text": "← Previous"},
                "value": str(page - 1),
            }
        )
    if page + 1 < pages:
        nav.append(
            {
                "type": "button",
                "action_id": "mine_next",
                "text": {"type": "plain_text", "text": "Next →"},
                "value": str(page + 1),
            }
        )
    if nav:
        blocks.append({"type": "actions", "elements": nav})
    blocks.append(
        {
            "type": "context",
            "elements": [{"type": "plain_text", "text": f"Page {page + 1} of {pages} · {len(items)} total"}],
        }
    )
    return {
        "type": "modal",
        "callback_id": "personal_tasks",
        "title": {"type": "plain_text", "text": "Action Items"},
        "close": {"type": "plain_text", "text": "Close"},
        "private_metadata": json.dumps({"page": page, "mode": mode}),
        "blocks": blocks,
    }


def hub_blocks(items, user, hub, name=NAME):
    """Compact reusable DM message; details/actions live behind each row's menu."""
    page_size = 8
    pages = max(1, math.ceil(len(items) / page_size))
    page = max(0, min(hub.page, pages - 1))
    hub.page = page
    overdue = sum(t.due_at < time.time() for t in items) if hub.mode != "completed" else 0
    count_label = {"completed": "completed", "delegated": "assigned by you"}.get(hub.mode, "outstanding")
    blocks = [
        header("Task Hub"),
        section(f"*{len(items)} {count_label}*   ·   {overdue} overdue"),
    ]
    if getattr(hub, "home_enabled", False):
        blocks.append(
            {
                "type": "context",
                "elements": [{"type": "mrkdwn", "text": "Open the *Home* tab above for the full Task Hub."}],
            }
        )
    if hub.banner:
        blocks.append(section(safe(hub.banner)))

    def option(label, value):
        return {"text": {"type": "plain_text", "text": label}, "value": value}

    choices = [
        option("Open action items", "active"),
        option("Completed by me", "completed"),
        option("Assigned by me", "delegated"),
    ]
    blocks.append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "static_select",
                    "action_id": "hub_filter",
                    "options": choices,
                    "initial_option": next(o for o in choices if o["value"] == hub.mode),
                },
                {
                    "type": "button",
                    "action_id": "hub_refresh",
                    "text": {"type": "plain_text", "text": "Refresh"},
                    "value": "refresh",
                },
                *([clear_completed_button()] if hub.mode == "completed" and items else []),
            ],
        }
    )
    blocks.append({"type": "divider"})
    if not items:
        blocks.append(
            section(
                "You're all caught up! 🎉"
                if hub.mode == "active"
                else "No unfinished tasks assigned by you. Choose *To do* for your own assignments."
                if hub.mode == "delegated"
                else "Nothing to show here yet."
            )
        )
        blocks.append({"type": "divider"})
    for t in items[page * page_size : (page + 1) * page_size]:
        m = next((m for m in t.members if m.user_id == user), None)
        status = m.status if m else t.status
        options = [option("View details", "details:" + t.id)]
        if m and status != "completed":
            options.extend(
                option(label, key + ":" + t.id)
                for key, label in [
                    ("acknowledged", "Acknowledge"),
                    ("in_progress", "Start action item"),
                    ("completed", "Mark complete"),
                    ("blocked", "Report blocker"),
                ]
            )
        row = section(
            f"*{safe(t.title)}*\n*Assigned to:* {assignee_mentions(t, limit=5)}\n"
            f"{STATUS_ICONS[status]} {STATUSES[status]} · {PRIORITY_ICONS[t.priority]} {t.priority.title()}\n"
            f"<#{t.channel_id}>  ·  Due <!date^{int(t.due_at)}^{{date_short_pretty}} {{time}}|deadline>"
        )
        row["accessory"] = {
            "type": "static_select",
            "action_id": "hub_task",
            "placeholder": {"type": "plain_text", "text": "Details / actions"},
            "options": options,
        }
        blocks.append(row)
        blocks.append({"type": "divider"})
    nav = []
    for key, label, target, show in [
        ("previous", "← Previous", page - 1, page > 0),
        ("next", "Next →", page + 1, page + 1 < pages),
    ]:
        if show:
            nav.append(
                {
                    "type": "button",
                    "action_id": "hub_" + key,
                    "text": {"type": "plain_text", "text": label},
                    "value": str(target),
                }
            )
    if nav:
        blocks.append({"type": "actions", "elements": nav})
    blocks.append(
        {
            "type": "context",
            "elements": [
                {
                    "type": "plain_text",
                    "text": f"Page {page + 1} of {pages} · Reminders: {'daily digest' if daily_digest_enabled(hub.notification_mode) else 'off'} · View {UI_BUILD}",
                }
            ],
        }
    )
    controls = [
        {
            "type": "button",
            "action_id": "hub_settings",
            "text": {"type": "plain_text", "text": "Notifications"},
            "value": "settings",
        }
    ]
    controls[:0] = [
        button("Assign an action item", "hub_assign", "assign"),
        button("Project Dashboard", "hub_dashboard", "dashboard"),
        button("Edit projects", "hub_projects", "projects"),
    ]
    blocks.append({"type": "actions", "elements": controls})
    return blocks


def odoo_export_modal(t):
    """Read-only draft preview; never contact a mail service or Odoo from here."""
    deadline = datetime.fromtimestamp(t.due_at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    blocks = [
        section(
            "Coming soon. Nothing has been sent. Once an approved Odoo project alias and sending account are configured, the export will create a task in the default stage. Actual assignee, deadline and stage may need to be set in Odoo."
        ),
        header("Planned email subject"),
        {"type": "section", "text": {"type": "plain_text", "text": t.title}},
        header("Planned email body"),
        section(
            f"*Meeting/date:* Add the actual meeting date before sending\n"
            f"*Source project:* <#{t.channel_id}>\n"
            f"*Assignee(s):* {assignee_mentions(t, limit=20)}\n"
            f"*Deadline:* {deadline}\n"
            f"*Priority:* {t.priority.title()}\n"
            f"*Status:* {STATUSES[t.status]}\n"
            f"*Reference:* {safe(t.id)}"
        ),
        {"type": "section", "text": {"type": "plain_text", "text": t.description or "No task notes."}},
        section(
            "This is a read-only preview. Review task details and the destination before any future export."
        ),
    ]
    return {
        "type": "modal",
        "title": {"type": "plain_text", "text": "Send to Odoo"},
        "close": {"type": "plain_text", "text": "Close"},
        "blocks": blocks,
    }


def task_detail_modal(t, user, banner=""):
    return {
        "type": "modal",
        "callback_id": "hub_detail",
        "title": {"type": "plain_text", "text": "Action item details"},
        "close": {"type": "plain_text", "text": "Close"},
        "private_metadata": t.id,
        "blocks": ([feedback_block(banner)] if banner else [])
        + task_blocks(t, user, show_personal_link=False),
    }


def hub_settings_modal(mode):
    digest_options = [
        {"text": {"type": "plain_text", "text": label}, "value": value}
        for label, value in (("One daily digest", "daily"), ("No daily digest", "off"))
    ]
    assignment_options = [
        {"text": {"type": "plain_text", "text": label}, "value": value}
        for label, value in (
            ("Slack Activity alert (default)", "activity"),
            ("Immediate direct message", "dm"),
        )
    ]
    return {
        "type": "modal",
        "callback_id": "hub_settings",
        "title": {"type": "plain_text", "text": "Notifications"},
        "submit": {"type": "plain_text", "text": "Save"},
        "blocks": [
            section(
                "Choose how you receive new assignments. Immediate DMs replace Activity alerts and "
                "contain no task details. Slack controls phone notifications and delivery timing. "
                "The daily digest is separate and combines reminders across projects."
            ),
            {
                "type": "input",
                "block_id": "assignment_alerts",
                "label": {"type": "plain_text", "text": "New assignments"},
                "element": {
                    "type": "radio_buttons",
                    "action_id": "value",
                    "options": assignment_options,
                    "initial_option": assignment_options[1 if immediate_dm_enabled(mode) else 0],
                },
            },
            {
                "type": "input",
                "block_id": "notifications",
                "label": {"type": "plain_text", "text": "Daily reminders"},
                "element": {
                    "type": "radio_buttons",
                    "action_id": "value",
                    "options": digest_options,
                    "initial_option": digest_options[0 if daily_digest_enabled(mode) else 1],
                },
            },
        ],
    }


def project_select(action_id, *, placeholder="Choose joined project", selected=None):
    """Dynamic choices come from server-verified shared bot/user membership."""
    return {
        "type": "external_select",
        "action_id": action_id,
        "min_query_length": 0,
        "placeholder": {"type": "plain_text", "text": placeholder},
        **({"initial_option": selected} if selected else {}),
    }


def project_picker():
    return {
        "type": "input",
        "block_id": "project",
        "label": {"type": "plain_text", "text": "Project channel"},
        "element": project_select("project_choice"),
    }


def hub_dashboard_modal():
    return {
        "type": "modal",
        "callback_id": "hub_dashboard",
        "title": {"type": "plain_text", "text": "Project Dashboard"},
        "submit": {"type": "plain_text", "text": "Open in Home"},
        "blocks": [
            section("Choose a public or private project channel where the bot is invited."),
            project_picker(),
        ],
    }


def channel_shortcut_blocks(team, channel, app_id):
    from .home import home_url

    url = home_url(team, app_id)
    if not url:
        return []
    block = section("*Project Dashboard*\nTasks, progress and notes in tinyLabRat Home.")
    block["accessory"] = button("Open dashboard", "open_home_project", channel, url=url)
    return [block]


def channel_shortcut_modal(channel, enabled=False, *, editor=False):
    choice = {"text": {"type": "plain_text", "text": "Pin a shortcut in this channel"}, "value": "pin"}
    return {
        "type": "modal",
        "callback_id": "channel_shortcut",
        "title": {"type": "plain_text", "text": "Channel shortcut"},
        "submit": {"type": "plain_text", "text": "Save"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "private_metadata": json.dumps({"channel": channel, "editor": editor}),
        "blocks": [
            section(
                f"<#{channel}> · Everything stays in Home. This optional pin is just a link; it does not repost task updates."
            ),
            {
                "type": "input",
                "block_id": "shortcut",
                "optional": True,
                "label": {"type": "plain_text", "text": "Channel pin"},
                "element": {
                    "type": "checkboxes",
                    "action_id": "value",
                    "options": [choice],
                    **({"initial_options": [choice]} if enabled else {}),
                },
            },
        ],
    }


def dashboard_blocks(items, name, dashboard=None, project_sections=(), app_id=None):
    from .home import home_url
    from .project_blocks import project_content

    total = len(items)
    complete = sum(t.status == "completed" for t in items)
    blocks = [
        header("Project Dashboard"),
    ]
    controls, custom = project_content(dashboard, project_sections)
    blocks.extend(controls)
    if custom is not None:
        blocks.extend(custom)
    else:
        blocks.append(
            section(
                f"*Action items* · {complete}/{total} completed "
                f"({round(100 * complete / total) if total else 0}%)\n"
                f"{total - complete} open · {sum(t.status != 'completed' and t.due_at < time.time() for t in items)} overdue"
            )
        )
    groups = [
        ("Open", sorted([t for t in items if t.status != "completed"], key=lambda t: t.due_at)),
        (
            "Recently completed",
            sorted(
                [t for t in items if t.status == "completed"], key=lambda t: t.completed_at or 0, reverse=True
            ),
        ),
    ]
    for label, group in groups if custom is None else []:
        limit = 5 if label == "Recently completed" else 3
        lines = [
            f"• {safe(t.title)} — "
            + (f"<@{t.members[0].user_id}>" if len(t.members) == 1 else f"{len(t.members)} people")
            + f" · {STATUSES[t.status]} · "
            f"<!date^{int(t.due_at)}^{{date_short}} {{time}}|due>"
            for t in group[:limit]
        ]
        blocks.append(section(f"*{label} ({len(group)})*\n" + ("\n".join(lines) or "None")))
    if custom is None:
        blocks.append(
            {
                "type": "context",
                "elements": [
                    {
                        "type": "mrkdwn",
                        "text": "Showing up to 3 open tasks and the latest 5 completions. Open the dashboard for all project work.",
                    }
                ],
            }
        )
    blocks.append(
        {
            "type": "actions",
            "elements": [
                {
                    "type": "button",
                    "text": {"type": "plain_text", "text": "Action Items"},
                    "action_id": "open_mine",
                    "value": "active",
                },
                *(
                    [
                        button(
                            "Open dashboard",
                            "open_home_project",
                            dashboard.channel_id,
                            **(
                                {"url": home_url(dashboard.team_id, app_id)}
                                if home_url(dashboard.team_id, app_id)
                                else {}
                            ),
                        ),
                        button("Assign action item", "open_assign", dashboard.channel_id),
                    ]
                    if dashboard
                    else []
                ),
            ],
        }
    )
    return blocks


def assignment_modal(channel=None, title="", user=None, advanced=False):
    def field(key, label, element, optional=False):
        return {
            "type": "input",
            "block_id": key,
            "label": {"type": "plain_text", "text": label},
            "element": {"action_id": "value", **element},
            "optional": optional,
        }

    def option(text, value):
        return {"text": {"type": "plain_text", "text": text}, "value": value}

    view = {
        "type": "modal",
        "callback_id": "create_task",
        "private_metadata": channel or "",
        "title": {"type": "plain_text", "text": "Add action item"},
        "submit": {"type": "plain_text", "text": "Create action item"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            *([project_picker()] if not channel else []),
            field(
                "title",
                "Title",
                {
                    "type": "plain_text_input",
                    "max_length": 150,
                    **({"initial_value": title} if title else {}),
                },
            ),
            field(
                "description",
                "Notes",
                {"type": "plain_text_input", "multiline": True, "max_length": 1500},
                True,
            ),
            field(
                "assignee",
                "Assignees",
                {
                    "type": "multi_users_select",
                    "max_selected_items": 100,
                    **({"initial_users": [user]} if user else {}),
                },
                True,
            ),
            field(
                "everyone",
                "Or assign everyone",
                {"type": "checkboxes", "options": [option("Everyone currently in this channel", "everyone")]},
                True,
            ),
            field("due", "Due date & time", {"type": "datetimepicker"}),
            field(
                "priority",
                "Priority",
                {
                    "type": "static_select",
                    "options": [option(x.title(), x) for x in ("low", "normal", "high")],
                    "initial_option": option("Normal", "normal"),
                },
            ),
            field(
                "reminders",
                "Reminder stages (daily digest)",
                {
                    "type": "checkboxes",
                    "options": [
                        option(label, val)
                        for label, val in [
                            ("Weekly while more than a week away", "weekly"),
                            ("48 hours before", "48h"),
                            ("24 hours before", "24h"),
                            ("Daily while overdue", "daily"),
                            ("Also notify creator when overdue", "creator"),
                        ]
                    ],
                    "initial_options": [
                        option(label, val)
                        for label, val in [
                            ("Weekly while more than a week away", "weekly"),
                            ("48 hours before", "48h"),
                            ("24 hours before", "24h"),
                            ("Daily while overdue", "daily"),
                            ("Also notify creator when overdue", "creator"),
                        ]
                    ],
                },
                True,
            ),
        ],
    }
    order = {
        key: index
        for index, key in enumerate(
            ("project", "title", "assignee", "everyone", "due", "description", "priority", "reminders")
        )
    }
    view["blocks"].sort(key=lambda b: order[b["block_id"]])
    if not advanced:
        view["blocks"] = [b for b in view["blocks"] if b["block_id"] not in {"priority", "reminders"}]
        view["blocks"].append(
            {"type": "actions", "elements": [button("Priority & reminders", "task_options_show", "show")]}
        )
    view["blocks"].insert(0, privacy_notice())
    return view
