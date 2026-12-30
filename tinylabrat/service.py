import json
import time
from datetime import datetime, timezone

from sqlalchemy import delete, select, update

from .models import (
    Dashboard,
    HubNotice,
    Job,
    ProjectRow,
    ProjectSection,
    Role,
    Task,
    TaskMember,
    UserHub,
    Workspace,
)

DEFAULT_REMINDERS = ["weekly", "48h", "24h", "daily", "creator"]
ITEM_COMPLETED = "Action item complete. Nice work!"
PART_COMPLETED = "Your part is complete. The action item remains open for other assignees."
COMPLETION_BANNERS = {ITEM_COMPLETED, PART_COMPLETED}
PERSONAL_PAGE_SIZE = 2
# Preserve legacy values and the existing database column. The two preferences
# are independent; only explicit recipient opt-in enables assignment DMs.
DAILY_DIGEST_MODES = {"daily", "daily_dm"}
IMMEDIATE_DM_MODES = {"daily_dm", "off_dm"}


def daily_digest_enabled(mode):
    return mode in DAILY_DIGEST_MODES


def immediate_dm_enabled(mode):
    return mode in IMMEDIATE_DM_MODES


def notification_preferences(daily, immediate):
    return ("daily" if daily else "off") + ("_dm" if immediate else "")


STATUSES = {
    "acknowledged": "Acknowledged",
    "in_progress": "In progress",
    "blocked": "Blocked",
    "completed": "Completed",
    "not_started": "Not started",
}


class Denied(ValueError):
    pass


class DeadlineError(ValueError):
    pass


def validate_deadline(value):
    try:
        due = float(value)
    except (TypeError, ValueError, OverflowError):
        raise DeadlineError("Choose a due date and time.") from None
    now = time.time()
    if not now < due < now + 5 * 366 * 86400:
        raise DeadlineError("Choose a deadline in the next five years.")
    return due


def workspace(s, team):
    w = s.scalar(select(Workspace).where(Workspace.id == team).with_for_update())
    if not w:
        raise Denied("Workspace is not installed.")
    return w


def enqueue(s, team, key, kind, task_id=None, payload=None, run_at=None):
    found = s.scalar(select(Job).where(Job.team_id == team, Job.key == key))
    if found:
        return found
    job = Job(
        team_id=team,
        key=key,
        kind=kind,
        task_id=task_id,
        payload=json.dumps(payload or {}),
        run_at=run_at if run_at is not None else time.time(),
    )
    s.add(job)
    s.flush()
    return job


def queue_home(s, team, user):
    """Caller holds the workspace lock; refresh a saved person's Home screen."""
    hub = s.get(UserHub, (team, user))
    if hub and hub.home_enabled:
        job = enqueue(s, team, f"home-refresh:{user}", "home_refresh", payload={"user": user})
        job.done, job.run_at, job.attempts = False, time.time(), 0
        job.last_error = None


