"""Persistent transactional outbox; PostgreSQL workspace locks serialize each tenant."""

import json
import logging
import time
import uuid

from slack_sdk.errors import SlackApiError
from sqlalchemy import delete, select

from .blocks import button, channel_shortcut_blocks, header, hub_blocks, section
from .config import settings
from .db import sessions
from .home import home_state, home_url, home_view, load_channel_names, load_project, standard_home
from .models import Dashboard, HubNotice, Job, OAuthState, Task, TaskMember, UserHub, Workspace
from .service import (
    Denied,
    create_task,
    daily_digest_enabled,
    enqueue,
    immediate_dm_enabled,
    personal_tasks,
    queue_hub,
)
from .slack import client_for, everyone_in_channel

log = logging.getLogger(__name__)
MISSING = {"message_not_found", "invalid_ts", "cant_update_message"}
PERMANENT = {
    "channel_not_found",
    "not_in_channel",
    "is_archived",
    "user_not_found",
    "account_inactive",
    "missing_scope",
    "invalid_auth",
    "token_revoked",
    "not_authed",
    "restricted_action",
    "cant_delete_message",
    "user_not_in_channel",
}


def post(client, job, channel, text, blocks=None, suffix="", metadata=None):
    return client.chat_postMessage(
        channel=channel,
        text=text,
        blocks=blocks,
        client_msg_id=str(uuid.uuid5(uuid.NAMESPACE_URL, job.id + suffix)),
        unfurl_links=False,
        unfurl_media=False,
        parse="none",
        **({"metadata": metadata} if metadata is not None else {}),
    )


def render_hub(s, job, client, config, user, notification=None):
    hub = s.get(UserHub, (job.team_id, user))
    if not hub:
        hub = UserHub(team_id=job.team_id, user_id=user)
        s.add(hub)
        s.flush()
    items = personal_tasks(s, job.team_id, user, hub.mode)
    active = personal_tasks(s, job.team_id, user) if hub.home_enabled else []
    channels = load_channel_names(client, [*items, *active], user)
    items = [t for t in items if t.channel_id in channels]
    if (hub.banner or "").startswith("🆕 New task:"):
        hub.banner = ""
    blocks = hub_blocks(items, user, hub, config.product_name)
    url = home_url(job.team_id, s.get(Workspace, job.team_id).app_id)
    if hub.home_enabled and url:
        active = [t for t in active if t.channel_id in channels]
        blocks = [
            header("Task Hub"),
            *(
                [section(hub.banner.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))]
                if hub.banner
                else []
            ),
            section(f"*{len(active)} open tasks* · {sum(t.due_at < time.time() for t in active)} overdue"),
            {
                "type": "actions",
                "elements": [button("Open Task Hub", "home_channel_link", "home", url=url, style="primary")],
            },
        ]
    rotate = hub.message_ts and hub.created_at <= time.time() - 89 * 86400
    if hub.message_ts and not rotate:
        try:
            client.chat_update(
                channel=hub.channel_id,
                ts=hub.message_ts,
                text="Task Hub",
                blocks=blocks,
                **({"metadata": notification} if notification is not None else {}),
            )
        except SlackApiError as error:
            if error.response.get("error") not in MISSING:
                raise
            hub.message_ts = None
    if not hub.message_ts or rotate:
        old = hub.message_ts
        hub.channel_id = client.conversations_open(users=user)["channel"]["id"]
        first = not hub.welcomed_at
        hub.message_ts = post(
            client,
            job,
            hub.channel_id,
            "Welcome! Your Task Hub is here." if first else "Task Hub",
            blocks,
            suffix=f"hub:{int(time.time() // 60)}",
        )["ts"]
        hub.created_at = time.time()
        if first:
            hub.welcomed_at = time.time()
            # The welcome already delivers a notification and contains current tasks.
            hub.last_digest_at = time.time()
            s.execute(delete(HubNotice).where(HubNotice.team_id == job.team_id, HubNotice.user_id == user))
        if old and old != hub.message_ts:
            enqueue(
                s,
                job.team_id,
                f"cleanup:{hub.channel_id}:{old}",
                "message_cleanup",
                payload={"channel": hub.channel_id, "ts": old},
            )
    # Withdraw only known, bot-owned per-task DMs from the previous version.
    for member in s.scalars(
        select(TaskMember).where(
            TaskMember.team_id == job.team_id, TaskMember.user_id == user, TaskMember.dm_ts.is_not(None)
        )
    ):
        if member.dm_ts != hub.message_ts:
            enqueue(
                s,
                job.team_id,
                f"cleanup:{member.dm_channel}:{member.dm_ts}",
                "message_cleanup",
                payload={"channel": member.dm_channel, "ts": member.dm_ts},
            )
        member.dm_channel, member.dm_ts = None, None
    return hub


