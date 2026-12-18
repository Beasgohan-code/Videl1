"""Pure parsing and policy helpers for Manager's Guardian feature."""
import re

from pyrogram.enums import ChatMemberStatus, ChatType, MessageMediaType


MAX_DELAY_SECONDS = 6 * 60 * 60
_DURATION = re.compile(r"^(?:(?P<hours>\d+)h)?(?:(?P<minutes>\d+)m)?(?:(?P<seconds>\d+)s)?$", re.I)
_SUPPORTED_MEDIA = {
    MessageMediaType.PHOTO,
    MessageMediaType.VIDEO,
    MessageMediaType.VOICE,
    MessageMediaType.AUDIO,
    MessageMediaType.DOCUMENT,
    MessageMediaType.ANIMATION,
    MessageMediaType.STICKER,
    MessageMediaType.VIDEO_NOTE,
}


def parse_delay(value):
    """Parse 1s–6h durations (`1m30s` included), or return None for `off`."""
    value = str(value or "").strip().casefold()
    if value == "off":
        return None
    match = _DURATION.fullmatch(value)
    if not match or not any(match.groupdict().values()):
        raise ValueError("Use 10s, 1m30s, 5m, 2h, or off.")
    seconds = (
        int(match.group("hours") or 0) * 3600
        + int(match.group("minutes") or 0) * 60
        + int(match.group("seconds") or 0)
    )
    if not 1 <= seconds <= MAX_DELAY_SECONDS:
        raise ValueError("Delay must be between 1 second and 6 hours.")
    return seconds


def format_delay(seconds):
    if seconds is None:
        return "off"
    seconds = int(seconds)
    parts = []
    hours, seconds = divmod(seconds, 3600)
    minutes, seconds = divmod(seconds, 60)
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return "".join(parts)


def has_guardian_admin_rights(member):
    """Require the Telegram ban-users and add-admins rights, unless chat owner."""
    if not member:
        return False
    if member.status == ChatMemberStatus.OWNER:
        return True
    if member.status != ChatMemberStatus.ADMINISTRATOR:
        return False
    privileges = getattr(member, "privileges", None)
    return bool(
        privileges
        and getattr(privileges, "can_restrict_members", False)
        and getattr(privileges, "can_promote_members", False)
    )


def has_guardian_delete_permission(member):
    if not member:
        return False
    if member.status == ChatMemberStatus.OWNER:
        return True
    privileges = getattr(member, "privileges", None)
    return bool(
        member.status == ChatMemberStatus.ADMINISTRATOR
        and privileges
        and getattr(privileges, "can_delete_messages", False)
    )


def is_guardian_media(message):
    return getattr(message, "media", None) in _SUPPORTED_MEDIA


def is_verified_anonymous_admin_message(message):
    """Accept only a userless sender-chat identity matching this exact group."""
    sender_chat = getattr(message, "sender_chat", None)
    chat = getattr(message, "chat", None)
    return bool(
        sender_chat
        and chat
        and getattr(message, "from_user", None) is None
        and sender_chat.id == chat.id
        and chat.type in {ChatType.GROUP, ChatType.SUPERGROUP}
    )
