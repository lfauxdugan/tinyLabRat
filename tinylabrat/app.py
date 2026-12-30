import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from urllib.parse import urlencode

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from slack_bolt import App
from slack_bolt.authorization import AuthorizeResult
from slack_bolt.request import BoltRequest
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError
from slack_sdk.signature import SignatureVerifier
from sqlalchemy import delete, select
from starlette.concurrency import run_in_threadpool

from .blocks import (
    assignment_modal,
    button,
    channel_shortcut_blocks,
    channel_shortcut_modal,
    hub_dashboard_modal,
    hub_settings_modal,
    odoo_export_modal,
    personal_tasks_modal,
    section,
    task_blocks,
    task_detail_modal,
)
from .branding import COMMAND, LEGACY_COMMAND, LEGACY_OAUTH_COOKIE, OAUTH_COOKIE
from .config import SCOPES, settings
from .db import sessions
from .home import (
    assignment_channel,
    home_state,
    home_url,
    load_channel_names,
    standard_home,
)
from .logging import vendor_logger
from .models import Dashboard, HubNotice, Job, OAuthState, Task, UserHub, Workspace
from .project_blocks import (
    KINDS,
    editor_modal,
    editor_picker_modal,
    focus_milestones_modal,
    focus_option,
    population_modal,
    row_modal,
    section_modal,
)
from .projects import (
    SectionTextError,
    delete_note,
    delete_section,
    get_row,
    get_section,
    require_editor,
    save_population,
    save_row,
    save_section,
    sections,
    select_population,
    select_section,
    set_recruitment_focus,
)
from .service import (
    DEFAULT_REMINDERS,
    DeadlineError,
    Denied,
    change_status,
    clear_completed,
    create_task,
    delete_workspace,
    enable_dashboard,
    enqueue,
    immediate_dm_enabled,
    notification_preferences,
    open_project_home,
    personal_tasks,
    queue_home,
    queue_hub,
    refresh_dashboard,
    set_channel_shortcut,
    tasks,
    validate_deadline,
    workspace,
)
from .slack import check_channel, cipher, joined_project_options

# Slack SDK error messages can contain request/response bodies. Never log them.
logging.getLogger("slack_bolt").setLevel(logging.CRITICAL)
logging.getLogger("slack_sdk").setLevel(logging.CRITICAL)


