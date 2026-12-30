from cryptography.fernet import Fernet
from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from .logging import vendor_logger
from .models import Workspace
from .service import Denied


def cipher(config):
    return Fernet(config.token_encryption_key.encode())


def client_for(s, team, config):
    w = s.get(Workspace, team)
    if not w:
        raise Denied("Workspace is not installed.")
    return WebClient(
        token=cipher(config).decrypt(w.token.encode()).decode(), timeout=10, logger=vendor_logger
    )


def check_channel(client, channel, users, *, info=None):
    info = info if info is not None else client.conversations_info(channel=channel)["channel"]
    if (
        info.get("is_im")
        or info.get("is_mpim")
        or info.get("is_ext_shared")
        or info.get("is_shared")
        or info.get("is_archived")
        or info.get("is_member") is False
    ):
        raise Denied("Choose an active, unshared project channel and invite tinyLabRat first.")
    members, cursor = set(), None
    while True:
        result = client.conversations_members(channel=channel, cursor=cursor, limit=200)
        members.update(result["members"])
        cursor = result.get("response_metadata", {}).get("next_cursor")
        if not cursor:
            break
    if info.get("is_member") is not True and client.auth_test()["user_id"] not in members:
        raise Denied("Invite tinyLabRat to the project channel first.")
    if not set(users).issubset(members):
        raise Denied("The requester and assignee must belong to the project channel.")
    return members


def joined_project_options(client, user, query=""):
    """Intersect independently paginated bot and requester membership lists."""
    query = query.strip().lstrip("#").casefold()

    def memberships(types, member=None):
        result, cursor = {}, None
        seen = set()
        while True:
            page = client.users_conversations(
                types=types,
                exclude_archived=True,
                limit=200,
                cursor=cursor,
                **({"user": member} if member else {}),
            )
            for info in page["channels"]:
                if info.get("is_member") is False or any(
                    info.get(key) for key in ("is_im", "is_mpim", "is_archived", "is_ext_shared", "is_shared")
                ):
                    continue
                channel, name = info.get("id"), info.get("name")
                if channel and name and query in name.casefold():
                    result[channel] = name
            cursor = page.get("response_metadata", {}).get("next_cursor")
            if not cursor or cursor in seen:
                return result
            seen.add(cursor)

    def shared(types):
        # users.conversations intentionally omits is_member. A user-filtered
        # result alone is not accepted as proof of bot membership.
        bot = memberships(types)
        if not bot:
            return {}
        requester = memberships(types, user)
        return {channel: name for channel, name in bot.items() if channel in requester}

    try:
        matches = shared("public_channel,private_channel")
    except SlackApiError as error:
        if error.response.get("error") != "missing_scope":
            raise
        # No private-channel scope: show only verifiably shared public channels.
        matches = shared("public_channel")
    return [
        {"text": {"type": "plain_text", "text": ("#" + name)[:75]}, "value": channel}
        for channel, name in sorted(matches.items(), key=lambda pair: pair[1].casefold())[:100]
    ]


def everyone_in_channel(client, channel, requester, bot_id):
    members = check_channel(client, channel, [requester])
    if len(members - {bot_id, "USLACKBOT"}) > 500:
        raise Denied("Everyone assignments support up to 500 channel members.")
    people = []
    for member in sorted(members - {bot_id, "USLACKBOT"}):
        user = client.users_info(user=member)["user"]
        if not user.get("is_bot") and not user.get("is_app_user") and not user.get("deleted"):
            people.append(member)
    return people