def notify_hub(s, job, client, hub, summary, suffix):
    """Post the opted-in daily reminder digest, retiring the previous short notice."""
    workspace = s.get(Workspace, job.team_id)
    link = (
        home_url(job.team_id, workspace.app_id)
        or client.chat_getPermalink(channel=hub.channel_id, message_ts=hub.message_ts)["permalink"]
    )
    old = hub.digest_ts
    hub.digest_ts = post(
        client,
        job,
        hub.channel_id,
        summary,
        blocks=[
            {"type": "section", "text": {"type": "mrkdwn", "text": summary}},
            {
                "type": "actions",
                "elements": [
                    {"type": "button", "text": {"type": "plain_text", "text": "Open task hub"}, "url": link}
                ],
            },
        ],
        suffix=suffix,
        metadata={
            "event_type": "notification",
            "event_payload": {
                "notification_type": "info",
                "title": "Your daily task digest",
                "source": {"ref_id": job.id},
                "category": "reminder",
                "urgency": "normal",
            },
        },
    )["ts"]
    if old and old != hub.message_ts and old != hub.digest_ts:
        enqueue(
            s,
            job.team_id,
            f"cleanup:{hub.channel_id}:{old}",
            "message_cleanup",
            payload={"channel": hub.channel_id, "ts": old},
        )


def digest_hub(s, job, client, config, user):
    hub = render_hub(s, job, client, config, user)
    notices = list(
        s.scalars(select(HubNotice).where(HubNotice.team_id == job.team_id, HubNotice.user_id == user))
    )
    valid, pending = [], {}
    for notice in notices:
        t = s.scalar(select(Task).where(Task.team_id == job.team_id, Task.id == notice.task_id))
        m = next((m for m in t.members if m.user_id == user), None) if t else None
        eligible = t and (
            (notice.reason == "creator" and t.creator_id == user and t.status != "completed")
            or (notice.reason == "assignment" and m and m.status == "not_started")
            or (notice.reason not in {"creator", "assignment"} and m and m.status != "completed")
        )
        if eligible:
            valid.append(notice)
            pending[t.id] = t
        else:
            s.delete(notice)
    active = personal_tasks(s, job.team_id, user)
    channels = load_channel_names(client, [*active, *pending.values()], user) if valid else {}
    for notice in valid:
        if pending[notice.task_id].channel_id not in channels:
            s.delete(notice)
    pending = {key: t for key, t in pending.items() if t.channel_id in channels}
    valid = [notice for notice in valid if notice.task_id in pending]
    if not valid or not daily_digest_enabled(hub.notification_mode):
        for notice in valid:
            s.delete(notice)
        return
    if hub.last_digest_at + 86400 > time.time():
        job.done, job.run_at = False, hub.last_digest_at + 86400
        return
    active = list({t.id: t for t in [*active, *pending.values()] if t.channel_id in channels}.values())
    overdue = sum(t.due_at < time.time() for t in active)
    now = time.time()
    due_soon = sum(now <= t.due_at <= now + 86400 for t in active)
    new = sum(
        n.reason in {"assignment", "both"}
        and any(m.user_id == user and m.status == "not_started" for m in pending[n.task_id].members)
        for n in valid
    )
    summary = f"Your daily task digest: {len(valid)} task update(s) · {new} new · {due_soon} due in 24 hours · {overdue} overdue."
    notify_hub(s, job, client, hub, summary, f"digest:{int(time.time() // 86400)}")
    hub.last_digest_at = time.time()
    for notice in valid:
        s.delete(notice)