def build_bolt(config=None, factory=None, claim_owner=None):
    config, factory = config or settings(), factory or sessions()

    def authorize(enterprise_id, team_id, user_id):
        with factory() as s:
            w = s.get(Workspace, team_id)
            if not w:
                return None
            return AuthorizeResult(
                enterprise_id=enterprise_id,
                team_id=team_id,
                bot_token=cipher(config).decrypt(w.token.encode()).decode(),
                bot_user_id=w.bot_id,
            )

    bolt = App(
        signing_secret=config.slack_signing_secret,
        authorize=authorize,
        process_before_response=True,
        logger=vendor_logger,
    )

    @bolt.middleware
    def remember_connected_app(body, next):
        # Bolt has verified the request/Socket Mode envelope. IDs are not credentials.
        app_id = body.get("api_app_id")
        team = body.get("team_id") or body.get("team", {}).get("id")
        interactive = body.get("type") in {"block_actions", "view_submission"} or body.get("command")
        home_open = body.get("event", {}).get("type") == "app_home_opened"
        if (
            (interactive or home_open)
            and isinstance(app_id, str)
            and re.fullmatch(r"A[A-Z0-9]{5,39}", app_id)
            and team
        ):
            with factory.begin() as s:
                w = s.get(Workspace, team)
                if w and not w.app_id:
                    w.app_id = app_id
                    for d in s.scalars(select(Dashboard).where(Dashboard.team_id == team)):
                        refresh_dashboard(s, team, d.channel_id)
        next()

    def personal_view(client, team, user, page=0, mode="active"):
        mode = mode if mode in {"active", "completed", "delegated"} else "active"
        with factory() as s:
            items = personal_tasks(s, team, user, mode)
            channels = load_channel_names(client, items, user)
            return personal_tasks_modal([t for t in items if t.channel_id in channels], user, page, mode)

    def mine_state(view):
        try:
            state = json.loads(view.get("private_metadata", "{}"))
            return int(state.get("page", 0)), state.get("mode", "active")
        except (ValueError, TypeError):
            return 0, "active"

    def refresh_personal(client, body, page=None, mode=None):
        view = body["view"]
        old_page, old_mode = mine_state(view)
        client.views_update(
            view_id=view["id"],
            hash=view.get("hash"),
            view=personal_view(
                client,
                body["team"]["id"],
                body["user"]["id"],
                old_page if page is None else page,
                old_mode if mode is None else mode,
            ),
        )

    def selected_project(values):
        field = values.get("project", {})
        choice = field.get("project_choice") or field.get("value") or {}
        channel = (choice.get("selected_option") or {}).get("value") or choice.get("selected_conversation")
        if not channel:
            raise ValueError("Choose a project channel you and the bot belong to.")
        return channel

    @bolt.options(re.compile(r"^(home_project|project_choice)$"))
    def project_options(ack, body, client):
        team = body.get("team", {}).get("id")
        user = body.get("user", {}).get("id")
        if not team or not user:
            ack(options=[])
            return
        try:
            with factory() as s:
                workspace(s, team)
            ack(options=joined_project_options(client, user, body.get("value") or ""))
        except (Denied, SlackApiError, ValueError):
            ack(options=[])

    @bolt.options(re.compile(r"^focus_select:[^:]+:[^:]+$"))
    def recruitment_focus_options(ack, body, client):
        try:
            _, channel, group_id = body["action_id"].split(":")
            team, user = body["team"]["id"], body["user"]["id"]
            query = (body.get("value") or "").strip().casefold()
            check_channel(client, channel, [user])
            with factory.begin() as s:
                require_editor(s, team, user, channel)
                group = get_section(s, team, channel, group_id)
                if group.kind != "recruitment":
                    raise Denied("Choose a recruitment milestone.")
                options = [
                    focus_option(r) for r in group.rows if query in f"{r.population} {r.visit}".casefold()
                ]
                ack(options=options[:100])
        except (Denied, ValueError, SlackApiError, KeyError):
            ack(options=[])

    @bolt.action(re.compile(r"^focus_select:[^:]+:[^:]+$"))
    def stale_focus_action(ack):
        # Selection is deliberately read-only until the Manage Project form is saved.
        # Old Home controls may still be cached by Slack; do not mutate on click.
        ack()

    @bolt.view("project_focus_save")
    def save_focus_modal(ack, body, view, client):
        try:
            meta = json.loads(view.get("private_metadata", "{}"))
            channel, group_id = meta["channel"], meta["section"]
            team, user = body["team"]["id"], body["user"]["id"]
            key = f"focus_select:{channel}:{group_id}"
            options = view["state"]["values"]["focus"][key].get("selected_options") or []
            ids = [item["value"] for item in options]
            check_channel(client, channel, [user])
            with factory.begin() as s:
                set_recruitment_focus(s, team, user, channel, group_id, ids, view["id"])
                updated = editor_modal(
                    channel, sections(s, team, channel), group_id, banner="Focus milestones saved."
                )
            ack(response_action="update", view=updated)
        except (Denied, ValueError, SlackApiError, KeyError, TypeError):
            ack(
                response_action="errors",
                errors={
                    "focus": "Could not save focus. Check project access and select up to five available goals."
                },
            )

    def open_assign(body, client, team, user, channel, title=""):
        with factory() as s:
            workspace(s, team)
        if channel:
            check_channel(client, channel, [user])
        client.views_open(
            trigger_id=body["trigger_id"], view=assignment_modal(channel, title=title, user=user)
        )

    @bolt.command(
        re.compile(
            "^(?:"
            + "|".join(re.escape(c) for c in sorted({config.slash_command, COMMAND, LEGACY_COMMAND}))
            + ")$"
        )
    )
    def command(ack, body, client):
        team, user, channel = body["team_id"], body["user_id"], body["channel_id"]
        action = (body.get("text", "").strip().split() or ["help"])[0].lower()
        try:
            if action == "connect" and claim_owner is not None:
                parts = body.get("text", "").strip().split()
                if len(parts) != 2:
                    raise Denied("Use the one-time connect command shown on your computer.")
                claim_owner(team, user, parts[1])
                ack(
                    {
                        "response_type": "ephemeral",
                        "text": f"Connected! You can now assign tasks with {body.get('command', config.slash_command)}.",
                    }
                )
            elif action == "assign":
                open_assign(body, client, team, user, channel)
                ack()
            elif action == "dashboard":
                check_channel(client, channel, [user])
                with factory.begin() as s:
                    open_project_home(s, team, user, channel)
                    blocks = channel_shortcut_blocks(team, channel, s.get(Workspace, team).app_id)
                ack(
                    {
                        "response_type": "ephemeral",
                        "text": "Project ready in tinyLabRat → Home → Project Dashboard.",
                        **({"blocks": blocks} if blocks else {}),
                    }
                )
            elif action == "mine":
                client.views_open(trigger_id=body["trigger_id"], view=personal_view(client, team, user))
                ack()
            elif action in {"tasks", "overdue"}:
                with factory() as s:
                    if action != "mine":
                        check_channel(client, channel, [user])
                    items = tasks(
                        s,
                        team,
                        channel=channel if action != "mine" else None,
                        user=user if action == "mine" else None,
                        overdue=action == "overdue",
                    )
                    blocks = [section(f"*Tasks ({len(items)})* — showing the first 10 by deadline")]
                    for t in items[:10]:
                        blocks.extend(task_blocks(t, user))
                ack({"response_type": "ephemeral", "text": "Project tasks", "blocks": blocks})
            else:
                ack()
                with factory.begin() as s:
                    workspace(s, team)
                    queue_hub(s, team, user)
        except (Denied, ValueError) as error:
            ack({"response_type": "ephemeral", "text": str(error)})
        except SlackApiError:
            ack(
                {
                    "response_type": "ephemeral",
                    "text": "Slack could not complete the request. Check bot membership and try again.",
                }
            )

    @bolt.action("task_options_show")
    def show_task_options(ack, body, client):
        ack()
        view = body.get("view", {})
        if view.get("type") != "modal" or view.get("callback_id") != "create_task":
            return
        with factory() as s:
            workspace(s, body["team"]["id"])
        # Matching input block/action IDs preserve the in-progress form in Slack.
        client.views_update(
            view_id=view["id"],
            hash=view.get("hash"),
            view=assignment_modal(
                view.get("private_metadata") or None, user=body["user"]["id"], advanced=True
            ),
        )

    @bolt.view("create_task")
    def submitted(ack, body, view, client):
        values = view["state"]["values"]

        def value(key):
            return values[key]["value"]

        try:
            data = {
                "title": value("title")["value"],
                "description": value("description").get("value") or "",
                "assignee_ids": value("assignee").get("selected_users")
                or ([value("assignee")["selected_user"]] if value("assignee").get("selected_user") else []),
                "channel_id": selected_project(values) if "project" in values else view["private_metadata"],
                "due_at": values.get("due", {}).get("value", {}).get("selected_date_time"),
                "priority": value("priority")["selected_option"]["value"]
                if "priority" in values
                else "normal",
                "reminders": [x["value"] for x in (value("reminders").get("selected_options") or [])]
                if "reminders" in values
                else DEFAULT_REMINDERS.copy(),
            }
            everyone = values.get("everyone", {}).get("value", {}).get("selected_options", [])
            if everyone:
                # Expanding a large channel may exceed Slack's modal-ack deadline.
                with factory.begin() as s:
                    team, user = body["team"]["id"], body["user"]["id"]
                    workspace(s, team)
                    # Preserve retry idempotency; reject new invalid requests while the form is open.
                    if not s.scalar(
                        select(Job.id).where(Job.team_id == team, Job.key == f"expand:{view['id']}")
                    ):
                        data["due_at"] = validate_deadline(data["due_at"])
                    enqueue(
                        s,
                        team,
                        f"expand:{view['id']}",
                        "everyone_request",
                        payload={"data": data, "creator": user, "request": view["id"]},
                    )
                ack()
                return
            check_channel(client, data["channel_id"], [body["user"]["id"], *data["assignee_ids"]])
            with factory.begin() as s:
                create_task(s, body["team"]["id"], body["user"]["id"], data, view["id"])
            ack()
        except DeadlineError as error:
            ack(response_action="errors", errors={"due": str(error)})
        except (Denied, ValueError) as error:
            ack(response_action="errors", errors={"title": str(error)})
        except SlackApiError as error:
            message = (
                "Check channel permissions in the existing Slack app. Private projects require groups:read and reinstallation."
                if error.response.get("error") == "missing_scope"
                else "Cannot verify channel membership. Try again."
            )
            ack(response_action="errors", errors={"assignee": message})

    def authorized_detail(s, team, user, task_id, client):
        t = s.scalar(select(Task).where(Task.team_id == team, Task.id == task_id))
        workspace(s, team)
        if not t:
            raise Denied("You cannot view this task.")
        check_channel(client, t.channel_id, [user])
        return t

    def task_unavailable(body, client):
        view = {
            "type": "modal",
            "title": {"type": "plain_text", "text": "Task unavailable"},
            "close": {"type": "plain_text", "text": "Close"},
            "blocks": [
                section("Reopen this task from a channel you and tinyLabRat belong to, then try again.")
            ],
        }
        if body.get("view", {}).get("type") == "modal":
            client.views_update(view_id=body["view"]["id"], hash=body["view"].get("hash"), view=view)
        else:
            client.views_open(trigger_id=body["trigger_id"], view=view)

    @bolt.action("hub_clear_completed")
    def clear_completed_action(ack, body, client):
        with factory.begin() as s:
            clear_completed(s, body["team"]["id"], body["user"]["id"])
        ack()
        if body.get("view", {}).get("callback_id") == "personal_tasks":
            refresh_personal(client, body, page=0)

    @bolt.action(
        re.compile(
            r"^project_(select|population|previous|next|add_section|edit_section|add_note|edit_note|add_row|edit_row|add_population|focus_milestones)$"
        )
    )
    def project_action(ack, body, client, respond):
        action = body["actions"][0]
        kind = action["action_id"][8:]
        team, user = body["team"]["id"], body["user"]["id"]
        try:
            value = (
                action["selected_option"]["value"] if kind in {"select", "population"} else action["value"]
            )
            parts = value.split(":")
            expected = {
                "select": 2,
                "population": 3,
                "previous": 3,
                "next": 3,
                "add_section": 1,
                "add_note": 1,
                "edit_note": 2,
                "edit_section": 2,
                "add_row": 2,
                "edit_row": 3,
                "add_population": 2,
                "focus_milestones": 2,
            }
            if len(parts) != expected[kind]:
                raise ValueError("Reopen the Project Dashboard and try again.")
            channel = parts[0]
            with factory.begin() as s:
                if kind not in {"select", "population", "previous", "next"}:
                    require_editor(s, team, user, channel)
                else:
                    workspace(s, team)
                check_channel(client, channel, [user])
                if kind == "population":
                    select_population(s, team, channel, parts[1], parts[2])
                    modal = None
                elif kind in {"select", "previous", "next"}:
                    select_section(s, team, channel, parts[1], int(parts[2]) if kind != "select" else 0)
                    modal = None
                elif kind in {"add_section", "add_note"}:
                    modal = section_modal(channel, note_only=kind == "add_note")
                else:
                    group = get_section(s, team, channel, parts[1])
                    if kind == "edit_note" and group.kind != "freeform":
                        raise Denied("Choose a project note.")
                    if (
                        kind == "focus_milestones"
                        and body.get("view", {}).get("callback_id") != "project_editor"
                    ):
                        raise Denied("Open Manage project to edit focus milestones.")
                    modal = (
                        focus_milestones_modal(channel, group)
                        if kind == "focus_milestones"
                        else section_modal(channel, group, note_only=kind == "edit_note")
                        if kind in {"edit_section", "edit_note"}
                        else population_modal(channel, group)
                        if kind == "add_population"
                        else row_modal(
                            channel,
                            group,
                            get_row(s, team, channel, group.id, parts[2]) if kind == "edit_row" else None,
                        )
                    )
            if modal:
                if body.get("view", {}).get("type") == "modal":
                    client.views_update(view_id=body["view"]["id"], hash=body["view"].get("hash"), view=modal)
                else:
                    client.views_open(trigger_id=body["trigger_id"], view=modal)
            ack()
        except (Denied, ValueError) as error:
            ack()
            if body.get("view", {}).get("type") == "modal":
                client.views_update(
                    view_id=body["view"]["id"], hash=body["view"].get("hash"), view=editor_picker_modal()
                )
            else:
                respond(text=str(error), response_type="ephemeral", replace_original=False)
        except SlackApiError:
            ack()
            if not body.get("view"):
                respond(
                    text="Slack could not open this project. Check channel membership and try again.",
                    response_type="ephemeral",
                    replace_original=False,
                )

    @bolt.view(re.compile(r"^project_editor_(choose|login)$"))
    def project_editor_choose(ack, body, view, client):
        values = view["state"]["values"]
        try:
            team, user = body["team"]["id"], body["user"]["id"]
            channel = selected_project(values)
            with factory.begin() as s:
                check_channel(client, channel, [user])
                enable_dashboard(s, team, user, channel)
                updated = editor_modal(channel, sections(s, team, channel))
            ack(response_action="update", view=updated)
        except (Denied, ValueError) as error:
            ack(response_action="errors", errors={"project": str(error)})
        except SlackApiError:
            ack(response_action="errors", errors={"project": "Choose a channel you and the bot belong to."})

    @bolt.action(re.compile(r"^project_editor_(select|previous|next|change|logout)$"))
    def project_editor_navigation(ack, body, client):
        team, user = body["team"]["id"], body["user"]["id"]
        action = body["actions"][0]
        kind = action["action_id"][15:]
        try:
            value = action["selected_option"]["value"] if kind == "select" else action["value"]
            parts = value.split(":")
            with factory.begin() as s:
                if len(parts) != {"change": 1, "logout": 1, "select": 2, "previous": 3, "next": 3}[kind]:
                    raise ValueError("Reopen the editor.")
                require_editor(s, team, user, parts[0])
                check_channel(client, parts[0], [user])
                if kind in {"change", "logout"}:
                    updated = editor_picker_modal()
                else:
                    get_section(s, team, parts[0], parts[1])
                    updated = editor_modal(
                        parts[0],
                        sections(s, team, parts[0]),
                        parts[1],
                        int(parts[2]) if kind != "select" else 0,
                    )
        except (Denied, ValueError):
            updated = editor_picker_modal()
        client.views_update(view_id=body["view"]["id"], hash=body["view"].get("hash"), view=updated)
        ack()

    @bolt.view("project_population_save")
    def project_population_save(ack, body, view, client):
        try:
            metadata = json.loads(view.get("private_metadata", "{}"))
            channel, group_id = metadata["channel"], metadata["section"]
            team, user = body["team"]["id"], body["user"]["id"]
            values = view["state"]["values"]
            check_channel(client, channel, [user])
            with factory.begin() as s:
                save_population(
                    s,
                    team,
                    user,
                    channel,
                    group_id,
                    values["population"]["value"].get("value") or "",
                    values["visits"]["value"].get("value") or "",
                    values["target"]["value"].get("value"),
                    view["id"],
                )
                updated = editor_modal(
                    channel, sections(s, team, channel), group_id, banner="Population and visits created."
                )
            ack(response_action="update", view=updated)
        except (Denied, ValueError, SlackApiError):
            ack(
                response_action="errors",
                errors={
                    "population": "Check the population name, unique visit names, whole-number goal, and channel access."
                },
            )

    @bolt.action("project_delete_section")
    def remove_project_section(ack, body, client):
        ack()
        view = body.get("view", {})
        action = body["actions"][0]
        team, user = body["team"]["id"], body["user"]["id"]
        try:
            metadata = json.loads(view.get("private_metadata", "{}"))
            parts = action.get("value", "").split(":")
            if (
                not isinstance(metadata, dict)
                or view.get("type") != "modal"
                or view.get("callback_id") != "project_editor"
                or not view.get("id")
                or len(parts) != 3
                or metadata.get("channel") != parts[0]
                or metadata.get("section") != parts[1]
                or not re.fullmatch(r"[0-9a-f]{64}", parts[2])
            ):
                raise Denied("Reopen Manage Project before deleting a section.")
            channel, section_id, revision = parts
            check_channel(client, channel, [user])
            with factory.begin() as s:
                require_editor(s, team, user, channel)
                try:
                    delete_section(s, team, user, channel, section_id, revision, view["id"])
                    updated = editor_modal(
                        channel,
                        sections(s, team, channel),
                        banner="Section deleted. Other sections and action items are unchanged.",
                    )
                except Denied as error:
                    updated = editor_modal(channel, sections(s, team, channel), section_id, banner=str(error))
        except (Denied, ValueError, SlackApiError):
            updated = {
                "type": "modal",
                "title": {"type": "plain_text", "text": "Manage Project"},
                "close": {"type": "plain_text", "text": "Close"},
                "blocks": [
                    section("Could not delete the section. Reopen Manage Project and verify channel access.")
                ],
            }
        if view.get("id") and view.get("type") == "modal":
            client.views_update(view_id=view["id"], hash=view.get("hash"), view=updated)

    @bolt.action("project_delete_note")
    def remove_project_note(ack, body, client):
        ack()
        view = body.get("view", {})
        action = body["actions"][0]
        team, user = body["team"]["id"], body["user"]["id"]
        channel, _, note_id = action.get("value", "").partition(":")
        try:
            metadata = json.loads(view.get("private_metadata", "{}"))
            if not isinstance(metadata, dict):
                raise Denied("Reopen the note editor.")
            if (
                view.get("type") != "modal"
                or view.get("callback_id") != "project_section_save"
                or not channel
                or not note_id
                or metadata.get("channel") != channel
                or metadata.get("section") != note_id
            ):
                raise Denied("Reopen the note editor before deleting a note.")
            check_channel(client, channel, [user])
            with factory.begin() as s:
                delete_note(s, team, user, channel, note_id, view["id"])
                hub = s.get(UserHub, (team, user))
                if hub:
                    state = home_state(hub)
                    if state.get("view") == "project" and state.get("channel") == channel:
                        state.update(section="overview", note_page=0)
                        hub.home_state = json.dumps(state)
                        queue_home(s, team, user)
            message = "Note deleted for this project."
        except (Denied, ValueError, SlackApiError):
            message = "Could not delete the note. Reopen Project Dashboard and check your channel access."
        if view.get("id") and view.get("type") == "modal":
            client.views_update(
                view_id=view["id"],
                hash=view.get("hash"),
                view={
                    "type": "modal",
                    "title": {"type": "plain_text", "text": "Project note"},
                    "close": {"type": "plain_text", "text": "Close"},
                    "blocks": [section(message)],
                },
            )

    @bolt.view(re.compile(r"^project_(section|row)_save$"))
    def project_save(ack, body, view, client):
        try:
            metadata = json.loads(view.get("private_metadata", "{}"))
            channel = metadata.get("channel")
            if not channel:
                raise ValueError("Reopen this form from the Project Dashboard.")
            values = view["state"]["values"]
            title = values.get("title", {}).get("value", {}).get("value") or ""
            team, user = body["team"]["id"], body["user"]["id"]
            with factory.begin() as s:
                require_editor(s, team, user, channel)
                selected = metadata.get("section")
                if view["callback_id"] == "project_section_save":
                    check_channel(client, channel, [user])
                    kind = (
                        values.get("kind", {})
                        .get("value", {})
                        .get("selected_option", {})
                        .get("value", "freeform")
                    )
                    if metadata.get("note_only"):
                        kind = "freeform"
                        if selected and get_section(s, team, channel, selected).kind != "freeform":
                            raise Denied("Choose a project note.")
                        if not title.strip():
                            raise ValueError("Enter a note title.")
                    group = save_section(
                        s,
                        team,
                        user,
                        channel,
                        title or KINDS.get(kind, "").removesuffix(" (beta)"),
                        view["id"],
                        selected,
                        kind,
                        note=(values["note"]["value"].get("value") or "") if "note" in values else None,
                    )
                    selected = group.id if group else selected
                else:
                    people = values.get("assignees", {}).get("value", {}).get("selected_users") or []
                    check_channel(client, channel, [user, *people])
                    save_row(
                        s,
                        team,
                        user,
                        channel,
                        metadata.get("section"),
                        {
                            "title": title,
                            "assignees": people,
                            "current": values.get("current", {}).get("value", {}).get("value"),
                            "target": values.get("target", {}).get("value", {}).get("value"),
                            "population": values.get("population", {}).get("value", {}).get("value") or "",
                            "visit": values.get("visit", {}).get("value", {}).get("value") or "",
                            "complete": bool(
                                values.get("complete", {}).get("value", {}).get("selected_options")
                            ),
                        },
                        view["id"],
                        metadata.get("row"),
                    )
                if metadata.get("note_only"):
                    hub = s.get(UserHub, (team, user))
                    if hub:
                        state = home_state(hub)
                        if state.get("view") == "project" and state.get("channel") == channel:
                            state["section"] = "overview"
                            if not metadata.get("section"):
                                state["note_page"] = 0
                            hub.home_state = json.dumps(state)
                            queue_home(s, team, user)
                else:
                    updated = editor_modal(channel, sections(s, team, channel), selected, banner="Saved.")
            if metadata.get("note_only"):
                ack()
            else:
                ack(response_action="update", view=updated)
        except (Denied, ValueError) as error:
            ack(
                response_action="errors",
                errors={
                    "note"
                    if isinstance(error, SectionTextError)
                    else "title"
                    if "title" in view["state"]["values"]
                    else "population": str(error)
                },
            )
        except SlackApiError:
            ack(
                response_action="errors",
                errors={
                    "title"
                    if "title" in view["state"]["values"]
                    else "population": "Cannot verify channel membership. Try again."
                },
            )

    @bolt.action(
        re.compile(
            r"^home_(tools|project|all|panel|section|open_section|population|visit_(page|previous|next)|task_(page|previous|next)|note_(page|previous|next)|structured_(page|previous|next)|recruitment_toggle|card_toggle|personal_toggle|edit|task_title|view_(mine|project)|task_scope|mode(?:_active|_delegated|_completed)?|channel_link)$"
        )
    )
    def home_workspace_action(ack, body, client):
        ack()
        team, user = body["team"]["id"], body["user"]["id"]
        action = body["actions"][0]
        kind = action["action_id"].removeprefix("home_")
        if kind.startswith("mode_"):
            kind = "mode"
        if kind == "channel_link":
            return
        if kind == "open_section":
            kind = "section"
        if kind in {
            "visit_previous",
            "visit_next",
            "task_previous",
            "task_next",
            "note_previous",
            "note_next",
            "structured_previous",
            "structured_next",
        }:
            kind = kind.split("_")[0] + "_page"
        modal = None
        try:
            with factory.begin() as s:
                workspace(s, team)
                hub = s.get(UserHub, (team, user))
                if not hub:
                    hub = UserHub(team_id=team, user_id=user, home_enabled=True)
                    s.add(hub)
                    s.flush()
                state = home_state(hub)
                channel = state.get("channel")
                value = action.get("selected_option", {}).get("value") or action.get("value", "")
                if kind == "tools":
                    if value == "settings":
                        modal = hub_settings_modal(hub.notification_mode)
                    elif value != "refresh":
                        command, _, target = value.partition(":")
                        if not channel or channel != target or state.get("view") != "project":
                            raise Denied("Reopen this project.")
                        check_channel(client, channel, [user])
                        require_editor(s, team, user, channel)
                        if command == "add":
                            modal = section_modal(channel)
                        elif command == "manage":
                            modal = editor_modal(channel, sections(s, team, channel))
                        else:
                            raise ValueError("Reopen the project tools.")
                elif kind == "project":
                    channel = (action.get("selected_option") or {}).get("value") or action.get(
                        "selected_conversation"
                    )
                    if not channel:
                        raise ValueError("Choose a project channel.")
                    info = client.conversations_info(channel=channel)["channel"]
                    check_channel(client, channel, [user], info=info)
                    enable_dashboard(s, team, user, channel)
                    if info.get("is_private"):
                        # The bot may have been invited before groups:read was granted.
                        enqueue(
                            s,
                            team,
                            f"private-welcome:{channel}",
                            "channel_welcome",
                            payload={"channel": channel, "user": s.get(Workspace, team).bot_id},
                        )
                    state.update(
                        channel=channel,
                        view="project",
                        section="overview",
                        visit_page=0,
                        task_page=0,
                        note_page=0,
                        structured_page=0,
                    )
                    state.pop("population", None)
                    state.pop("recruitment_expanded", None)
                    state.pop("dashboard_expanded", None)
                    state.pop("notes", None)
                    hub.mode = "active"
                elif kind in {"view_mine", "view_project"}:
                    state["view"] = kind.removeprefix("view_")
                    if kind == "view_mine":
                        state.update(task_channel="all", task_page=0)
                        hub.mode = "active"
                elif kind == "mode":
                    if value not in {"active", "completed", "delegated"}:
                        raise ValueError("Choose a task view.")
                    hub.mode = value
                    state.update(view="mine", task_page=0, task_channel="all")
                elif kind == "task_scope":
                    if value != "all":
                        check_channel(client, value, [user])
                    state.update(task_channel=value, view="mine", task_page=0)
                    if value != "all":
                        preferences = state.get("personal_expanded", {})
                        if not isinstance(preferences, dict):
                            preferences = {}
                        preferences[value] = True
                        state["personal_expanded"] = preferences
                elif kind == "personal_toggle":
                    parts = value.split(":")
                    if (
                        len(parts) != 2
                        or parts[1] not in {"open", "close"}
                        or state.get("view", "mine") != "mine"
                    ):
                        raise Denied("Reopen Action Items.")
                    target, intent = parts
                    check_channel(client, target, [user])
                    if state.get("task_channel", "all") not in {"all", target}:
                        raise Denied("Reopen this project.")
                    preferences = state.get("personal_expanded", {})
                    if not isinstance(preferences, dict):
                        preferences = {}
                    preferences[target] = intent == "open"
                    state["personal_expanded"] = preferences
                elif kind == "all":
                    state, hub.mode = {}, "active"
                elif kind == "task_title":
                    title = (action.get("value") or "").strip()
                    if not title or len(title) > 150:
                        raise ValueError("Type a task title, then press Enter.")
                    channel = channel if state.get("view") == "project" else state.get("task_channel")
                    channel = None if channel == "all" else channel
                    if channel:
                        check_channel(client, channel, [user])
                    modal = assignment_modal(channel, title=title, user=user)
                else:
                    if kind in {
                        "section",
                        "population",
                        "edit",
                        "visit_page",
                        "note_page",
                        "structured_page",
                        "recruitment_toggle",
                        "card_toggle",
                        "panel",
                    }:
                        if not channel:
                            raise ValueError("Choose a project channel first.")
                        check_channel(client, channel, [user])
                        require_editor(s, team, user, channel)
                    if kind == "recruitment_toggle":
                        group = get_section(s, team, channel, value)
                        if group.kind != "recruitment":
                            raise Denied("Choose a recruitment section.")
                        preferences = state.get("recruitment_expanded", {})
                        if not isinstance(preferences, dict):
                            preferences = {}
                        preferences[group.id] = preferences.get(group.id) is not True
                        state["recruitment_expanded"] = preferences
                    elif kind == "card_toggle":
                        parts = value.split(":")
                        if len(parts) != 4 or parts[0] != channel or state.get("view") != "project":
                            raise Denied("Reopen this project.")
                        _, scope, item_id, intent = parts
                        if intent not in {"open", "close"}:
                            raise ValueError("Reopen this project.")
                        if scope == "tasks":
                            if item_id != "all":
                                raise ValueError("Choose action items.")
                        elif scope in {"note", "section"}:
                            group = get_section(s, team, channel, item_id)
                            if (scope == "note" and group.kind != "freeform") or (
                                scope == "section" and group.kind in {"freeform", "recruitment"}
                            ):
                                raise Denied("Choose a matching project section.")
                        else:
                            raise ValueError("Choose a project section.")
                        preferences = state.get("dashboard_expanded", {})
                        if not isinstance(preferences, dict):
                            preferences = {}
                        key = f"{scope}:{item_id}"
                        if intent == "open":
                            preferences[key] = True
                        else:
                            preferences.pop(key, None)
                        state["dashboard_expanded"] = preferences
                    elif kind == "panel":
                        if value not in {"progress", "notes"}:
                            raise ValueError("Reopen the Task Hub.")
                    elif kind == "section":
                        if value not in {"overview", "tasks"}:
                            get_section(s, team, channel, value)
                        state.update(section=value, view="project", visit_page=0, task_page=0)
                        state.pop("population", None)
                    elif kind == "population":
                        if value != "all":
                            groups = sections(s, team, channel)
                            group = next(
                                (
                                    g
                                    for g in groups
                                    if g.id == state.get("section") and g.kind == "recruitment"
                                ),
                                None,
                            ) or next((g for g in groups if g.kind == "recruitment"), None)
                            if not group:
                                raise ValueError("Add a Recruitment section first.")
                            get_row(s, team, channel, group.id, value)
                        state.update(population=value, visit_page=0)
                    elif kind in {"visit_page", "task_page", "note_page", "structured_page"}:
                        state[kind] = max(0, min(1_000_000, int(value)))
                    elif kind == "edit":
                        get_section(s, team, channel, value)
                        modal = editor_modal(channel, sections(s, team, channel), value)
                hub.home_state = json.dumps(state)
                if not modal:
                    hub.banner = ""
                    queue_home(s, team, user)
            if modal:
                client.views_open(trigger_id=body["trigger_id"], view=modal)
        except (Denied, ValueError, SlackApiError) as error:
            with factory.begin() as s:
                workspace(s, team)
                hub = s.get(UserHub, (team, user))
                if hub:
                    hub.banner = (
                        "For private projects, add groups:read to the existing Slack app and reinstall it in this workspace."
                        if isinstance(error, SlackApiError) and error.response.get("error") == "missing_scope"
                        else "Choose an unshared channel you and tinyLabRat belong to, then try again."
                    )
                    queue_home(s, team, user)

    @bolt.action(
        re.compile(r"^(hub_(refresh|filter|previous|next)|home_filter_(active|completed|delegated|project))$")
    )
    def hub_navigation(ack, body):
        ack()
        with factory.begin() as s:
            team, user = body["team"]["id"], body["user"]["id"]
            workspace(s, team)
            hub = queue_hub(s, team, user, banner="")
            action = body["actions"][0]
            if action["action_id"].startswith("home_filter_"):
                state = home_state(hub)
                state.update(filter=action["value"], view="mine", task_page=0)
                hub.home_state = json.dumps(state)
            if action["action_id"] == "hub_filter" or action["action_id"].startswith("home_filter_"):
                mode = (
                    action["selected_option"]["value"]
                    if action["action_id"] == "hub_filter"
                    else action["value"]
                )
                hub.mode, hub.page = mode if mode in {"active", "completed", "delegated"} else "active", 0
            elif action["action_id"] in {"hub_previous", "hub_next"}:
                hub.page = max(0, int(action["value"]))

    @bolt.action(re.compile(r"^hub_complete:.+$"))
    def complete_checkbox(ack, body, client):
        ack()
        action = body["actions"][0]
        team, user = body["team"]["id"], body["user"]["id"]
        task_id = action["action_id"].removeprefix("hub_complete:")
        try:
            if (
                body.get("view", {}).get("callback_id") != "tinylabrat_home"
                or body["view"].get("type") != "home"
            ):
                raise Denied("Reopen Home to complete your assignment.")
            selected = action.get("selected_options") or []
            with factory.begin() as s:
                authorized_detail(s, team, user, task_id, client)
                if selected:
                    if len(selected) != 1 or selected[0].get("value") != task_id:
                        raise Denied("Reopen the action item.")
                    change_status(s, team, user, task_id, "completed", action["action_ts"])
                # Unticking a stale checkbox never reopens a completed item.
                queue_home(s, team, user)
        except (Denied, ValueError, SlackApiError):
            with factory.begin() as s:
                workspace(s, team)
                hub = s.get(UserHub, (team, user))
                if hub:
                    hub.banner = (
                        "Action item not updated. Check your assignment and channel access, then try again."
                    )
                    queue_home(s, team, user)

    @bolt.action("hub_task")
    def hub_task_action(ack, body, client):
        action = body["actions"][0]
        value = action.get("selected_option", {}).get("value") or action.get("value", "")
        verb, _, task_id = value.partition(":")
        team, user = body["team"]["id"], body["user"]["id"]
        try:
            with factory.begin() as s:
                t = authorized_detail(s, team, user, task_id, client)
                if verb == "details":
                    view = task_detail_modal(t, user)
                elif verb == "odoo_preview":
                    view = odoo_export_modal(t)
                else:
                    change_status(s, team, user, task_id, verb, action["action_ts"])
                    view = None
        except (Denied, ValueError, SlackApiError):
            ack()
            task_unavailable(body, client)
            return
        if view:
            client.views_open(trigger_id=body["trigger_id"], view=view)
        ack()

    @bolt.action(re.compile(r"^hub_(assign|dashboard|settings|projects)$"))
    def hub_controls(ack, body, client):
        team, user = body["team"]["id"], body["user"]["id"]
        action = body["actions"][0]["action_id"]
        if action == "hub_assign":
            with factory() as s:
                hub = s.get(UserHub, (team, user))
                channel = (
                    assignment_channel(hub) if hub and body.get("view", {}).get("type") == "home" else None
                )
            open_assign(body, client, team, user, channel)
        else:
            with factory() as s:
                workspace(s, team)
                hub = s.get(UserHub, (team, user))
                view = (
                    editor_picker_modal()
                    if action == "hub_projects"
                    else (
                        hub_dashboard_modal()
                        if action == "hub_dashboard"
                        else hub_settings_modal(hub.notification_mode if hub else "daily")
                    )
                )
                channel = (
                    home_state(hub).get("channel")
                    if hub
                    and body.get("view", {}).get("type") == "home"
                    and home_state(hub).get("view") == "project"
                    else None
                )
                if action == "hub_projects" and channel:
                    check_channel(client, channel, [user])
                    view = editor_modal(channel, sections(s, team, channel))
            client.views_open(trigger_id=body["trigger_id"], view=view)
        ack()

    @bolt.view("hub_settings")
    def save_hub_settings(ack, body, view):
        values = view.get("state", {}).get("values", {})
        digest = ((values.get("notifications", {}).get("value") or {}).get("selected_option") or {}).get(
            "value"
        )
        assignment = (
            (values.get("assignment_alerts", {}).get("value") or {}).get("selected_option") or {}
        ).get("value")
        errors = {}
        if digest not in {"daily", "off"}:
            errors["notifications"] = "Choose a daily reminder setting."
        if "assignment_alerts" in values and assignment not in {"activity", "dm"}:
            errors["assignment_alerts"] = "Choose an assignment alert setting."
        if errors:
            ack(response_action="errors", errors=errors)
            return
        with factory.begin() as s:
            team, user = body["team"]["id"], body["user"]["id"]
            workspace(s, team)
            hub = queue_hub(s, team, user, banner="Notification settings saved.")
            # Old forms do not contain the assignment choice. They can change
            # digest settings, but never enable or disable existing DM consent.
            immediate = (
                immediate_dm_enabled(hub.notification_mode) if assignment is None else assignment == "dm"
            )
            hub.notification_mode = notification_preferences(digest == "daily", immediate)
            if digest == "off":
                s.execute(delete(HubNotice).where(HubNotice.team_id == team, HubNotice.user_id == user))
        ack()

    @bolt.action("project_shortcut")
    def edit_channel_shortcut(ack, body, client):
        ack()
        team, user = body["team"]["id"], body["user"]["id"]
        channel = body["actions"][0]["value"]
        try:
            check_channel(client, channel, [user])
            with factory() as s:
                workspace(s, team)
                d = s.get(Dashboard, (team, channel))
                if not d:
                    raise Denied("Open this project in Home first.")
                editor = body.get("view", {}).get("type") == "modal"
                modal = channel_shortcut_modal(channel, d.shortcut_enabled, editor=editor)
            if editor:
                client.views_update(view_id=body["view"]["id"], hash=body["view"].get("hash"), view=modal)
            else:
                client.views_open(trigger_id=body["trigger_id"], view=modal)
        except (Denied, ValueError, SlackApiError):
            task_unavailable(body, client)

    @bolt.view("channel_shortcut")
    def save_channel_shortcut(ack, body, view, client):
        try:
            metadata = json.loads(view["private_metadata"])
            channel = metadata["channel"]
            team, user = body["team"]["id"], body["user"]["id"]
            check_channel(client, channel, [user])
            enabled = bool(view["state"]["values"]["shortcut"]["value"].get("selected_options"))
            with factory.begin() as s:
                set_channel_shortcut(s, team, channel, enabled)
                banner = "Channel shortcut update queued." if enabled else "Channel shortcut removal queued."
                hub = s.get(UserHub, (team, user))
                if hub:
                    hub.banner = banner
                    queue_home(s, team, user)
                updated = editor_modal(channel, sections(s, team, channel), banner=banner)
            if metadata.get("editor"):
                ack(response_action="update", view=updated)
            else:
                ack()
        except (Denied, ValueError, SlackApiError) as error:
            ack(
                response_action="errors",
                errors={
                    "shortcut": str(error)
                    if isinstance(error, (Denied, ValueError))
                    else "Cannot verify this channel. Try again."
                },
            )

    @bolt.view("hub_dashboard")
    def create_hub_dashboard(ack, body, view, client):
        try:
            channel = selected_project(view["state"]["values"])
            check_channel(client, channel, [body["user"]["id"]])
            with factory.begin() as s:
                open_project_home(s, body["team"]["id"], body["user"]["id"], channel)
            ack()
        except (Denied, ValueError):
            ack(
                response_action="errors",
                errors={"project": "Choose a channel you and the bot belong to."},
            )
        except SlackApiError:
            ack(
                response_action="errors",
                errors={
                    "project": "Slack could not verify that channel. Check bot membership and try again."
                },
            )

    @bolt.event("app_home_opened")
    def home_opened(body):
        event = body["event"]
        if event.get("tab") != "home":
            return
        with factory.begin() as s:
            team, user = body["team_id"], event["user"]
            w = workspace(s, team)
            if user == w.bot_id:
                return
            hub = s.get(UserHub, (team, user))
            if not hub:
                hub = UserHub(team_id=team, user_id=user)
                s.add(hub)
                s.flush()
            hub.home_enabled = True
            queue_home(s, team, user)
            if hub.message_ts:
                queue_hub(s, team, user)

    @bolt.event("member_joined_channel")
    def member_joined(body):
        event = body["event"]
        if event.get("channel_type") not in {None, "C", "G"}:
            return
        with factory.begin() as s:
            team = body["team_id"]
            workspace(s, team)
            identity = (
                body.get("event_id") or f"{event['channel']}:{event['user']}:{event.get('event_ts', '')}"
            )
            enqueue(
                s,
                team,
                f"joined:{identity}",
                "channel_welcome",
                payload={"channel": event["channel"], "user": event["user"]},
            )

    @bolt.action("open_mine")
    def open_mine(ack, body, client):
        client.views_open(
            trigger_id=body["trigger_id"], view=personal_view(client, body["team"]["id"], body["user"]["id"])
        )
        ack()

    @bolt.action("open_home_project")
    def open_home_project(ack, body, client):
        ack()
        team, user = body["team"]["id"], body["user"]["id"]
        action = body["actions"][0]
        channel = action["value"]
        try:
            check_channel(client, channel, [user])
            with factory.begin() as s:
                w = workspace(s, team)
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
                url = home_url(team, w.app_id)
            # Updated pins navigate directly. Older pins get a private one-time entry dialog.
            linked = action.get("url") or any(
                e.get("action_id") == "open_home_project" and e.get("url")
                for b in body.get("message", {}).get("blocks", [])
                for e in [*b.get("elements", []), b.get("accessory", {})]
            )
            if not linked:
                client.views_open(
                    trigger_id=body["trigger_id"],
                    view={
                        "type": "modal",
                        "title": {"type": "plain_text", "text": "Project Dashboard"},
                        "close": {"type": "plain_text", "text": "Close"},
                        "blocks": [
                            section("Your project is ready in tinyLabRat → Home → Project Dashboard."),
                            *(
                                [
                                    {
                                        "type": "actions",
                                        "elements": [
                                            button("Open dashboard", "home_channel_link", channel, url=url)
                                        ],
                                    }
                                ]
                                if url
                                else []
                            ),
                        ],
                    },
                )
        except (Denied, ValueError, SlackApiError):
            task_unavailable(body, client)

    @bolt.action(re.compile(r"^mine_(filter|refresh|previous|next)$"))
    def navigate_mine(ack, body, client):
        action = body["actions"][0]
        if action["action_id"] == "mine_filter":
            refresh_personal(client, body, page=0, mode=action["selected_option"]["value"])
        else:
            refresh_personal(client, body, page=int(action.get("value", 0)))
        ack()

    @bolt.action(re.compile(r"^open_(assign|dashboard)$"))
    def menu_action(ack, body, client, respond):
        action = body["actions"][0]
        team, user, channel = body["team"]["id"], body["user"]["id"], action["value"]
        try:
            if action["action_id"] == "open_assign":
                open_assign(body, client, team, user, channel)
            else:
                check_channel(client, channel, [user])
                with factory.begin() as s:
                    open_project_home(s, team, user, channel)
            ack()
        except (Denied, ValueError) as error:
            ack()
            respond(text=str(error), response_type="ephemeral", replace_original=False)
        except SlackApiError:
            ack()
            respond(
                text="Slack could not complete this request. Check bot membership and retry.",
                response_type="ephemeral",
                replace_original=False,
            )

    @bolt.action(re.compile(r"^status_(acknowledged|in_progress|completed|blocked)$"))
    def status_action(ack, body, respond, client):
        action = body["actions"][0]
        try:
            with factory.begin() as s:
                authorized_detail(s, body["team"]["id"], body["user"]["id"], action["value"], client)
                t = change_status(
                    s,
                    body["team"]["id"],
                    body["user"]["id"],
                    action["value"],
                    action["action_id"][7:],
                    action["action_ts"],
                )
                # Ephemeral cards cannot be updated with chat.update; replace the clicked private response.
                updated = task_blocks(t, body["user"]["id"])
            ack()
            if body.get("view", {}).get("callback_id") == "personal_tasks":
                try:
                    refresh_personal(client, body)
                except SlackApiError:
                    pass  # Mutation was saved; Refresh or reopening recovers a stale view.
            elif body.get("view", {}).get("callback_id") == "hub_detail":
                with factory() as s:
                    t = authorized_detail(s, body["team"]["id"], body["user"]["id"], action["value"], client)
                    hub = s.get(UserHub, (body["team"]["id"], body["user"]["id"]))
                    detail = task_detail_modal(t, body["user"]["id"], hub.banner if hub else "")
                try:
                    client.views_update(
                        view_id=body["view"]["id"], hash=body["view"].get("hash"), view=detail
                    )
                except SlackApiError as error:
                    if error.response.get("error") not in {
                        "invalid_block",
                        "invalid_blocks",
                        "invalid_arguments",
                        "invalid_view",
                    } or not any(b["type"] == "alert" for b in detail["blocks"]):
                        raise
                    client.views_update(
                        view_id=body["view"]["id"], hash=body["view"].get("hash"), view=standard_home(detail)
                    )
            elif body.get("container", {}).get("is_ephemeral") and body.get("response_url"):
                respond(text="Task updated", blocks=updated, response_type="ephemeral", replace_original=True)
        except (Denied, ValueError) as error:
            ack()
            if body.get("view"):
                task_unavailable(body, client)
            else:
                respond(text=str(error), response_type="ephemeral", replace_original=False)
        except SlackApiError:
            ack()
            task_unavailable(body, client)

    @bolt.event("app_uninstalled")
    def uninstalled(body):
        remove_installation(factory, body)

    return bolt


