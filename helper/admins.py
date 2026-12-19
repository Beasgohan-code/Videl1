"""Minimal admin identity checks retained by non-management bot features."""
from pyrogram.enums import ChatType
from pyrogram.errors import UserNotParticipant

import Videl.strings as strings
from Videl import DEV_USERS
from Videl.helper.get_data import GetChat
from Videl.helper.chat_status import get_chat_member_cached, _status, _priv
from Videl.utils.decorators import exception


def _get_client(event):
    client = getattr(event, "_client", None)
    if client is not None:
        return client
    from Videl import pgram
    return pgram


async def get_time(seconds: int) -> str:
    """Return a human-readable duration string, tolerating invalid values."""
    try:
        value = max(0, int(seconds))
    except Exception:
        value = 0
    if value < 60:
        return f"{value} second{'s' if value != 1 else ''}"
    parts = []
    for unit, divisor in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if value >= divisor:
            count, value = divmod(value, divisor)
            parts.append(f"{count} {unit}{'s' if count != 1 else ''}")
    if value:
        parts.append(f"{value} second{'s' if value != 1 else ''}")
    return " ".join(parts)


@exception
async def can_change_info(event, user_id, chat_id=None):
    """Check group owner/admin status before changing ordinary chat settings."""
    target_chat = chat_id if chat_id is not None else event.chat.id
    try:
        member = await get_chat_member_cached(_get_client(event), target_chat, user_id)
    except UserNotParticipant:
        return False
    if _status(member) == "OWNER" or user_id in DEV_USERS:
        return True
    if _status(member) == "ADMINISTRATOR":
        if not _priv(member, "can_change_info"):
            await event.reply_text(strings.CAN_CHANGE_INFO)
            return False
        return True
    await event.reply_text(strings.NOT_ADMIN)
    return False


@exception
async def is_owner(event, user_id, chat_id=None):
    """Check direct ownership for legacy chat-owner-only settings screens."""
    if chat_id is None:
        chat_id = event.chat.id
        title = event.chat.title
    else:
        title = await GetChat(chat_id)
    try:
        member = await get_chat_member_cached(_get_client(event), chat_id, user_id)
    except UserNotParticipant:
        return False
    if _status(member) == "OWNER" or user_id in DEV_USERS:
        return True
    await event.reply_text(f"You need to be the chat owner of {title} to do this.")
    return False


async def is_admin(event, user_id, pm_mode: bool = False, chat_id=None):
    """Check administrator membership where a remaining utility requires it."""
    if not pm_mode and event.chat.type == ChatType.PRIVATE and chat_id is None:
        return True
    try:
        member = await get_chat_member_cached(
            _get_client(event), chat_id if chat_id is not None else event.chat.id, user_id)
    except UserNotParticipant:
        return False
    return _status(member) in ("ADMINISTRATOR", "OWNER")