def queue_hub(s, team, user, task_id=None, reason=None, banner=None):
    """Caller holds the workspace lock; one hub/refresh/digest stream per person."""
    hub = s.get(UserHub, (team, user))
    if not hub:
        hub = UserHub(team_id=team, user_id=user)
        s.add(hub)
        s.flush()
    if banner is not None:
        hub.banner = banner
    job = enqueue(s, team, f"hub-refresh:{user}", "hub_refresh", payload={"user": user})
    job.done, job.run_at, job.attempts = False, time.time(), 0
    job.last_error = None
    queue_home(s, team, user)
    if reason == "assignment" and task_id:
        task = s.scalar(select(Task).where(Task.team_id == team, Task.id == task_id))
        if task:
            hub.banner = "🆕 New task assigned to you."
            hub.mode = "active"
            # Open on the page containing the assignment, even from Completed/Delegated.
            items = personal_tasks(s, team, user)
            hub.page = next((i // 8 for i, item in enumerate(items) if item.id == task_id), 0)
            try:
                state = json.loads(hub.home_state or "{}")
            except (ValueError, TypeError):
                state = {}
            if not isinstance(state, dict):
                state = {}
            if state.get("channel") != task.channel_id:
                state = {"composer": state.get("composer", 0)}
            state.update(view="mine", filter="active", task_channel="all")
            preferences = state.get("personal_expanded", {})
            if not isinstance(preferences, dict):
                preferences = {}
            preferences[task.channel_id] = True
            state["personal_expanded"] = preferences
            home_items = items
            state["task_page"] = next(
                (i // PERSONAL_PAGE_SIZE for i, item in enumerate(home_items) if item.id == task_id), 0
            )
            hub.home_state = json.dumps(state)
        # Freeze the route on the unique assignment job. Old queued jobs remain
        # Activity-only; opting in must never send an immediate DM retroactively.
        enqueue(
            s,
            team,
            f"assignment-notice:{task_id}:{user}",
            "assignment_notice",
            task_id,
            {"user": user, "delivery": "dm" if immediate_dm_enabled(hub.notification_mode) else "activity"},
        )
    if (
        reason
        and task_id
        and daily_digest_enabled(hub.notification_mode)
        and not (reason == "assignment" and immediate_dm_enabled(hub.notification_mode))
    ):
        notice = s.get(HubNotice, (team, user, task_id))
        if notice:
            if notice.reason != reason and ({notice.reason, reason} & {"assignment", "both"}):
                notice.reason = "both"
            elif notice.reason != "both":
                notice.reason = reason
        else:
            s.add(HubNotice(team_id=team, user_id=user, task_id=task_id, reason=reason))
        due = max(time.time() + 60, hub.last_digest_at + 86400)
        digest = enqueue(s, team, f"hub-digest:{user}", "hub_digest", payload={"user": user}, run_at=due)
        digest.run_at = due if digest.done else min(digest.run_at, due)
        digest.done, digest.attempts = False, 0
    return hub


def create_task(s, team, user, data, request_id):
    # Slack entry points verify the actor and assignees belong to this channel.
    workspace(s, team)
    existing = s.scalar(select(Job).where(Job.team_id == team, Job.key == f"create:{request_id}"))
    if existing:
        return s.scalar(select(Task).where(Task.team_id == team, Task.id == existing.task_id))
    title = data["title"].strip()
    description = data.get("description", "").strip()
    due = validate_deadline(data.get("due_at"))
    priority = data.get("priority", "normal")
    reminders = set(data.get("reminders", DEFAULT_REMINDERS))
    people = sorted(
        set(data.get("assignee_ids") or ([data["assignee_id"]] if data.get("assignee_id") else []))
    )
    if not people or len(people) > 500:
        raise ValueError("Choose between 1 and 500 channel members.")
    if not title or len(title) > 150 or len(description) > 1500:
        raise ValueError("Use a title up to 150 and description up to 1500 characters.")
    if priority not in {"low", "normal", "high"} or reminders - (set(DEFAULT_REMINDERS) | {"due", "overdue"}):
        raise ValueError("Invalid task preferences.")
    t = Task(
        team_id=team,
        creator_id=user,
        title=title,
        description=description,
        channel_id=data["channel_id"],
        assignee_id=people[0],
        due_at=due,
        priority=priority,
    )
    s.add(t)
    t.members = [TaskMember(team_id=team, user_id=person) for person in people]
    s.flush()
    enqueue(s, team, f"create:{request_id}", "task_message", t.id)
    for person in people:
        queue_hub(s, team, person, t.id, "assignment")
    creator_hub = queue_hub(s, team, user)
    try:
        state = json.loads(creator_hub.home_state or "{}")
    except (ValueError, TypeError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    state["composer"] = int(state.get("composer", 0)) + 1
    creator_hub.home_state = json.dumps(state)
    for name, at in [
        ("weekly", time.time() + 7 * 86400),
        ("48h", due - 2 * 86400),
        ("24h", due - 86400),
        ("due", due),
        ("overdue", due + 60),
        ("daily", due + 60),
    ]:
        if name == "weekly" and at >= due - 7 * 86400:
            continue
        if name in reminders and at >= time.time():
            enqueue(
                s,
                team,
                f"reminder:{t.id}:{name}",
                "reminder",
                t.id,
                {"label": name, "creator": "creator" in reminders},
                at,
            )
    refresh_dashboard(s, team, t.channel_id)
    return t


def change_status(s, team, user, task_id, status, request_id):
    workspace(s, team)
    t = s.scalar(select(Task).where(Task.team_id == team, Task.id == task_id))
    if not t or user not in {m.user_id for m in t.members}:
        raise Denied("You cannot modify this task.")
    if status not in STATUSES or status == "not_started":
        raise ValueError("Invalid status.")
    if t.status == "completed":
        return t
    # A repeated delivery must never revert a later status.
    if s.scalar(select(Job).where(Job.team_id == team, Job.key == f"action:{request_id}")):
        return t
    member = next((m for m in t.members if m.user_id == user), None)
    if not member:
        raise Denied("These buttons update your own assignment. Only an assignee can change their progress.")
    if member.status == "completed":
        return t
    member.status = status
    if status == "completed":
        member.completed_at = time.time()
        s.execute(
            delete(HubNotice).where(
                HubNotice.team_id == team,
                HubNotice.user_id == user,
                HubNotice.task_id == t.id,
                HubNotice.reason != "creator",
            )
        )
    states = [m.status for m in t.members]
    t.status = (
        "completed"
        if all(x == "completed" for x in states)
        else "blocked"
        if "blocked" in states
        else "in_progress"
        if any(x in {"in_progress", "completed"} for x in states)
        else "acknowledged"
        if "acknowledged" in states
        else "not_started"
    )
    if t.status == "completed":
        t.completed_at = time.time()
        s.execute(delete(HubNotice).where(HubNotice.team_id == team, HubNotice.task_id == t.id))
        s.execute(
            update(Job)
            .where(Job.team_id == team, Job.task_id == t.id, Job.kind == "reminder")
            .values(done=True)
        )
    enqueue(s, team, f"action:{request_id}", "task_message", t.id)
    hub = s.get(UserHub, (team, user))
    if hub and hub.banner in {"🆕 New task assigned to you.", f"🆕 New task: {t.title}"}:
        hub.banner = ""
    if status == "completed":
        queue_hub(s, team, user, banner=ITEM_COMPLETED if t.status == "completed" else PART_COMPLETED)
    elif hub and hub.banner in COMPLETION_BANNERS:
        hub.banner = ""
    refresh_dashboard(s, team, t.channel_id)
    return t


def refresh_dashboard(s, team, channel):
    # Coalesce pending refreshes under the workspace lock.
    for hub in s.scalars(select(UserHub).where(UserHub.team_id == team, UserHub.home_enabled.is_(True))):
        try:
            selected = json.loads(hub.home_state or "{}")
        except (ValueError, TypeError):
            selected = {}
        if isinstance(selected, dict) and selected.get("channel") == channel:
            queue_home(s, team, hub.user_id)


def queue_channel_shortcut(s, team, channel, *, create=False):
    """One-shot channel work, only for an explicit preference or legacy retirement."""
    job = enqueue(s, team, f"dashboard:{channel}", "dashboard", payload={"channel": channel})
    job.payload = json.dumps({"channel": channel, "create": create, "request": str(time.time_ns())})
    job.done, job.run_at, job.attempts, job.last_error = False, time.time(), 0, None


def set_channel_shortcut(s, team, channel, enabled):
    from .home import home_url

    w = workspace(s, team)
    d = s.get(Dashboard, (team, channel))
    if not d:
        raise Denied("Open this project in Home first.")
    if enabled and not home_url(team, w.app_id):
        raise Denied("Open tinyLabRat Home once, then try again.")
    d.shortcut_enabled = enabled
    queue_channel_shortcut(s, team, channel, create=enabled)


def open_project_home(s, team, user, channel):
    """Legacy entry points select Home; they never create a channel dashboard."""
    from .home import home_state

    enable_dashboard(s, team, user, channel)
    hub = s.get(UserHub, (team, user))
    if not hub:
        hub = UserHub(team_id=team, user_id=user, home_enabled=True)
        s.add(hub)
        s.flush()
    state = home_state(hub)
    state.update(view="project", channel=channel, section="overview", task_page=0, visit_page=0)
    state.pop("population", None)
    hub.home_state, hub.home_enabled = json.dumps(state), True
    queue_home(s, team, user)


def reset_interfaces(s, team):
    """Reset presentation on startup, retaining task data and delivery schedules."""
    workspace(s, team)
    hubs = list(s.scalars(select(UserHub).where(UserHub.team_id == team)))
    for hub in hubs:
        hub.mode, hub.page, hub.banner = "active", 0, ""
        try:
            old_home = json.loads(hub.home_state or "{}")
        except (ValueError, TypeError):
            old_home = {}
        channel = old_home.get("channel") if isinstance(old_home, dict) else None
        hub.home_state = json.dumps({"view": "mine", **({"channel": channel} if channel else {})})
        # Prepublish Home for known people: don't depend on a tab-open event after patches.
        hub.home_enabled = True
        queue_home(s, team, hub.user_id)
        if hub.message_ts or hub.welcomed_at:
            queue_hub(s, team, hub.user_id)
            job = s.scalar(select(Job).where(Job.team_id == team, Job.key == f"hub-refresh:{hub.user_id}"))
            job.payload = json.dumps({"user": hub.user_id, "reset": True})
    dashboards = list(s.scalars(select(Dashboard).where(Dashboard.team_id == team)))
    for dashboard in dashboards:
        dashboard.section_id, dashboard.section_page, dashboard.population = None, 0, None
        refresh_dashboard(s, team, dashboard.channel_id)
        if dashboard.message_ts and dashboard.message_kind == "legacy":
            queue_channel_shortcut(s, team, dashboard.channel_id)
    return len(hubs), len(dashboards)


def enable_dashboard(s, team, user, channel):
    workspace(s, team)
    if not s.get(Dashboard, (team, channel)):
        s.add(Dashboard(team_id=team, channel_id=channel))
    refresh_dashboard(s, team, channel)


def tasks(s, team, channel=None, user=None, overdue=False):
    query = select(Task).where(Task.team_id == team)
    if channel:
        query = query.where(Task.channel_id == channel)
    if user:
        query = query.where(Task.members.any(TaskMember.user_id == user) | (Task.creator_id == user))
    if overdue:
        query = query.where(Task.due_at < time.time(), Task.status != "completed")
    return list(s.scalars(query.order_by(Task.due_at)))


def personal_tasks(s, team, user, mode="active"):
    """Personal completion is independent of teammates' remaining work."""
    query = select(Task).where(Task.team_id == team)
    if mode == "delegated":
        query = query.where(Task.creator_id == user, Task.status != "completed")
    else:
        status = TaskMember.status == "completed" if mode == "completed" else TaskMember.status != "completed"
        query = query.where(
            Task.members.any((TaskMember.user_id == user) & status & TaskMember.hidden.is_(False))
        )
    return list(s.scalars(query.order_by(Task.due_at, Task.id)))


def clear_completed(s, team, user):
    workspace(s, team)
    result = s.execute(
        update(TaskMember)
        .where(
            TaskMember.team_id == team,
            TaskMember.user_id == user,
            TaskMember.status == "completed",
            TaskMember.hidden.is_(False),
        )
        .values(hidden=True)
    )
    hub = queue_hub(s, team, user, banner="Completed tasks cleared from your list. Great work! 🎉")
    hub.page = 0
    return result.rowcount


def delete_workspace(s, team):
    # Explicit child deletion also works in SQLite tests without FK pragmas.
    for model in (Job, HubNotice, UserHub, TaskMember, Task, ProjectRow, ProjectSection, Dashboard, Role):
        s.execute(delete(model).where(model.team_id == team))
    s.execute(delete(Workspace).where(Workspace.id == team))


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()
