"""Focused Slack-native Home screens: personal tasks and one project at a time."""

import json
import math
import re
import time
from urllib.parse import urlencode

from slack_sdk.errors import SlackApiError

from .blocks import (
    PRIORITY_ICONS,
    assignee_mentions,
    button,
    clear_completed_button,
    feedback_block,
    header,
    project_select,
    safe,
    section,
)
from .branding import UI_BUILD
from .project_blocks import note_blocks, option, progress, row_text, section_label
from .projects import focused_rows
from .service import PERSONAL_PAGE_SIZE, STATUSES

PAGE_SIZE = 6
NOTE_PAGE_SIZE = 4
STRUCTURED_PAGE_SIZE = 5
MODES = {"active": "Open", "delegated": "Assigned by me", "completed": "Completed by me"}
ACCESS_ERRORS = {"channel_not_found", "not_in_channel", "is_archived", "user_not_in_channel", "missing_scope"}


def home_state(hub):
    try:
        value = json.loads(hub.home_state or "{}")
    except (ValueError, TypeError):
        value = {}
    if not isinstance(value, dict):
        value = {}
    for key in ("task_page", "visit_page", "note_page", "structured_page", "composer"):
        if key not in value:
            continue
        try:
            value[key] = max(0, min(1_000_000, int(value.get(key, 0))))
        except (ValueError, TypeError, OverflowError):
            value[key] = 0
    return value


def context(text):
    return {"type": "context", "elements": [{"type": "mrkdwn", "text": text}]}


def assignment_channel(hub):
    if not hub:
        return None
    state = home_state(hub)
    channel = state.get("channel") if state.get("view") == "project" else state.get("task_channel")
    return channel if channel != "all" else None


def actions(*elements):
    return {"type": "actions", "elements": list(elements)}


def home_url(team, app_id):
    if not isinstance(app_id, str) or not re.fullmatch(r"A[A-Z0-9]{5,39}", app_id):
        return None
    return "slack://app?" + urlencode({"team": team, "id": app_id, "tab": "home"})


def load_channel_names(client, items, user):
    """Read channel metadata/membership only, never conversations or message history."""
    from .service import Denied
    from .slack import check_channel

    names = {}
    for channel in sorted({t.channel_id for t in items}):
        try:
            info = client.conversations_info(channel=channel)["channel"]
            check_channel(client, channel, [user], info=info)
            names[channel] = "#" + info.get("name", channel)
        except Denied:
            continue
        except SlackApiError as error:
            if error.response.get("error") not in ACCESS_ERRORS:
                raise
    return names


def load_project(s, team, user, hub, client):
    """Only publish shared project content after checking current membership."""
    from .models import Dashboard
    from .projects import sections
    from .service import Denied, tasks
    from .slack import check_channel

    state = home_state(hub)
    channel = state.get("channel")
    if not isinstance(channel, str) or not channel:
        return None
    try:
        info = client.conversations_info(channel=channel)["channel"]
        check_channel(client, channel, [user], info=info)
    except (Denied, SlackApiError) as error:
        if isinstance(error, SlackApiError) and error.response.get("error") not in ACCESS_ERRORS:
            raise
        hub.home_state = json.dumps({"view": "mine"})
        return None
    if not s.get(Dashboard, (team, channel)):
        hub.home_state = json.dumps({"view": "mine"})
        return None
    return {
        "channel": channel,
        "name": "#" + info.get("name", channel),
        "groups": sections(s, team, channel),
        "tasks": tasks(s, team, channel),
    }


def select_menu(action, choices, selected=None, placeholder=None):
    return {
        "type": "static_select",
        "action_id": action,
        "options": choices,
        **(
            {"initial_option": next(o for o in choices if o["value"] == selected)}
            if any(o["value"] == selected for o in choices)
            else {}
        ),
        **({"placeholder": {"type": "plain_text", "text": placeholder}} if placeholder else {}),
    }