def deliver(s, job, client, config):
    data = json.loads(job.payload)
    if job.kind == "home_refresh":
        user = data["user"]
        hub = s.get(UserHub, (job.team_id, user))
        if hub and hub.home_enabled:
            try:
                items = []
                active = []
                completed = []
                project = (
                    load_project(s, job.team_id, user, hub, client)
                    if home_state(hub).get("view") == "project"
                    else None
                )
                if (hub.banner or "").startswith("🆕 New task:"):
                    hub.banner = ""
                names = None
                if home_state(hub).get("view") != "project":
                    items = personal_tasks(s, job.team_id, user, hub.mode)
                    names = load_channel_names(client, items, user)
                    items = [t for t in items if t.channel_id in names]
                view = home_view(
                    items,
                    active,
                    user,
                    hub,
                    project=project,
                    completed_items=completed,
                    channel_names=names,
                )
                try:
                    client.views_publish(user_id=user, view=view)
                except SlackApiError as error:
                    if error.response.get("error") not in {
                        "invalid_block",
                        "invalid_blocks",
                        "invalid_arguments",
                        "invalid_view",
                    } or not any(
                        b["type"] in {"layout", "container", "alert"} or "level" in b for b in view["blocks"]
                    ):
                        raise
                    client.views_publish(user_id=user, view=standard_home(view))
            except SlackApiError as error:
                if error.response.get("error") != "not_enabled":
                    raise
                # One notice per workspace/startup; keep the existing DM hub working.
                for saved in s.scalars(select(UserHub).where(UserHub.team_id == job.team_id)):
                    saved.home_enabled = False
                log.warning(
                    "Home tab is disabled in this Slack app. Open api.slack.com/apps → tinyLabRat → App Home → Home Tab: ON. Save, reload Slack, then restart the bot."
                )
                return
            job.done, job.run_at = False, time.time() + 3600
        return
    if job.kind == "hub_refresh":
        hub = render_hub(s, job, client, config, data["user"], notification={} if data.get("reset") else None)
        if data.get("reset"):
            job.payload = json.dumps({"user": data["user"]})
        job.done, job.run_at = False, min(time.time() + 3600, hub.created_at + 89 * 86400)
        return
    if job.kind == "hub_digest":
        digest_hub(s, job, client, config, data["user"])
        return
    if job.kind == "message_cleanup":
        try:
            client.chat_delete(channel=data["channel"], ts=data["ts"])
        except SlackApiError as error:
            if error.response.get("error") not in MISSING:
                raise
        return
    if job.kind == "channel_welcome":
        w = s.get(Workspace, job.team_id)
        if data["user"] == w.bot_id:
            people = everyone_in_channel(client, data["channel"], w.bot_id, w.bot_id)
        else:
            from .slack import check_channel

            check_channel(client, data["channel"], [w.bot_id, data["user"]])
            profile = client.users_info(user=data["user"])["user"]
            people = (
                []
                if profile.get("is_bot") or profile.get("is_app_user") or profile.get("deleted")
                else [data["user"]]
            )
        for person in people:
            queue_hub(s, job.team_id, person)
        return
    if job.kind == "everyone_request":
        w = s.get(Workspace, job.team_id)
        try:
            data["data"]["assignee_ids"] = everyone_in_channel(
                client, data["data"]["channel_id"], data["creator"], w.bot_id
            )
            create_task(s, job.team_id, data["creator"], data["data"], data["request"])
        except (Denied, ValueError):
            queue_hub(
                s,
                job.team_id,
                data["creator"],
                banner="Task was not assigned. Check channel membership, assignees and the deadline, then try again.",
            )
        except SlackApiError as error:
            if error.response.get("error") != "missing_scope":
                raise
            queue_hub(
                s,
                job.team_id,
                data["creator"],
                banner="Check the bot permissions for this assignment. Everyone requires users:read and private projects require groups:read. Reinstall the existing app after adding a scope.",
            )
        return
    t = (
        s.scalar(select(Task).where(Task.team_id == job.team_id, Task.id == job.task_id))
        if job.task_id
        else None
    )
    if job.task_id and not t:
        return
    if job.kind == "assignment_notice":
        user = data["user"]
        member = next((m for m in t.members if m.user_id == user), None)
        if not member or member.status != "not_started" or t.status == "completed":
            return
        if t.channel_id not in load_channel_names(client, [t], user):
            return
        hub = queue_hub(s, job.team_id, user)
        if data.get("delivery") == "dm":
            # Respect revocation before a pending delivery or retry. Do not
            # switch to another route after a potentially accepted DM.
            if not immediate_dm_enabled(hub.notification_mode):
                return
            dm = client.conversations_open(users=user)["channel"]["id"]
            if not isinstance(dm, str) or not dm.startswith("D"):
                raise Denied("Open the assigned user's direct message.")
            url = home_url(job.team_id, s.get(Workspace, job.team_id).app_id)
            message = "You have a new action item in tinyLabRat. Open Action Items to review."
            blocks = [section(message)]
            if url:
                blocks.append(
                    {
                        "type": "actions",
                        "elements": [button("Open Action Items", "home_channel_link", "home", url=url)],
                    }
                )
            # Do not expose task titles, project names or content in a push
            # preview. This is one normal DM, not a metadata Activity alert.
            post(client, job, dm, message, blocks, suffix="assignment-dm")
            return
        # Standard notification metadata may surface this existing message in Activity.
        # Slack does not promise a fresh push/unread badge on every metadata update.
        # Metadata is workspace-visible: keep task titles and member/channel IDs out.
        render_hub(
            s,
            job,
            client,
            config,
            user,
            notification={
                "event_type": "notification",
                "event_payload": {
                    "notification_type": "info",
                    "title": "New task in your Task Hub",
                    "source": {"ref_id": job.id},
                    "urgency": "normal",
                    "category": "agent_update",
                },
            },
        )
    elif job.kind == "task_message":
        for person in {m.user_id for m in t.members} | {t.creator_id}:
            queue_hub(s, job.team_id, person)
        # Withdraw old public detail cards when upgrading an existing installation.
        if t.message_ts:
            try:
                client.chat_delete(channel=t.channel_id, ts=t.message_ts)
            except SlackApiError as error:
                if error.response.get("error") not in MISSING:
                    raise
            t.message_ts = None
    elif job.kind in {"private_card", "assignment"}:
        user = data.get("user", t.assignee_id)
        queue_hub(s, job.team_id, user)
    elif job.kind == "ephemeral":
        queue_hub(s, job.team_id, data["user"])
    elif job.kind == "encouragement":
        queue_hub(s, job.team_id, data["user"], banner=data["text"])
    elif job.kind == "reminder":
        if t.status == "completed":
            return
        # After downtime, send the latest due reminder rather than a burst of missed stages.
        newer = s.scalar(
            select(Job.id)
            .where(
                Job.team_id == job.team_id,
                Job.task_id == t.id,
                Job.kind == "reminder",
                Job.done.is_(False),
                Job.run_at > job.run_at,
                Job.run_at <= time.time(),
            )
            .limit(1)
        )
        if newer:
            return
        unfinished = [m for m in t.members if m.status != "completed"]
        for member in unfinished:
            queue_hub(s, job.team_id, member.user_id, t.id, "reminder")
        if data.get("creator") and data["label"] in {"overdue", "daily"}:
            queue_hub(s, job.team_id, t.creator_id, t.id, "creator")
        if data["label"] == "daily":
            job.done = False
            # Skip missed intervals rather than sending a backlog after downtime.
            job.run_at = time.time() + 86400
            data.pop("sent", None)
            job.payload = json.dumps(data)
        elif data["label"] == "weekly" and time.time() + 7 * 86400 < t.due_at - 7 * 86400:
            job.done, job.run_at = False, time.time() + 7 * 86400
            data.pop("sent", None)
            job.payload = json.dumps(data)
    elif job.kind == "dashboard":
        d = s.get(Dashboard, (job.team_id, data["channel"]))
        if not d:
            return
        # Old recurring jobs are consumed once. Task edits and startup never repost a pin.
        if not d.shortcut_enabled:
            if d.message_ts and d.message_kind != "retired":
                try:
                    client.pins_remove(channel=d.channel_id, timestamp=d.message_ts)
                except SlackApiError as error:
                    if error.response.get("error") not in {"no_pin", "message_not_found", "invalid_ts"}:
                        raise
                d.pinned = False
                try:
                    client.chat_update(
                        channel=d.channel_id,
                        ts=d.message_ts,
                        text="Project Dashboard has moved to tinyLabRat → Home.",
                        blocks=[],
                    )
                except SlackApiError as error:
                    if error.response.get("error") not in MISSING:
                        raise
                    d.message_ts = None
                d.message_kind = "retired"
            return
        blocks = channel_shortcut_blocks(d.team_id, d.channel_id, s.get(Workspace, job.team_id).app_id)
        if not blocks:
            raise Denied("Open Home before enabling the channel shortcut.")
        if d.message_ts:
            try:
                client.chat_update(
                    channel=d.channel_id,
                    ts=d.message_ts,
                    text="Open Project Dashboard in tinyLabRat Home",
                    blocks=blocks,
                )
            except SlackApiError as error:
                if error.response.get("error") not in MISSING:
                    raise
                d.message_ts, d.pinned = None, False
        # Only a deliberate opt-in/re-pin may create a message, including when one expired.
        if not d.message_ts and data.get("create"):
            d.message_ts = post(
                client,
                job,
                d.channel_id,
                "Open Project Dashboard in tinyLabRat Home",
                blocks,
                suffix=data.get("request", ""),
            )["ts"]
            d.pinned, d.refreshed_at = False, time.time()
        if not d.message_ts:
            return
        try:
            client.pins_add(channel=d.channel_id, timestamp=d.message_ts)
        except SlackApiError as error:
            if error.response.get("error") != "already_pinned":
                raise
        d.pinned = True
        d.message_kind = "shortcut"


