"""Shared channel sections and each member's private project editor."""

import json
import math

from .blocks import button, privacy_notice, project_picker, safe, section
from .projects import FOCUS_LIMIT, NOTE_LIMIT, focused_rows, section_revision

KINDS = {
    "freeform": "Freeform",
    "recruitment": "Recruitment",
    "collection": "Data Collection Roles (beta)",
    "processing": "Data Processing Roles",
    "general": "Other progress",
}
CREATABLE_KINDS = ("freeform", "recruitment", "collection")
BETA_KINDS = {"collection"}


def section_label(group):
    if group.kind == "recruitment" and group.title.lower().endswith(" (beta)"):
        return group.title[:-7]
    return group.title + (
        " (beta)" if group.kind in BETA_KINDS and not group.title.lower().endswith(" (beta)") else ""
    )


def note_blocks(text):
    """Keep entered layout and Slack formatting, escaping entities without splitting them."""
    remaining = text or ""
    if not remaining.strip():
        return [section("Nothing written here yet.")]
    blocks = []
    while remaining:
        budget, end = 0, 0
        for character in remaining:
            size = len(safe(character))
            if budget + size > 3000:
                break
            budget, end = budget + size, end + 1
        if end < len(remaining):
            newline = remaining.rfind("\n", 0, end)
            if newline >= end // 2:
                end = newline + 1
        block = section(safe(remaining[:end]))
        block["text"]["verbatim"] = True
        blocks.append(block)
        remaining = remaining[end:]
    return blocks


def progress(current, target, width=28):
    fraction = max(0, current / target) if target else 0
    filled = int(min(1, fraction) * width)
    # Standard emoji in mrkdwn, not inline code (which some Slack themes color red).
    bar = "🟦" * filled + "⬜" * (width - filled)
    return f"{bar}\n{round(fraction * 100)}% · {current}/{target}"


def option(label, value):
    return {"text": {"type": "plain_text", "text": label}, "value": value}


def context(text):
    return {"type": "context", "elements": [{"type": "plain_text", "text": text}]}


def page_rows(rows, page):
    pages = max(1, math.ceil(len(rows) / 8))
    page = max(0, min(page, pages - 1))
    return rows[page * 8 : (page + 1) * 8], page, pages


def row_text(row, kind, width=28):
    if kind == "recruitment":
        return f"*{safe(row.population or row.title)} · {safe(row.visit or 'Visit')}*\n{progress(row.current, row.target, width)}"
    people = ", ".join(f"<@{p}>" for p in json.loads(row.assignees)) or "Unassigned"
    status = (
        ("✅ Complete" if row.current else "⚪ Not complete")
        if kind in {"collection", "processing"}
        else progress(row.current, row.target, width)
    )
    return f"*{safe(row.title)}*\n{people}\n{status}"


def project_content(dashboard, groups):
    if not dashboard:
        return [], None
    channel = dashboard.channel_id
    selected = next((g for g in groups if g.id == dashboard.section_id), None)
    options = [
        option(label, channel + ":" + value)
        for label, value in [
            ("Action items", "tasks"),
            *[(section_label(g), g.id) for g in groups],
        ]
    ]
    controls = [
        {
            "type": "actions",
            "elements": [
                {
                    "type": "static_select",
                    "action_id": "project_select",
                    "options": options,
                    "initial_option": next(
                        o
                        for o in options
                        if o["value"] == channel + ":" + (selected.id if selected else "tasks")
                    ),
                }
            ],
        },
        {"type": "divider"},
    ]
    if not selected:
        return controls, None
    if selected.kind == "freeform":
        dashboard.section_page = 0
        return controls, [
            section(f"*{safe(selected.title)}*"),
            *note_blocks(selected.note),
            {"type": "divider"},
            context("Shared section · Edit from the bot DM."),
        ]
    summary = (
        f"{len({r.population for r in selected.rows})} populations · {len(selected.rows)} visits"
        if selected.kind == "recruitment"
        else progress(sum(r.current for r in selected.rows), sum(r.target for r in selected.rows))
    )
    content = [section(f"*{safe(section_label(selected))}*\n{summary}")]
    if selected.note and selected.note.strip():
        content.extend(note_blocks(selected.note))
    rows = selected.rows
    if selected.kind == "recruitment" and rows:
        populations = {r.population: r.id for r in rows if r.population}
        if dashboard.population not in populations:
            dashboard.population = None
        choices = [
            option("All populations", f"{channel}:{selected.id}:all"),
            *[
                option(population, f"{channel}:{selected.id}:{row_id}")
                for population, row_id in populations.items()
            ],
        ]
        selected_value = f"{channel}:{selected.id}:" + (
            populations[dashboard.population] if dashboard.population else "all"
        )
        content.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "static_select",
                        "action_id": "project_population",
                        "options": choices,
                        "initial_option": next(o for o in choices if o["value"] == selected_value),
                    }
                ],
            }
        )
        if dashboard.population:
            rows = [r for r in rows if r.population == dashboard.population]
    visible, page, pages = page_rows(rows, dashboard.section_page)
    dashboard.section_page = page
    if not visible:
        content.append(section("No entries yet. Add them through *Edit projects* in the tinyLabRat DM."))
    for row in visible:
        content.extend([{"type": "divider"}, section(row_text(row, selected.kind))])
    nav = [
        button(label, action, f"{channel}:{selected.id}:{target}")
        for label, action, target, show in [
            ("← Previous", "project_previous", page - 1, page > 0),
            ("Next →", "project_next", page + 1, page + 1 < pages),
        ]
        if show
    ]
    if nav:
        content.append({"type": "actions", "elements": nav})
    content.extend(
        [
            {"type": "divider"},
            context(f"Page {page + 1} of {pages} · Shared view · Edit from Task Hub."),
        ]
    )
    return controls, content