def card(title, children, *, collapsed=True, marker=None, collapsible=True):
    # Plain-text container titles can render normalized emoji codes literally.
    # Rich-text titles use an explicit emoji element; plain fallback stays legible.
    color_names = {
        "green": "large_green_circle",
        "blue": "large_blue_circle",
        "purple": "large_purple_circle",
        "orange": "large_orange_circle",
        "yellow": "large_yellow_circle",
        "gray": "white_circle",
    }
    rich_title = (
        {
            "type": "rich_text",
            "elements": [
                {
                    "type": "rich_text_section",
                    "elements": [
                        {"type": "emoji", "name": color_names[marker]},
                        {"type": "text", "text": " " + title},
                    ],
                }
            ],
        }
        if marker in color_names
        else None
    )
    return {
        "type": "container",
        "title": {"type": "plain_text", "text": title},
        **({"rich_text_title": rich_title} if rich_title else {}),
        "width": "full",
        "is_collapsible": collapsible,
        **({"default_collapsed": collapsed} if collapsible else {"has_header_divider": True}),
        "child_blocks": children,
    }


RECRUITMENT_PREVIEW_LIMIT = 12


def grouped_visits(rows):
    """Keep original population order and named visit order within each population."""
    populations = {}
    for row in rows:
        populations.setdefault(row.population or "Population", []).append(row)
    return populations


def compact_visit(row, width=16, escaped=True):
    visit = " ".join((row.visit or "Visit").split())
    if escaped:
        visit = safe(visit)
    if not row.target:
        return f"{visit}  |  {row.current} complete; no goal set"
    bar, numeric = progress(row.current, row.target, width).split("\n", 1)
    return f"{visit}  {bar}  {numeric}"


def visit_lines(visits, focus_ids=()):
    """Compact indented text rows without list markers."""
    lines = [
        "\u2002\u2002" + compact_visit(row, escaped=False) + ("  \u2605" if row.id in focus_ids else "")
        for row in visits
    ]
    return {
        "type": "rich_text_section",
        "elements": [{"type": "text", "text": "\n".join(lines)}],
    }


def population_heading(population):
    return {**header(" ".join(population.split())), "level": 3}


def grouped_recruitment_progress(rows, focus_ids=(), max_populations=4):
    """Use native subheadings and indented rich-text rows for population hierarchy."""
    populations = grouped_visits(rows)
    if len(populations) <= max_populations:
        return [
            block
            for population, visits in populations.items()
            for block in [
                population_heading(population),
                {"type": "rich_text", "elements": [visit_lines(visits, focus_ids)]},
            ]
        ]
    # A card can only contain ten child blocks. For unusually many populations,
    # pack headings and rows inside one rich-text block, preserving every shown goal.
    elements = []
    for population, visits in populations.items():
        elements.extend(
            [
                {
                    "type": "rich_text_section",
                    "elements": [
                        {"type": "text", "text": " ".join(population.split()), "style": {"bold": True}}
                    ],
                },
                visit_lines(visits, focus_ids),
            ]
        )
    return [{"type": "rich_text", "elements": elements}]


def recruitment_is_expanded(group, state):
    preferences = state.get("recruitment_expanded", {})
    return isinstance(preferences, dict) and preferences.get(group.id) is True


def disclosure_row(title, expanded, action, value, label):
    block = section(title)
    block["accessory"] = button(
        "\u25be" if expanded else "\u25b8",
        action,
        value,
        accessibility_label=("Collapse " if expanded else "Expand ") + label[:65],
    )
    return block


def dashboard_expanded(state, key):
    preferences = state.get("dashboard_expanded", {})
    return isinstance(preferences, dict) and preferences.get(key) is True


def dashboard_toggle(channel, scope, item_id, title, state, label):
    expanded = dashboard_expanded(state, f"{scope}:{item_id}")
    return disclosure_row(
        title,
        expanded,
        "home_card_toggle",
        f"{channel}:{scope}:{item_id}:{'close' if expanded else 'open'}",
        label,
    )


def recruitment_toggle(group, expanded, title):
    return disclosure_row(title, expanded, "home_recruitment_toggle", group.id, "visit goals")