def remove_installation(factory, body):
    event = body.get("event", {})
    with factory.begin() as s:
        w = s.scalar(select(Workspace).where(Workspace.id == body["team_id"]).with_for_update())
        if w and float(event.get("event_ts", body.get("event_time", time.time()))) >= int(w.installed_at):
            delete_workspace(s, body["team_id"])


def build_app(config=None, factory=None):
    config, factory = config or settings(), factory or sessions()
    api = FastAPI(title=config.product_name, docs_url=None, redoc_url=None)
    bolt = build_bolt(config, factory)

    @api.get("/healthz")
    def health():
        with factory() as s:
            s.execute(select(1))
        return {"status": "ok"}

    @api.get("/", response_class=HTMLResponse)
    def home():
        import html

        return f'<h1>{html.escape(config.product_name)}</h1><p>Project tasks inside Slack.</p><a href="/slack/install">Add to Slack</a>'

    @api.get("/slack/install")
    def install():
        state = secrets.token_urlsafe(32)
        digest = hashlib.sha256(state.encode()).hexdigest()
        with factory.begin() as s:
            s.add(OAuthState(digest=digest, expires=time.time() + 600))
        response = RedirectResponse(
            "https://slack.com/oauth/v2/authorize?"
            + urlencode(
                {
                    "client_id": config.slack_client_id,
                    "scope": ",".join(SCOPES),
                    "state": state,
                    "redirect_uri": config.public_base_url + "/slack/oauth_redirect",
                }
            )
        )
        response.set_cookie(OAUTH_COOKIE, state, secure=True, httponly=True, samesite="lax", max_age=600)
        return response

    @api.get("/slack/oauth_redirect")
    def callback(request: Request, state: str = "", code: str = "", error: str = ""):
        cookie = request.cookies.get(OAUTH_COOKIE) or request.cookies.get(LEGACY_OAUTH_COOKIE, "")
        if not state or not cookie or not hmac.compare_digest(state, cookie):
            return JSONResponse({"error": "Invalid OAuth state"}, status_code=400)
        # Atomic DELETE RETURNING makes state one-use across concurrent requests.
        with factory.begin() as s:
            used = s.execute(
                delete(OAuthState)
                .where(
                    OAuthState.digest == hashlib.sha256(state.encode()).hexdigest(),
                    OAuthState.expires > time.time(),
                )
                .returning(OAuthState.digest)
            ).first()
        if not used or error or not code:
            return JSONResponse({"error": "OAuth cancelled, expired or already used"}, status_code=400)
        try:
            result = WebClient(timeout=10, logger=vendor_logger).oauth_v2_access(
                client_id=config.slack_client_id,
                client_secret=config.slack_client_secret,
                code=code,
                redirect_uri=config.public_base_url + "/slack/oauth_redirect",
            )
            team = result.get("team", {}).get("id")
            allowed = [x.strip() for x in config.allowed_team_ids.split(",") if x.strip()]
            if not team or result.get("is_enterprise_install") or (allowed and team not in allowed):
                WebClient(token=result["access_token"], timeout=10, logger=vendor_logger).auth_revoke()
                return JSONResponse({"error": "Workspace is not permitted"}, status_code=403)
            if result.get("refresh_token"):
                WebClient(token=result["access_token"], timeout=10, logger=vendor_logger).auth_revoke()
                return JSONResponse({"error": "Token rotation is not supported in this MVP"}, status_code=400)
            with factory.begin() as s:
                w = s.scalar(select(Workspace).where(Workspace.id == team).with_for_update())
                encrypted = cipher(config).encrypt(result["access_token"].encode()).decode()
                if w:
                    w.token, w.bot_id = encrypted, result["bot_user_id"]
                    w.installed_at = time.time()
                else:
                    s.add(
                        Workspace(
                            id=team,
                            token=encrypted,
                            bot_id=result["bot_user_id"],
                            owner_id=result["authed_user"]["id"],
                        )
                    )
        except SlackApiError:
            return JSONResponse(
                {"error": "Slack OAuth exchange failed; start installation again"}, status_code=400
            )
        response = HTMLResponse("Installed. Invite the bot to a project channel, then use the slash command.")
        response.delete_cookie(OAUTH_COOKIE, secure=True, httponly=True, samesite="lax")
        response.delete_cookie(LEGACY_OAUTH_COOKIE, secure=True, httponly=True, samesite="lax")
        return response

    @api.post("/slack/events")
    async def events(request: Request):
        raw = await request.body()
        if not SignatureVerifier(config.slack_signing_secret).is_valid_request(raw, dict(request.headers)):
            return JSONResponse({"error": "Invalid signature"}, status_code=401)
        if "application/json" in request.headers.get("content-type", ""):
            data = json.loads(raw)
            event = data.get("event", {})
            if data.get("type") == "url_verification":
                return JSONResponse({"challenge": data["challenge"]})
            if event.get("type") == "app_uninstalled":
                await run_in_threadpool(remove_installation, factory, data)
                return JSONResponse({"ok": True})
        # Synchronous Bolt/SQLAlchemy/SDK calls run in a thread, not FastAPI's event loop.
        result = await run_in_threadpool(
            bolt.dispatch, BoltRequest(body=raw.decode(), headers=dict(request.headers))
        )
        return Response(
            content=result.body,
            status_code=result.status,
            headers={key: values[0] for key, values in result.headers.items()},
        )

    return api


def create_app():
    return build_app()