def field(key, label, element, optional=False):
    return {
        "type": "input",
        "block_id": key,
        "label": {"type": "plain_text", "text": label},
        "element": {"action_id": "value", **element},
        "optional": optional,
    }


def editor_picker_modal():
    return {
        "type": "modal",
        "callback_id": "project_editor_choose",
        "title": {"type": "plain_text", "text": "Choose project"},
        "submit": {"type": "plain_text", "text": "Open editor"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            section("Choose a channel you and tinyLabRat belong to."),
            project_picker(),
        ],
    }


def focus_option(row):
    return option(f"{row.population or 'Population'} · {row.visit or row.title}"[:75], row.id)


def focus_milestones_modal(channel, group):
    if group.kind != "recruitment":
        raise ValueError("Choose a recruitment section.")
    selected = [focus_option(r) for r in focused_rows(group)]
    element = {
        "type": "multi_external_select",
        "action_id": f"focus_select:{channel}:{group.id}",
        "min_query_length": 0,
        "max_selected_items": FOCUS_LIMIT,
        "placeholder": {"type": "plain_text", "text": "Select focus milestones"},
        **({"initial_options": selected} if selected else {}),
    }
    return {
        "type": "modal",
        "callback_id": "project_focus_save",
        "private_metadata": json.dumps({"channel": channel, "section": group.id}),
        "title": {"type": "plain_text", "text": "Focus milestones"},
        "submit": {"type": "plain_text", "text": "Save focus"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "blocks": [
            section(
                "Choose the team's current priority visit goals. The first focus goal and progress appear in the Recruitment card heading; all selected goals are marked in the expanded visits. Clear every selection to remove the focus."
            ),
            {
                "type": "input",
                "block_id": "focus",
                "label": {"type": "plain_text", "text": "Focus milestones"},
                "element": element,
                "optional": True,
            },
        ],
    }


def delete_section_button(channel, group):
    entries = len(group.rows)
    label = "visit goal" if group.kind == "recruitment" else "entry"
    count = f"{entries} {label}{'s' if entries != 1 else ''}"
    effect = (
        "the saved note" if group.kind == "freeform" else f"{count}, section text and any focus milestones"
    )
    return button(
        "Delete section",
        "project_delete_section",
        f"{channel}:{group.id}:{section_revision(group)}",
        style="danger",
        accessibility_label=f"Delete section: {group.title}"[:75],
        confirm={
            "title": {"type": "plain_text", "text": "Delete this section?"},
            "text": {
                "type": "plain_text",
                "text": f'Delete "{group.title}" and {effect} for everyone in this project? This cannot be undone. Other sections and action items remain.',
            },
            "confirm": {"type": "plain_text", "text": "Delete section"},
            "deny": {"type": "plain_text", "text": "Cancel"},
            "style": "danger",
        },
    )


def editor_modal(channel, groups, section_id=None, page=0, banner=""):
    group = next((g for g in groups if g.id == section_id), groups[0] if groups else None)
    blocks = [section(f"Project: <#{channel}>"), *([section(safe(banner))] if banner else [])]
    blocks.append(
        {
            **section(f"*Sections* | {len(groups)}/20"),
            "accessory": button("Add section", "project_add_section", channel),
        }
    )
    if group:
        choices = [option(section_label(g), channel + ":" + g.id) for g in groups]
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "static_select",
                        "action_id": "project_editor_select",
                        "options": choices,
                        "initial_option": next(o for o in choices if o["value"] == channel + ":" + group.id),
                    }
                ],
            }
        )
        blocks.extend([{"type": "divider"}, section(f"*{safe(group.title)}* · {KINDS[group.kind]}")])
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    button("Edit section", "project_edit_section", f"{channel}:{group.id}"),
                    delete_section_button(channel, group),
                ],
            }
        )
        if group.kind == "freeform":
            blocks.extend(note_blocks(group.note))
            return _editor_view(channel, group, 0, blocks)
        if group.note and group.note.strip():
            blocks.extend(note_blocks(group.note))
        if group.kind == "recruitment" and group.rows:
            names = ", ".join(
                f"{safe(r.population or 'Population')} · {safe(r.visit or r.title)}"
                for r in focused_rows(group)
            )
            blocks.extend(
                [
                    section("*Focus milestones:* " + (names if names else "None selected")),
                    {
                        "type": "actions",
                        "elements": [
                            button(
                                "Edit focus milestones", "project_focus_milestones", f"{channel}:{group.id}"
                            )
                        ],
                    },
                ]
            )
        rows, page, pages = page_rows(group.rows, page)
        for row in rows:
            block = section(row_text(row, group.kind))
            block["accessory"] = button("Edit", "project_edit_row", f"{channel}:{group.id}:{row.id}")
            blocks.extend([block, {"type": "divider"}])
        if not rows:
            blocks.append(section("No entries yet. Add your first one below."))
        nav = [
            button(label, action, f"{channel}:{group.id}:{target}")
            for label, action, target, show in [
                ("← Previous", "project_editor_previous", page - 1, page > 0),
                ("Next →", "project_editor_next", page + 1, page + 1 < pages),
            ]
            if show
        ]
        if nav:
            blocks.append({"type": "actions", "elements": nav})
        add_label = (
            "Add visit"
            if group.kind == "recruitment"
            else "Add role"
            if group.kind in {"collection", "processing"}
            else "Add item"
        )
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    button(add_label, "project_add_row", f"{channel}:{group.id}"),
                    *(
                        [button("Add population", "project_add_population", f"{channel}:{group.id}")]
                        if group.kind == "recruitment"
                        else []
                    ),
                ],
            }
        )
        if pages > 1:
            blocks.append(context(f"Page {page + 1} of {pages}"))
    else:
        page = 0
        blocks.append(section("Add a freeform section and arrange the text however you like."))
    return _editor_view(channel, group, page, blocks)