def project_section_card(group, channel, state=None):
    target = f"{channel}:{group.id}"
    if group.kind == "recruitment":
        expanded = recruitment_is_expanded(group, state or {})
        choices = focused_rows(group)
        label = "*Current Milestone*" if len(choices) <= 1 else "*Current Milestones*"
        lines = [
            f"{safe(' '.join((row.population or 'Population').split()))} / {compact_visit(row)}"
            for row in choices
        ]
        highlight = recruitment_toggle(
            group,
            expanded,
            label
            + "\n"
            + ("\n".join(lines) if lines else "None selected. Choose a focus under Manage Project."),
        )
        grouped = [row for visits in grouped_visits(group.rows).values() for row in visits]
        focus_ids = {row.id for row in choices}
        visible_ids = {row.id for row in grouped[:RECRUITMENT_PREVIEW_LIMIT]}
        for focus_id in focus_ids - visible_ids:
            last_nonfocus = next(
                (row.id for row in reversed(grouped) if row.id in visible_ids - focus_ids), None
            )
            if last_nonfocus:
                visible_ids.remove(last_nonfocus)
                visible_ids.add(focus_id)
        # Keep the milestone preview and its existing disclosure together.
        # Avoid an empty row or repeating the total number of visit goals.
        children = [highlight]
        if expanded:
            rows = grouped_recruitment_progress(
                [row for row in grouped if row.id in visible_ids], focus_ids, max_populations=3
            )
            if not group.rows:
                rows = [section("No visit goals yet. Add a population to get started.")]
            control = (
                button("View all visits", "home_open_section", group.id)
                if group.rows
                else button("Add population", "project_add_population", target)
            )
            children.extend(rows)
            if len(group.rows) > RECRUITMENT_PREVIEW_LIMIT:
                children.append(context(f"+ {len(group.rows) - RECRUITMENT_PREVIEW_LIMIT} more visit goals"))
            if focus_ids:
                children.append(context("\u2605 Current milestone"))
            children.append(actions(control))
        return [card(section_label(group), children, marker="green", collapsible=False)]
    summary = f"{len(group.rows)} entries" if group.rows else "No entries yet"
    preview = (
        row_text(group.rows[0], group.kind, width=16)
        if group.rows
        else "Add the first entry to this section."
    )
    control = (
        button("View entries", "home_open_section", group.id)
        if group.rows
        else button("Add entry", "project_add_row", target)
    )
    row = section(preview)
    control["accessibility_label"] = f"{control['text']['text']} · {group.title}"[:75]
    row["accessory"] = control
    color = {"collection": "orange", "processing": "yellow"}.get(group.kind, "gray")
    state = state or {}
    children = [dashboard_toggle(channel, "section", group.id, summary, state, group.title)]
    if dashboard_expanded(state, f"section:{group.id}"):
        children.append(row)
    return [card(section_label(group), children, marker=color, collapsible=False)]


def note_detail(note, channel):
    """One child per expanded note; use a single-column layout for long notes."""
    content = note_blocks(note.note)
    overflow = len(content) > 5
    if overflow:
        content = content[:4] + [section("More text is available in the full note.")]
    control = (
        button("Read full note", "home_open_section", note.id)
        if overflow
        else button(
            "Edit note",
            "project_edit_note",
            f"{channel}:{note.id}",
            accessibility_label=f"Edit note: {note.title}"[:75],
        )
    )
    content[-1]["accessory"] = control
    if len(content) == 1:
        return content[0]
    return {
        "type": "layout",
        "label": "Note details",
        "rows": [{"items": [{"block": block, "width": "wide"}]} for block in content],
        "fallback": content,
    }


def project_notes(groups, channel, page, state=None):
    state = state or {}
    notes = [group for group in reversed(groups) if group.kind == "freeform"]
    pages = max(1, math.ceil(len(notes) / NOTE_PAGE_SIZE))
    page = min(max(0, page), pages - 1)
    # One actual outer card. Every note's own toggle and content are children.
    # At most four note toggle/detail pairs plus a creation/paging row.
    nav = [button("Add note", "project_add_note", channel)]
    if page:
        nav.append(button("Previous notes", "home_note_previous", str(page - 1)))
    if page + 1 < pages:
        nav.append(button("Next notes", "home_note_next", str(page + 1)))
    children = []
    for note in notes[page * NOTE_PAGE_SIZE : (page + 1) * NOTE_PAGE_SIZE]:
        toggle = dashboard_toggle(channel, "note", note.id, f"*{safe(note.title)}*", state, note.title)
        children.append(toggle)
        if dashboard_expanded(state, f"note:{note.id}"):
            detail = note_detail(note, channel)
            if detail["type"] == "section":
                combined = toggle["text"]["text"] + "\n" + detail["text"]["text"].lstrip("\r\n")
                if len(combined) <= 3000:
                    # Slack adds padding between blocks. Title and body share one
                    # text object so only a normal line break separates them.
                    toggle["text"]["text"] = combined
                    toggle["text"]["verbatim"] = True
                    children.append(actions(detail["accessory"]))
                    continue
            children.append(detail)
    if not notes:
        children.append(section("No notes yet. Add roles, plans or reminders."))
    children.append(actions(*nav))
    if pages > 1:
        children.append(context(f"Notes | Page {page + 1} of {pages}"))
    return [card("Project notes", children, marker="purple", collapsible=False)]


