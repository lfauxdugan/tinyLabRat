"""Manually maintained project progress, scoped to one workspace and channel."""

import hashlib
import hmac
import json

from sqlalchemy import select

from .models import Dashboard, Job, ProjectRow, ProjectSection, UserHub
from .service import Denied, enqueue, refresh_dashboard, workspace

SECTION_KINDS = {"freeform", "general", "recruitment", "collection", "processing"}
NOTE_LIMIT = 3000


class SectionTextError(ValueError):
    pass


def require_editor(s, team, user, channel):
    """Check the project exists; Slack handlers verify live channel membership."""
    workspace(s, team)
    d = s.get(Dashboard, (team, channel))
    if not d:
        raise Denied("Create the Project Dashboard first.")
    return d


def sections(s, team, channel):
    return list(
        s.scalars(
            select(ProjectSection)
            .where(
                ProjectSection.team_id == team,
                ProjectSection.channel_id == channel,
            )
            .order_by(ProjectSection.created_at, ProjectSection.id)
        )
    )


def get_section(s, team, channel, section_id):
    item = s.scalar(
        select(ProjectSection).where(
            ProjectSection.team_id == team,
            ProjectSection.channel_id == channel,
            ProjectSection.id == section_id,
        )
    )
    if not item:
        raise Denied("This section is not part of this project.")
    return item


def get_row(s, team, channel, section_id, row_id):
    group = get_section(s, team, channel, section_id)
    row = next((row for row in group.rows if row.id == row_id), None)
    if not row:
        raise Denied("This role or item is not part of this section.")
    return row


def select_section(s, team, channel, section_id, page=0):
    workspace(s, team)
    d = s.get(Dashboard, (team, channel))
    if not d:
        raise Denied("This dashboard no longer exists.")
    if section_id != "tasks":
        get_section(s, team, channel, section_id)
    target = None if section_id == "tasks" else section_id
    if d.section_id != target:
        d.population = None
    d.section_id = target
    d.section_page = max(0, int(page))
    refresh_dashboard(s, team, channel)


def save_section(s, team, user, channel, title, request_id, section_id=None, kind="freeform", note=None):
    require_editor(s, team, user, channel)
    title = title.strip()
    if not title or len(title) > 60:
        raise ValueError("Use a section name between 1 and 60 characters.")
    if kind not in SECTION_KINDS:
        raise ValueError("Choose a section type.")
    if note is not None and (not isinstance(note, str) or len(note) > NOTE_LIMIT):
        raise SectionTextError(f"Keep section text to {NOTE_LIMIT:,} characters.")
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == f"project-save:{request_id}")):
        return
    if section_id:
        item = get_section(s, team, channel, section_id)
        item.title = title
    else:
        if len(sections(s, team, channel)) >= 20:
            raise ValueError("Each project supports up to 20 sections.")
        item = ProjectSection(team_id=team, channel_id=channel, title=title, kind=kind)
        s.add(item)
        s.flush()
    if note is not None:
        item.note = note
    enqueue(s, team, f"project-save:{request_id}", "project_saved").done = True
    refresh_dashboard(s, team, channel)
    return item


def section_revision(group):
    """Opaque fingerprint: never remove a section which changed after review."""
    data = [
        group.id,
        group.title,
        group.kind,
        group.note,
        group.focus_row_id,
        group.focus_row_ids,
        [
            [r.id, r.title, r.assignees, r.current, r.target, r.population, r.visit]
            for r in sorted(group.rows, key=lambda row: row.id)
        ],
    ]
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def clear_section_home_state(s, team, channel, section_id):
    # Clean only stale selection/disclosure state belonging to this particular project.
    for hub in s.scalars(select(UserHub).where(UserHub.team_id == team)):
        try:
            state = json.loads(hub.home_state or "{}")
        except (ValueError, TypeError):
            continue
        if not isinstance(state, dict) or state.get("channel") != channel:
            continue
        changed = False
        if state.get("section") == section_id:
            state.update(section="overview", visit_page=0, note_page=0)
            state.pop("population", None)
            changed = True
        preferences = state.get("recruitment_expanded")
        if isinstance(preferences, dict) and section_id in preferences:
            preferences.pop(section_id)
            changed = True
        preferences = state.get("dashboard_expanded")
        if isinstance(preferences, dict):
            for disclosure_key in (f"section:{section_id}", f"note:{section_id}"):
                if disclosure_key in preferences:
                    preferences.pop(disclosure_key)
                    changed = True
        if changed:
            hub.home_state = json.dumps(state)


