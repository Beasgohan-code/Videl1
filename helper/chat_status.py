"""Cached Telegram membership lookups shared by remaining utility handlers."""
import asyncio

from pyrogram.errors import FloodWait, PeerIdInvalid, UserNotParticipant

from Videl import LOGGER
from Videl.utils.cache import admin_cache


def _status(member) -> str:
    """Status name for either a cached mapping or a fresh ChatMember object."""
    if member is None:
        return ""
    if isinstance(member, dict):
        return member.get("status") or ""
    status = getattr(member, "status", None)
    return getattr(status, "name", "")


def _priv(member, name: str) -> bool:
    """Read a privilege flag from a cached mapping or ChatMember object."""
    if member is None:
        return False
    if isinstance(member, dict):
        return bool((member.get("privileges") or {}).get(name, False))
    privileges = getattr(member, "privileges", None)
    return bool(privileges and getattr(privileges, name, False))


async def get_chat_member_cached(client, chat_id: int, user_id: int):
    """Fetch and cache a minimal serializable chat-member snapshot."""
    cache_key = f"chat_member:{chat_id}:{user_id}"
    cached = await admin_cache.get(cache_key)
    if cached is not None:
        return cached
    try:
        member = await client.get_chat_member(chat_id=chat_id, user_id=user_id)
    except FloodWait as wait:
        LOGGER.warning(
            "FloodWait in get_chat_member_cached(%s,%s): waiting %ss",
            chat_id, user_id, wait.value)
        await asyncio.sleep(wait.value)
        try:
            member = await client.get_chat_member(chat_id=chat_id, user_id=user_id)
        except Exception:
            return None
    except (UserNotParticipant, PeerIdInvalid):
        return None
    except Exception as exc:
        LOGGER.warning("get_chat_member_cached(%s,%s) failed: %s", chat_id, user_id, exc)
        return None
    privileges = getattr(member, "privileges", None)
    payload = {
        "status": _status(member),
        "privileges": ({key: value for key, value in vars(privileges).items()
                        if isinstance(value, bool)} if privileges else None),
    }
    await admin_cache.set(cache_key, payload, ttl=300)
    return payload