def home_tools(channel=None):
    choices = [option("Notification settings", "settings"), option("Refresh Home", "refresh")]
    if channel:
        choices.insert(0, option("Manage Project", f"manage:{channel}"))
    return {"type": "overflow", "action_id": "home_tools", "options": choices}


def new_for_viewer(task, user):
    """An assignment is new only to its own unacknowledged assignee."""
    return task.status != "completed" and any(
        member.user_id == user and member.status == "not_started" for member in task.members
    )


def new_assignment_summary(items, user):
    count = sum(new_for_viewer(task, user) for task in items)
    return f" | *\U0001f195 {count} new*" if count else ""


def task_rows(task, user, *, personal=True):
    """Title checkbox, aligned assignment/deadline fields, then status and overflow."""
    member = next((m for m in task.members if m.user_id == user), None)
    status = member.status if personal and member else task.status
    done = status == "completed"
    due = f"<!date^{int(task.due_at)}^{{date_short_pretty}} at {{time}}|deadline>"
    late = " \u00b7 *Overdue*" if task.due_at < time.time() and not done else ""
    prefix = "\u2713 " if done else "\U0001f195 " if new_for_viewer(task, user) else ""
    priority = f" \u00b7 {PRIORITY_ICONS['high']} High priority" if task.priority == "high" else ""
    full_title = f"{prefix}*{safe(task.title)}*"
    details = {
        "type": "section",
        "fields": [
            {"type": "mrkdwn", "text": f"*Assigned to*\n{assignee_mentions(task, limit=3)}"},
            {"type": "mrkdwn", "text": f"*Due*\n{due}{late}"},
        ],
    }
    choices = [
        option("View details", "details:" + task.id),
        option("Send to Odoo", "odoo_preview:" + task.id),
    ]
    if member and member.status != "completed" and task.status != "completed":
        if member.status == "not_started":
            choices.append(option("Acknowledge", "acknowledged:" + task.id))
        choices.extend(
            [
                option("Start action item", "in_progress:" + task.id),
                option("Report blocker", "blocked:" + task.id),
            ]
        )
        short_title = task.title
        if len(full_title) > 75:
            while len(f"{prefix}*{safe(short_title)}\u2026*") > 75:
                short_title = short_title[:-1]
            label = f"{prefix}*{safe(short_title)}\u2026*"
            details["text"] = {"type": "mrkdwn", "text": full_title}
        else:
            label = full_title
        checkbox_option = {
            "text": {"type": "mrkdwn", "text": label, "verbatim": True},
            "value": task.id,
        }
        if len(task.members) > 1:
            checkbox_option["description"] = {"type": "plain_text", "text": "Complete my part"}
        title = actions(
            {
                "type": "checkboxes",
                "action_id": "hub_complete:" + task.id,
                "options": [checkbox_option],
            }
        )
    else:
        title = section(full_title)
    footer = section(f"*Status*\n{STATUSES[status]}{priority}")
    footer["accessory"] = {"type": "overflow", "action_id": "hub_task", "options": choices}
    return [title, details, footer]


def separated_task_rows(tasks, user, *, personal=True):
    """Use real native dividers between tasks, never after the final task."""
    blocks = []
    for task in tasks:
        if blocks:
            blocks.append({"type": "divider"})
        blocks.extend(task_rows(task, user, personal=personal))
    return blocks


def page_controls(items, page, prefix, page_size=PAGE_SIZE):
    pages = max(1, math.ceil(len(items) / page_size))
    page = min(max(0, page), pages - 1)
    controls = []
    if page:
        controls.append(button("← Previous", f"home_{prefix}_previous", str(page - 1)))
    if page + 1 < pages:
        controls.append(button("Next →", f"home_{prefix}_next", str(page + 1)))
    return items[page * page_size : (page + 1) * page_size], page, pages, controls


def personal_group_expanded(state, channel, default=False):
    preferences = state.get("personal_expanded", {})
    if isinstance(preferences, dict) and isinstance(preferences.get(channel), bool):
        return preferences[channel]
    return default