def delete_section(s, team, user, channel, section_id, revision, request_id):
    """Delete only the explicitly reviewed section and its dependent rows, never tasks."""
    dashboard = require_editor(s, team, user, channel)
    key = f"project-section-delete:{request_id}:{channel}:{section_id}"
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == key)):
        return False
    group = get_section(s, team, channel, section_id)
    if not hmac.compare_digest(section_revision(group), revision):
        raise Denied("This section changed. Review it again before deleting.")
    if dashboard.section_id == section_id:
        dashboard.section_id, dashboard.section_page, dashboard.population = None, 0, None
    clear_section_home_state(s, team, channel, section_id)
    s.delete(group)
    enqueue(s, team, key, "project_saved").done = True
    refresh_dashboard(s, team, channel)
    return True


def delete_note(s, team, user, channel, section_id, request_id):
    dashboard = require_editor(s, team, user, channel)
    key = f"project-note-delete:{request_id}:{section_id}"
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == key)):
        return
    group = get_section(s, team, channel, section_id)
    if group.kind != "freeform":
        raise Denied("Only project notes can be deleted here.")
    if dashboard.section_id == section_id:
        dashboard.section_id, dashboard.section_page, dashboard.population = None, 0, None
    clear_section_home_state(s, team, channel, section_id)
    s.delete(group)
    enqueue(s, team, key, "project_saved").done = True
    refresh_dashboard(s, team, channel)


def save_row(s, team, user, channel, section_id, data, request_id, row_id=None):
    require_editor(s, team, user, channel)
    group = get_section(s, team, channel, section_id)
    if group.kind == "freeform":
        raise Denied("Edit this section's text instead of adding structured entries.")
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == f"project-save:{request_id}")):
        return
    population = visit = None
    if group.kind == "recruitment":
        population, visit = data.get("population", "").strip(), data.get("visit", "").strip()
        if not population or not visit or len(population) > 40 or len(visit) > 40:
            raise ValueError("Name both population and visit (up to 40 characters each).")
        if any(r.id != row_id and r.population == population and r.visit == visit for r in group.rows):
            raise ValueError("That population and visit already exist. Edit the existing entry.")
        populations = {r.population for r in group.rows if r.id != row_id and r.population}
        if population not in populations and len(populations) >= 50:
            raise ValueError("Each recruitment section supports up to 50 populations.")
        title = f"{population} · {visit}"
    else:
        title = data["title"].strip()
    if not title or len(title) > 100:
        raise ValueError("Use a role or item name between 1 and 100 characters.")
    try:
        current, target = (
            (int(bool(data.get("complete"))), 1)
            if group.kind in {"collection", "processing"}
            else (int(data["current"]), int(data["target"]))
        )
    except (ValueError, TypeError):
        raise ValueError("Use whole numbers for progress.") from None
    if not 0 <= current <= 1_000_000_000 or not 1 <= target <= 1_000_000_000:
        raise ValueError("Current must be 0–1,000,000,000 and goal 1–1,000,000,000.")
    if group.kind != "recruitment" and current > target:
        raise ValueError("Target must be 1–1,000,000,000; completed must be between 0 and target.")
    people = [] if group.kind == "recruitment" else sorted(set(data.get("assignees") or []))
    if len(people) > 20 or any(not isinstance(p, str) or len(p) > 40 for p in people):
        raise ValueError("Choose up to 20 channel members.")
    if row_id:
        row = get_row(s, team, channel, section_id, row_id)
    else:
        if group.kind != "recruitment" and len(group.rows) >= 100:
            raise ValueError("Each section supports up to 100 roles or items.")
        row = ProjectRow(team_id=team, section_id=section_id)
        group.rows.append(row)
    row.title, row.current, row.target, row.assignees = title, current, target, json.dumps(people)
    row.population, row.visit = population, visit
    enqueue(s, team, f"project-save:{request_id}", "project_saved").done = True
    refresh_dashboard(s, team, channel)


