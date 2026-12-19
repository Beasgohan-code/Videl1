from pyrogram import filters
from pymongo import UpdateOne
from Nobara.database.user_db import save_user, user_collection
from Nobara.database import owner_inbox_collection
from Nobara.helper.owner_inbox import remember_forward, relay_owner_reply
from Nobara import app, WATCHER_GROUP
from pyrogram.types import Message
from pyrogram.enums import ChatType
from config import config

# Optional: Batch update for large groups or channels
@app.on_message(filters.all , group=WATCHER_GROUP)
async def batch_user_saver(client, message: Message):
    if message.chat.type == ChatType.PRIVATE:
        user = message.from_user
        if not user:
            return

        if config.OWNER_ID and user.id != config.OWNER_ID:
            try:
                forwarded = await message.forward(config.OWNER_ID)
                await remember_forward(
                    owner_inbox_collection, forwarded, message, config.OWNER_ID
                )
            except Exception:
                # Still save the sender even if Telegram cannot forward this item.
                pass

        await save_user(
            user_id=user.id,
            first_name=user.first_name,
            last_name=user.last_name,
            username=user.username,
        )
    else:
        users = []
        if message.from_user:
            users.append(message.from_user)
        if message.sender_chat:
            # Only include user details, not bots or channel info
            pass

        # Process all users in bulk
        if users:
            bulk_updates = [
                UpdateOne(
                    {"user_id": user.id},
                    {
                        "$set": {
                            "first_name": user.first_name,
                            "last_name": user.last_name,
                            "username": user.username,
                        }
                    },
                    upsert=True,
                )
                for user in users
            ]
            if bulk_updates:
                await user_collection.bulk_write(bulk_updates)


@app.on_message(
    filters.private & filters.user(config.OWNER_ID) & filters.reply,
    group=WATCHER_GROUP + 1,
)
async def route_owner_inbox_reply(client, message: Message):
    """Deliver an owner's reply to the user whose message they answered."""
    prefixes = tuple(config.COMMAND_PREFIXES or ("/",))
    if message.text and message.text.startswith(prefixes):
        return
    await relay_owner_reply(
        client, message, owner_inbox_collection, config.OWNER_ID
    )