def personal_project_card(
    channel, name, rows, visible, mode, state, user, controls, default=False, page_label=None
):
    expanded = personal_group_expanded(state, channel, default)
    summary = f"{len(rows)} {MODES[mode].lower()}" + new_assignment_summary(rows, user)
    if mode == "active":
        overdue = sum(t.due_at < time.time() for t in rows)
        if overdue:
            summary += f" | {overdue} overdue"
    if page_label:
        summary += " | " + page_label
    children = [
        disclosure_row(
            summary,
            expanded,
            "home_personal_toggle",
            f"{channel}:{'close' if expanded else 'open'}",
            f"action items in {name}",
        )
    ]
    if expanded:
        children.extend(separated_task_rows(visible, user))
        if controls:
            children.append(actions(*controls))
    return card(name, children, marker="blue", collapsible=False)


def personal_content(items, user, hub, channel_names):
    state = home_state(hub)
    mode = hub.mode if hub.mode in MODES else "active"
    scope = state.get("task_channel", "all")
    names = dict(channel_names or {t.channel_id: "#" + t.channel_id for t in items})
    if scope != "all":
        items = [t for t in items if t.channel_id == scope]
    overdue = sum(
        t.due_at < time.time()
        and next((m.status for m in t.members if m.user_id == user), t.status) != "completed"
        for t in items
    )
    summary = (
        f"{len(items)} action item(s)"
        + new_assignment_summary(items, user)
        + (f" | {overdue} overdue" if overdue else "")
    )
    # Selected navigation uses green; ordinary actions and filters are neutral,
    # with an explicit check on the chosen filter.
    blocks = [
        actions(
            *(
                button(("\u2713 " if mode == value else "") + label, f"home_mode_{value}", value)
                for value, label in (
                    ("active", "Open"),
                    ("delegated", "Assigned"),
                    ("completed", "Completed"),
                )
            ),
        ),
        {**header(MODES[mode]), "level": 2},
        context(summary),
        actions(button("Add action item", "hub_assign", "assign")),
    ]
    if scope != "all":
        blocks.append(actions(button("\u2190 All projects", "home_task_scope", "all")))
    if not items:
        blocks.append(section("You're all caught up!" if mode == "active" else "Nothing here yet."))
        return blocks
    grouped = {}
    for item in items:
        grouped.setdefault(item.channel_id, []).append(item)
    projects = sorted(grouped, key=lambda c: names.get(c, c).casefold())
    if len(projects) == 1:
        channel = projects[0]
        visible, page, pages, controls = page_controls(
            grouped[channel], state.get("task_page", 0), "task", PERSONAL_PAGE_SIZE
        )
        blocks.append(
            personal_project_card(
                channel,
                names.get(channel, "#" + channel),
                grouped[channel],
                visible,
                mode,
                state,
                user,
                controls,
                default=scope != "all" or page > 0,
                page_label=f"Page {page + 1} of {pages}" if pages > 1 else None,
            )
        )
    else:
        visible_projects, page, pages, project_nav = page_controls(
            projects, state.get("task_page", 0), "task"
        )
        for channel in visible_projects:
            rows = grouped[channel]
            controls = []
            if len(rows) > PERSONAL_PAGE_SIZE:
                controls.append(button(f"View all {len(rows)}", "home_task_scope", channel))
            blocks.append(
                personal_project_card(
                    channel,
                    names.get(channel, "#" + channel),
                    rows,
                    rows[:PERSONAL_PAGE_SIZE],
                    mode,
                    state,
                    user,
                    controls,
                )
            )
        if project_nav:
            blocks.extend([actions(*project_nav), context(f"Projects | Page {page + 1} of {pages}")])
    if mode == "completed":
        blocks.extend([{"type": "divider"}, actions(clear_completed_button())])
    return blocks


def project_picker(project):
    channel = project["channel"] if project else None
    return project_select(
        "home_project",
        placeholder="Choose joined project" if not channel else "Switch project",
        selected=option(project.get("name", channel)[:75], channel) if channel else None,
    )