FOCUS_LIMIT = 5


def focused_rows(group):
    try:
        ids = json.loads(getattr(group, "focus_row_ids", "[]") or "[]")
    except (TypeError, ValueError):
        ids = []
    if not isinstance(ids, list):
        ids = []
    if not ids and getattr(group, "focus_row_id", None):
        ids = [group.focus_row_id]
    indexed = {row.id: row for row in group.rows}
    return [indexed[row_id] for row_id in ids if isinstance(row_id, str) and row_id in indexed][:FOCUS_LIMIT]


def set_recruitment_focus(s, team, user, channel, section_id, row_ids, request_id):
    """Save a small shared list of existing named visit goals, scoped to one section."""
    require_editor(s, team, user, channel)
    group = get_section(s, team, channel, section_id)
    if group.kind != "recruitment":
        raise Denied("Choose a recruitment milestone.")
    key = f"project-focus:{section_id}:{request_id}"
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == key)):
        return
    if (
        not isinstance(row_ids, list)
        or len(row_ids) > FOCUS_LIMIT
        or any(not isinstance(r, str) for r in row_ids)
        or len(set(row_ids)) != len(row_ids)
    ):
        raise ValueError(f"Choose up to {FOCUS_LIMIT} distinct milestones.")
    ids = [get_row(s, team, channel, section_id, row_id).id for row_id in row_ids]
    group.focus_row_ids = json.dumps(ids)
    group.focus_row_id = ids[0] if ids else None
    enqueue(s, team, key, "project_saved").done = True
    refresh_dashboard(s, team, channel)


def select_population(s, team, channel, section_id, row_id):
    select_section(s, team, channel, section_id)
    group = get_section(s, team, channel, section_id)
    if group.kind != "recruitment":
        raise Denied("Population filters are only for recruitment sections.")
    population = None if row_id == "all" else get_row(s, team, channel, section_id, row_id).population
    d = s.get(Dashboard, (team, channel))
    d.population, d.section_page = population, 0


def save_population(s, team, user, channel, section_id, population, visits, target, request_id):
    """Create a named visit set atomically; a replay creates no extra entries."""
    require_editor(s, team, user, channel)
    group = get_section(s, team, channel, section_id)
    if group.kind != "recruitment":
        raise ValueError("Choose a Recruitment section.")
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == f"population-save:{request_id}")):
        return
    population = population.strip()
    names = [name.strip() for name in visits.splitlines() if name.strip()]
    if not population or len(population) > 40:
        raise ValueError("Name the population using up to 40 characters.")
    if not names or any(len(name) > 40 for name in names):
        raise ValueError("Add visit names, one per line, up to 40 characters each.")
    if len({name.casefold() for name in names}) != len(names):
        raise ValueError("Give each visit a different name.")
    if any((row.population or "").casefold() == population.casefold() for row in group.rows):
        raise ValueError("This population already exists. Use Add visit or edit an existing visit.")
    try:
        target = int(target)
    except (ValueError, TypeError):
        raise ValueError("Enter a whole-number goal.") from None
    if not 1 <= target <= 1_000_000_000:
        raise ValueError("Goal must be 1–1,000,000,000.")
    # Validate the entire batch before adding rows; save_row enforces section/population limits.
    for index, visit in enumerate(names):
        save_row(
            s,
            team,
            user,
            channel,
            section_id,
            {
                "population": population,
                "visit": visit,
                "current": 0,
                "target": target,
            },
            f"population:{request_id}:{index}",
        )
    enqueue(s, team, f"population-save:{request_id}", "project_saved").done = True