def _editor_view(channel, group, page, blocks):
    blocks.extend(
        [
            {"type": "divider"},
            {
                "type": "actions",
                "elements": [
                    button("Change project", "project_editor_change", channel),
                    button("Channel shortcut", "project_shortcut", channel),
                ],
            },
        ]
    )
    return {
        "type": "modal",
        "callback_id": "project_editor",
        "title": {"type": "plain_text", "text": "Manage Project"},
        "close": {"type": "plain_text", "text": "Close"},
        "private_metadata": json.dumps(
            {"channel": channel, "section": group.id if group else None, "page": page}
        ),
        "blocks": blocks,
    }


def section_modal(channel, group=None, *, note_only=False):
    blocks = [
        field(
            "title",
            "Note title" if note_only else "Section name" if group else "Section name (optional)",
            {
                "type": "plain_text_input",
                "max_length": 60,
                **({"initial_value": group.title} if group else {}),
            },
            not group and not note_only,
        )
    ]
    if not group and not note_only:
        choices = [option(KINDS[kind], kind) for kind in CREATABLE_KINDS]
        blocks.insert(
            0,
            field(
                "kind",
                "Section type",
                {"type": "static_select", "options": choices, "initial_option": choices[0]},
            ),
        )
    text_input = field(
        "note",
        "Note" if note_only else "Section text",
        {
            "type": "plain_text_input",
            "multiline": True,
            "max_length": NOTE_LIMIT,
            "placeholder": {"type": "plain_text", "text": "Your own headings, lists, plans, or notes."},
            **({"initial_value": group.note} if group and group.note else {}),
        },
        not note_only,
    )
    text_input["hint"] = {
        "type": "plain_text",
        "text": "Shared with project channel members. Use line breaks, • lists, and *bold* text.",
    }
    blocks.insert(0, privacy_notice())
    blocks.append(text_input)
    if group and group.kind == "freeform":
        blocks.append(
            {
                "type": "actions",
                "elements": [
                    button(
                        "Delete note",
                        "project_delete_note",
                        f"{channel}:{group.id}",
                        style="danger",
                        confirm={
                            "title": {"type": "plain_text", "text": "Delete this project note?"},
                            "text": {
                                "type": "plain_text",
                                "text": "This permanently removes the saved note for everyone in the project. Unsaved edits will be lost.",
                            },
                            "confirm": {"type": "plain_text", "text": "Delete note"},
                            "deny": {"type": "plain_text", "text": "Cancel"},
                            "style": "danger",
                        },
                    )
                ],
            }
        )
    return {
        "type": "modal",
        "callback_id": "project_section_save",
        "title": {
            "type": "plain_text",
            "text": ("Edit note" if group else "Add note")
            if note_only
            else ("Edit section" if group else "Add section"),
        },
        "submit": {"type": "plain_text", "text": "Save"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "private_metadata": json.dumps(
            {
                "channel": channel,
                "section": group.id if group else None,
                **({"note_only": True} if note_only else {}),
            }
        ),
        "blocks": blocks,
    }


def row_modal(channel, group, row=None):
    if group.kind == "freeform":
        return section_modal(channel, group)
    blocks = [privacy_notice(), section(f"*{safe(group.title)}*")]
    if group.kind == "recruitment":
        for key, label in [
            ("population", "Population (e.g. Group A or Group B)"),
            ("visit", "Visit (e.g. Visit 1)"),
        ]:
            blocks.append(
                field(
                    key,
                    label,
                    {
                        "type": "plain_text_input",
                        "max_length": 40,
                        **({"initial_value": getattr(row, key)} if row and getattr(row, key) else {}),
                    },
                )
            )
    else:
        blocks.extend(
            [
                field(
                    "title",
                    "Role" if group.kind in {"collection", "processing"} else "Item",
                    {
                        "type": "plain_text_input",
                        "max_length": 100,
                        **({"initial_value": row.title} if row else {}),
                    },
                ),
                field(
                    "assignees",
                    "Assignee(s)",
                    {
                        "type": "multi_users_select",
                        "max_selected_items": 20,
                        **(
                            {"initial_users": json.loads(row.assignees)}
                            if row and json.loads(row.assignees)
                            else {}
                        ),
                    },
                    True,
                ),
            ]
        )
    if group.kind in {"collection", "processing"}:
        complete = option("Role complete", "complete")
        blocks.append(
            field(
                "complete",
                "Progress",
                {
                    "type": "checkboxes",
                    "options": [complete],
                    **({"initial_options": [complete]} if row and row.current else {}),
                },
                True,
            )
        )
    else:
        blocks.extend(
            [
                field(
                    key,
                    label,
                    {
                        "type": "number_input",
                        "is_decimal_allowed": False,
                        "min_value": str(minimum),
                        "max_value": "1000000000",
                        "initial_value": str(value),
                    },
                )
                for key, label, minimum, value in [
                    ("current", "Current", 0, row.current if row else 0),
                    ("target", "Goal", 1, row.target if row else 1),
                ]
            ]
        )
    return {
        "type": "modal",
        "callback_id": "project_row_save",
        "title": {"type": "plain_text", "text": "Edit entry" if row else "Add entry"},
        "submit": {"type": "plain_text", "text": "Save"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "private_metadata": json.dumps(
            {"channel": channel, "section": group.id, "row": row.id if row else None}
        ),
        "blocks": blocks,
    }


def population_modal(channel, group):
    return {
        "type": "modal",
        "callback_id": "project_population_save",
        "title": {"type": "plain_text", "text": "Add population"},
        "submit": {"type": "plain_text", "text": "Create visits"},
        "close": {"type": "plain_text", "text": "Cancel"},
        "private_metadata": json.dumps({"channel": channel, "section": group.id}),
        "blocks": [
            privacy_notice(),
            field("population", "Population name", {"type": "plain_text_input", "max_length": 40}),
            field(
                "visits",
                "Visit names · one per line",
                {
                    "type": "plain_text_input",
                    "multiline": True,
                    "max_length": 3000,
                    "initial_value": "Visit 1\nVisit 2\nVisit 3\nVisit 4\nVisit 5",
                },
            ),
            field(
                "target",
                "Goal for each visit (editable later)",
                {
                    "type": "number_input",
                    "is_decimal_allowed": False,
                    "min_value": "1",
                    "max_value": "1000000000",
                    "initial_value": "40",
                },
            ),
        ],
    }
