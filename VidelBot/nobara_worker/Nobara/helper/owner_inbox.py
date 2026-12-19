"""Route owner replies to the user whose private message was forwarded."""
from datetime import datetime, timedelta, timezone


_INBOX_TTL = timedelta(days=90)


def owner_message_key(owner_id, message_id):
    return {"owner_chat_id": int(owner_id), "owner_message_id": int(message_id)}


async def remember_forward(inbox, forwarded_message, original_message, owner_id):
    """Persist the link between the forwarded owner-DM message and its sender."""
    user = getattr(original_message, "from_user", None)
    forwarded_id = getattr(forwarded_message, "id", None)
    user_id = getattr(user, "id", None)
    if not forwarded_id or not user_id or int(user_id) == int(owner_id):
        return False

    now = datetime.now(timezone.utc)
    await inbox.update_one(
        owner_message_key(owner_id, forwarded_id),
        {"$set": {
            "user_id": int(user_id),
            "user_message_id": int(original_message.id),
            "created_at": now,
            "expires_at": now + _INBOX_TTL,
        }},
        upsert=True,
    )
    return True


def _forwarded_user_id(forwarded_message):
    user = getattr(forwarded_message, "forward_from", None)
    if user is None:
        origin = getattr(forwarded_message, "forward_origin", None)
        user = getattr(origin, "sender_user", None)
    user_id = getattr(user, "id", None)
    return int(user_id) if user_id else None


def _reply_target_missing(error):
    text = str(error).casefold()
    return any(token in text for token in (
        "message_id_invalid", "reply message not found", "message to be replied not found",
    ))


async def _tell_owner_delivery_failed(message):
    try:
        await message.reply_text(
            "<blockquote>Could not deliver. The user may have blocked the bot.</blockquote>",
            parse_mode="html",
            quote=False,
        )
    except Exception:
        pass


async def relay_owner_reply(client, message, inbox, owner_id):
    """Copy an owner's reply to the original user's DM; return if it was handled."""
    sender = getattr(message, "from_user", None)
    chat = getattr(message, "chat", None)
    replied = getattr(message, "reply_to_message", None)
    if (getattr(sender, "id", None) != owner_id or getattr(chat, "id", None) != owner_id
            or replied is None):
        return False

    mapping = await inbox.find_one(owner_message_key(owner_id, replied.id))
    user_id = mapping.get("user_id") if mapping else _forwarded_user_id(replied)
    if not user_id or int(user_id) == int(owner_id):
        return False

    reply_to_id = mapping.get("user_message_id") if mapping else None
    try:
        if reply_to_id:
            await message.copy(int(user_id), reply_to_message_id=int(reply_to_id))
        else:
            await message.copy(int(user_id))
    except Exception as error:
        # Retry without a reply link only when the source message was deleted.
        if not reply_to_id or not _reply_target_missing(error):
            await _tell_owner_delivery_failed(message)
            return True
        try:
            await message.copy(int(user_id))
        except Exception:
            await _tell_owner_delivery_failed(message)
            return True

    try:
        await message.reply_text(
            "<blockquote>Reply sent.</blockquote>",
            parse_mode="html",
            quote=False,
        )
    except Exception:
        pass
    return True