def tick(factory=None, config=None, client_factory=client_for):
    factory, config = factory or sessions(), config or settings()
    # Select a tenant with due work. Locking this row also serializes completion with reminder sends.
    with factory.begin() as s:
        w = s.scalar(
            select(Workspace)
            .where(
                Workspace.id.in_(select(Job.team_id).where(Job.done.is_(False), Job.run_at <= time.time()))
            )
            .order_by(Workspace.id)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if not w:
            return False
        job = s.scalar(
            select(Job)
            .where(Job.team_id == w.id, Job.done.is_(False), Job.run_at <= time.time())
            .order_by(Job.run_at)
            .limit(1)
        )
        job.done = True
        try:
            deliver(s, job, client_factory(s, w.id, config), config)
            job.last_error = None
        except SlackApiError as error:
            code = error.response.get("error", "slack_error")
            job.attempts += 1
            job.last_error = code[:80]  # Never persist response bodies, task contents or tokens.
            if error.response.status_code == 429:
                delay = int(error.response.headers.get("Retry-After", "60"))
            else:
                delay = min(3600, 2 ** min(job.attempts, 11))
            job.done = code in PERMANENT or job.attempts >= 20
            job.run_at = time.time() + delay
            log.warning("Slack job failed kind=%s code=%s", job.kind, code)
        except Denied:
            # Stale join events/backfills can refer to channels the bot has left.
            job.last_error = "channel_access_denied"
            job.done = True
        except Exception:
            job.attempts += 1
            job.last_error = "delivery_error"
            job.done = job.attempts >= 20
            job.run_at = time.time() + min(3600, 2 ** min(job.attempts, 11))
            log.warning("Job delivery failed kind=%s", job.kind)
    return True


def main():
    logging.basicConfig(level=logging.INFO)
    last_cleanup = 0
    while True:
        try:
            if time.time() - last_cleanup > 3600:
                with sessions().begin() as s:
                    s.execute(delete(OAuthState).where(OAuthState.expires < time.time()))
                last_cleanup = time.time()
            if not tick():
                time.sleep(settings().worker_poll_seconds)
        except Exception:
            log.error("Worker unavailable; retrying")
            time.sleep(5)


if __name__ == "__main__":
    main()
