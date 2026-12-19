"""Non-blocking best-effort chat activity indicators for clone commands."""
from pyrogram.enums import ChatAction
from Nobara import log


async def show_action(client, chat_id, action):
    """Send a cosmetic action without allowing Telegram errors to break commands."""
    try:
        await client.send_chat_action(chat_id, action=action)
        return True
    except Exception as exc:
        log.debug("Chat action %s skipped (%s)", action, type(exc).__name__)
        return False


async def show_typing(client, chat_id):
    return await show_action(client, chat_id, ChatAction.TYPING)


async def show_sticker_sending(client, chat_id):
    return await show_action(client, chat_id, ChatAction.CHOOSE_STICKER)