def project_content(project, state, user):
    if not project:
        return [section("Choose a project channel that you and tinyLabRat belong to.")]
    channel = project["channel"]
    blocks = []
    groups, items = project["groups"], project["tasks"]
    selected = next((g for g in groups if g.id == state.get("section")), None)
    section_id = selected.id if selected else "tasks" if state.get("section") == "tasks" else "overview"
    active = [t for t in items if t.status != "completed"]
    done = sorted(
        (t for t in items if t.status == "completed"), key=lambda t: t.completed_at or 0, reverse=True
    )
    add = button("Add action item", "open_assign", channel)
    if section_id == "overview":
        subtitle = f"{len(active)} open" if active else "All caught up" if done else "No action items yet"
        subtitle += new_assignment_summary(active, user)
        overdue = sum(t.due_at < time.time() for t in active)
        if overdue:
            subtitle += f" · {overdue} overdue"
        if done:
            subtitle += f" · {len(done)} completed"
        rows = separated_task_rows(active[:PERSONAL_PAGE_SIZE], user, personal=False)
        controls = [add]
        if active or done:
            controls.append(
                button("All action items" if active else "Recently completed", "home_open_section", "tasks")
            )
        structured = sorted(
            (g for g in groups if g.kind != "freeform"),
            key=lambda g: g.kind != "recruitment",
        )
        visible_groups, group_page, group_pages, _ = page_controls(
            structured, state.get("structured_page", 0), "structured", STRUCTURED_PAGE_SIZE
        )
        for group in visible_groups:
            if group.kind == "recruitment":
                blocks.extend(project_section_card(group, channel, state))
        action_children = [dashboard_toggle(channel, "tasks", "all", subtitle, state, "action items")]
        if dashboard_expanded(state, "tasks:all"):
            action_children.extend([actions(*controls), *rows])
        blocks.append(card("Action items", action_children, marker="blue", collapsible=False))
        blocks.extend(project_notes(groups, channel, state.get("note_page", 0), state))
        for group in visible_groups:
            if group.kind != "recruitment":
                blocks.extend(project_section_card(group, channel, state))
        group_nav = []
        if group_page:
            group_nav.append(button("Previous sections", "home_structured_previous", str(group_page - 1)))
        if group_page + 1 < group_pages:
            group_nav.append(button("More sections", "home_structured_next", str(group_page + 1)))
        if group_nav:
            blocks.extend(
                [actions(*group_nav), context(f"Project sections · Page {group_page + 1} of {group_pages}")]
            )
        return blocks
    choices = [
        option("Project overview", "overview"),
        option("Action items", "tasks"),
        *[option(section_label(g)[:75], g.id) for g in groups],
    ]
    blocks.append(actions(select_menu("home_section", choices, section_id)))
    blocks.append({"type": "divider"})
    blocks.append({**header(section_label(selected) if selected else "Action items"), "level": 2})
    if selected and selected.kind == "freeform":
        blocks.extend(note_blocks(selected.note))
        blocks.append(actions(button("Edit note", "project_edit_section", f"{channel}:{selected.id}")))
    elif selected:
        rows = selected.rows
        filtered_population = False
        if selected.kind == "recruitment":
            blocks.append(context(f"{len({r.population for r in rows})} populations · {len(rows)} visits"))
        if selected.kind == "recruitment" and rows:
            populations = list(dict.fromkeys(r.population for r in rows))
            # A saved population choice is a representative visit ID. Row ordering
            # can change on reload (e.g. visits created at the same timestamp).
            # Retain the selected representative as long as that visit still exists.
            chosen = next((r for r in rows if r.id == state.get("population")), None)
            options = [
                option(
                    name or "Population",
                    chosen.id
                    if chosen is not None and chosen.population == name
                    else next(r.id for r in rows if r.population == name),
                )
                for name in populations
            ]
            options.append(option("All populations", "all"))
            choice = next((o for o in options if o["value"] == state.get("population")), options[-1])
            if choice["value"] != "all":
                population = next(r.population for r in rows if r.id == choice["value"])
                rows = [r for r in rows if r.population == population]
                filtered_population = True
            blocks.append(actions(select_menu("home_population", options, choice["value"])))
        if selected.kind == "recruitment":
            rows = [row for visits in grouped_visits(rows).values() for row in visits]
        visible, page, pages, controls = page_controls(rows, state.get("visit_page", 0), "visit")
        if selected.kind == "recruitment":
            for population, visits in grouped_visits(visible).items():
                if not filtered_population:
                    blocks.append(population_heading(population))
                for row in visits:
                    block = section("\u2002\u2002" + compact_visit(row, width=12))
                    block["accessory"] = button(
                        "Edit", "project_edit_row", f"{channel}:{selected.id}:{row.id}"
                    )
                    blocks.append(block)
        else:
            for row in visible:
                block = section(row_text(row, selected.kind))
                block["accessory"] = button("Edit", "project_edit_row", f"{channel}:{selected.id}:{row.id}")
                blocks.extend([{"type": "divider"}, block])
        if not visible:
            blocks.append(section("No entries yet. Add your first one below."))
        if controls:
            blocks.append(actions(*controls))
        label = (
            "Add visit"
            if selected.kind == "recruitment"
            else "Add role"
            if selected.kind in {"collection", "processing"}
            else "Add item"
        )
        blocks.append(
            actions(
                button(label, "project_add_row", f"{channel}:{selected.id}"),
                *(
                    [button("Add population", "project_add_population", f"{channel}:{selected.id}")]
                    if selected.kind == "recruitment"
                    else []
                ),
                button("Edit section", "project_edit_section", f"{channel}:{selected.id}"),
            )
        )
        if pages > 1:
            blocks.append(context(f"Page {page + 1} of {pages}"))
    else:
        visible, page, pages, controls = page_controls(active, state.get("task_page", 0), "task")
        blocks.append(actions(add))
        blocks.extend(separated_task_rows(visible, user, personal=False))
        if not visible:
            blocks.append(section("*No open action items.* 🎉"))
        if controls:
            blocks.append(actions(*controls))
        if pages > 1:
            blocks.append(context(f"Page {page + 1} of {pages}"))
        if done:
            blocks.extend(
                [
                    {"type": "divider"},
                    {**header("Recently completed"), "level": 2},
                    section("\n".join(f"• {safe(t.title)}" for t in done[:5])),
                ]
            )
    return blocks


