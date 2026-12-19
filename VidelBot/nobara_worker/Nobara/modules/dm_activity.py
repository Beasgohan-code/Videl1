"""Show a useful Telegram activity indicator for private command/reply interactions."""
import re

from pyrogram import Client, filters
from pyrogram.types import Message

from config import config
from Nobara import app
from Nobara.helper.chat_actions import show_typing


_COMMAND_PATTERN = re.compile(
    rf"^[{re.escape(config.CMD_STARTERS)}][A-Za-z0-9_]+(?:@[A-Za-z0-9_]+)?(?:\s|$)",
    flags=re.ASCII,
)


def _needs_typing(message: Message, bot_id: int) -> bool:
    """Only animate DMs that should invoke a command or respond to this bot."""
    text = getattr(message, "text", None)
    if isinstance(text, str) and _COMMAND_PATTERN.match(text):
        return True
    reply = getattr(message, "reply_to_message", None)
    replied_user = getattr(reply, "from_user", None) if reply is not None else None
    return getattr(replied_user, "id", None) == bot_id


@app.on_message(filters.private & filters.text, group=-100)
async def dm_activity(client: Client, message: Message):
    """Show typing before private commands and replies to the clone itself."""
    if not _needs_typing(message, config.BOT_ID):
        return
    # This is best-effort: a failed typing action never blocks the command.
    await show_typing(client, message.chat.id)