def home_navigation(project_view, project=None):
    """One compact Slack-native toolbar plus a consistently sized page heading."""
    tabs = [
        button(
            label,
            action,
            value,
            accessibility_label=f"{'Current tab' if active else 'Open tab'}: {label}",
            **({"style": "primary"} if active else {}),
        )
        for label, action, value, active in (
            ("Action Items", "home_view_mine", "mine", not project_view),
            ("Project Dashboard", "home_view_project", "project", project_view),
        )
    ]
    # Workast and established App Home button navigation keep related controls
    # in one Actions row. Slack wraps the toolbar on narrow clients, instead of
    # interspersing separate, empty full-width rows.
    channel = project["channel"] if project_view and project else None
    controls = [*tabs]
    if project_view:
        controls.append(project_picker(project))
    controls.append(home_tools(channel))
    return [
        actions(*controls),
        {"type": "divider"},
        {**header("Project Dashboard" if project_view else "Action Items"), "level": 1},
    ]


def home_view(items, active_items, user, hub, project=None, completed_items=(), channel_names=None):
    state = home_state(hub)
    view = "project" if state.get("view") == "project" else "mine"
    blocks = home_navigation(view == "project", project)
    content = (
        project_content(project, state, user)
        if view == "project"
        else personal_content(items, user, hub, channel_names)
    )
    if hub.banner:
        content.insert(0 if view == "project" else 1, feedback_block(hub.banner))
    blocks.extend(content)
    return {"type": "home", "callback_id": "tinylabrat_home", "private_metadata": UI_BUILD, "blocks": blocks}


def standard_home(view):
    """Keep content and controls if Slack rejects native containers."""
    blocks = []
    for block in view["blocks"]:
        if block["type"] == "alert":
            blocks.append(section(safe(block["text"]["text"])))
        elif block["type"] == "header":
            blocks.append({k: v for k, v in block.items() if k != "level"})
        elif block["type"] == "layout":
            blocks.extend({k: v for k, v in child.items() if k != "level"} for child in block["fallback"])
        elif block["type"] == "container":
            label = safe(block["title"]["text"])
            children = []
            for child in block["child_blocks"]:
                if child["type"] == "header":
                    children.append(section(f"*{safe(child['text']['text'])}*"))
                elif child["type"] == "layout":
                    children.extend(child["fallback"])
                else:
                    children.append(child)
            subtitle = block.get("subtitle", {}).get("text")
            if subtitle:
                label += "\n" + safe(subtitle)
            if block["title"]["text"] != "Project notes":
                blocks.append({"type": "divider"})
            blocks.extend([section(label), *children])
        else:
            blocks.append(block)
    return {**view, "blocks": blocks}
