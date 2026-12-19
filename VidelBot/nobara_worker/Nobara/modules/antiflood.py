from telegram import Update, ChatPermissions
from telegram.ext import ContextTypes, filters, MessageHandler
from Nobara import ptb , ANTI_FLOOD_GROUP
from Nobara.database.anti_flooddb import (
    get_antiflood_settings,
    set_flood_threshold,
    set_flood_timer,
    set_flood_action,
    set_delete_flood_messages,
    get_flood_action_duration,
    set_flood_action_duration
)
from datetime import timedelta
from Nobara.helper.user import is_user_admin  # Import the function that checks admin status
from Nobara.helper.anti_flood_helper import *
from Nobara.helper.handler import MultiCommandHandler
from Nobara.database.approve_db import is_user_approved
from Nobara.helper.rich_ui import note_html, reply_note

async def flood_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    settings = await get_antiflood_settings(update.effective_chat.id)
    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    # Check if antiflood is disabled
    if settings.get("flood_threshold", 0) == 0:
        await reply_note(update.message, "Flood control is off", "Use /setflood to turn it on.")
        return

    # Convert the action duration from seconds into a human-readable format
    action_duration_seconds = settings.get("action_duration", 86400)  # Default: 1 day
    readable_duration = str(timedelta(seconds=action_duration_seconds))

    await reply_note(
        update.message,
        "Flood settings",
        f"Threshold: {settings['flood_threshold']} messages · Timed limit: {settings['flood_timer_count']} in {settings['flood_timer_duration']}s · Action: {settings['flood_action'].capitalize()} · Duration: {readable_duration} · Delete messages: {'On' if settings['delete_flood_messages'] else 'Off'}.",
    )

# Command: /setflood - Set message count to trigger flood action
async def setflood_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    if len(context.args) != 1:
        await reply_note(update.message, "Usage", "Use /setflood <number> or /setflood off.")
        return
    arg = context.args[0].lower()
    if arg in ["off", "no", "0"]:
        await set_flood_threshold(update.effective_chat.id, 0)
        await reply_note(update.message, "Flood control off", "Flood protection is disabled.")
    else:
        try:
            threshold = int(arg)
            await set_flood_threshold(update.effective_chat.id, threshold)
            await reply_note(update.message, "Threshold updated", f"Flood protection triggers after {threshold} messages.")
        except ValueError:
            await reply_note(update.message, "Invalid number", "Use a positive message count or off.")

# Command: /actionduration - Set the duration for tban or tmute
async def actionduration_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    if not context.args:
        await reply_note(update.message, "Usage", "Set a duration, e.g. /actionduration 1d 2h 3m.")
        return

    try:
        duration = parse_duration(" ".join(context.args))
        await set_flood_action_duration(update.effective_chat.id, duration.total_seconds())
        await reply_note(update.message, "Duration updated", f"The action lasts {duration}.")
    except ValueError as e:
        await reply_note(update.message, "Invalid duration", "Use a value such as 30s, 5m, or 1h.")

# Command: /setfloodtimer - Set timed flood settings
async def setfloodtimer_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    if len(context.args) != 2:
        await reply_note(update.message, "Usage", "Use /setfloodtimer <count> <seconds>.")
        return
    try:
        count = int(context.args[0])
        duration = int(context.args[1])
        await set_flood_timer(update.effective_chat.id, count, duration)
        await reply_note(update.message, "Timed flood updated", f"Limit: {count} messages in {duration} seconds.")
    except ValueError:
        await reply_note(update.message, "Invalid numbers", "Use whole numbers for count and duration.")

# Command: /floodmode - Set action for flood detection
async def floodmode_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    if not context.args:
        await reply_note(update.message, "Usage", "Use /floodmode ban, mute, kick, tban, or tmute.")
        return
    action = context.args[0].lower()
    if action not in ["ban", "mute", "kick", "tban", "tmute"]:
        await reply_note(update.message, "Invalid action", "Choose ban, mute, kick, tban, or tmute.")
        return
    await set_flood_action(update.effective_chat.id, action)
    await reply_note(update.message, "Mode updated", f"Flood action: {action}.")

# Command: /clearflood - Set whether to delete flood messages
async def clearflood_command(update: Update, context: ContextTypes.DEFAULT_TYPE):

    user = update.effective_user  # Assign user directly, even if None

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    # Check if the command issuer is an admin
    if not await is_user_admin(update, context, user.id):
        await reply_note(update.message, "Admin access needed", "Only chat admins can change flood settings.")
        return

    if not context.args or context.args[0].lower() not in ["yes", "no", "on", "off"]:
        await reply_note(update.message, "Usage", "Use /clearflood yes or /clearflood no.")
        return
    delete = context.args[0].lower() in ["yes", "on"]
    await set_delete_flood_messages(update.effective_chat.id, delete)
    await reply_note(
        update.message,
        "Flood messages updated",
        "Flood messages will be deleted." if delete else "Flood messages will stay in chat.",
    )

# Flood detection logic
async def flood_detection(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = update.effective_user  # Assign user directly, even if None

    settings = await get_antiflood_settings(chat_id)
    if settings["flood_threshold"] == 0:
        return  # Antiflood disabled

    # Check if user exists
    if not user:
        return  # Exit if no user is associated with the update

    user_id = user.id

    if await is_user_approved(chat_id , user_id):
        return

    # Skip flood detection for admins
    if await is_user_admin(update, context, user_id):
        return


    # Update user message count and track messages
    flood_tracker[user_id]["count"] += 1
    flood_tracker[user_id]["timestamps"].append(update.message.date)
    flood_tracker[user_id]["messages"].append(update.message)

    # Check regular flood
    if flood_tracker[user_id]["count"] >= settings["flood_threshold"]:
        await take_flood_action(update, context, settings, user_id)
        flood_tracker[user_id] = {"count": 0, "timestamps": [], "messages": []}

    # Check timed flood
    elif settings["flood_timer_count"] > 0:
        timestamps = flood_tracker[user_id]["timestamps"]
        if len(timestamps) >= settings["flood_timer_count"] and \
           (timestamps[-1] - timestamps[-settings["flood_timer_count"]]).total_seconds() <= settings["flood_timer_duration"]:
            await take_flood_action(update, context, settings, user_id)
            flood_tracker[user_id] = {"count": 0, "timestamps": [], "messages": []}

# Updated take_flood_action to use custom duration
async def take_flood_action(update: Update, context: ContextTypes.DEFAULT_TYPE, settings, user_id):
    action = settings["flood_action"]
    chat_id = update.effective_chat.id
    duration_seconds = await get_flood_action_duration(chat_id)
    duration = timedelta(seconds=duration_seconds) if duration_seconds else timedelta(days=3)

    # Short, plain-language notice; the person's display name is escaped by note_html.
    user_name = update.effective_user.first_name or "A member"
    action_text = {
        "ban": "banned",
        "tban": "temporarily banned",
        "mute": "muted",
        "tmute": "temporarily muted",
        "kick": "removed",
    }.get(action, action)
    announcement = note_html("Flood action", f"{user_name} was {action_text} for flooding.")
    await update.effective_chat.send_message(announcement, parse_mode="HTML")

    # Execute the chosen action
    if action == "ban":
        await context.bot.ban_chat_member(chat_id, user_id)
    elif action == "mute":
        await context.bot.restrict_chat_member(chat_id, user_id, ChatPermissions())
    elif action == "kick":
        await context.bot.ban_chat_member(chat_id, user_id)
        await context.bot.unban_chat_member(chat_id, user_id)
    elif action == "tban":
        await context.bot.ban_chat_member(chat_id, user_id, until_date=update.message.date + duration)
    elif action == "tmute":
        await context.bot.restrict_chat_member(chat_id, user_id, ChatPermissions(), until_date=update.message.date + duration)

    # Delete all flood messages if enabled
    if settings["delete_flood_messages"]:
        for msg in flood_tracker[user_id]["messages"]:
            try:
                await msg.delete()
            except:
                pass


# Add handlers
ptb.add_handler(MultiCommandHandler("flood", flood_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
ptb.add_handler(MultiCommandHandler("setflood", setflood_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
ptb.add_handler(MultiCommandHandler("setfloodtimer", setfloodtimer_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
ptb.add_handler(MultiCommandHandler("floodmode", floodmode_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
ptb.add_handler(MultiCommandHandler("clearflood", clearflood_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
antiflood = MessageHandler(filters.ALL & ~filters.COMMAND, flood_detection)
ptb.add_handler(MultiCommandHandler("actionduration", actionduration_command , filters.ChatType.GROUPS | filters.ChatType.SUPERGROUP))
ptb.add_handler(antiflood, group=ANTI_FLOOD_GROUP)


__module__ = "𝖠𝗇𝗍𝗂𝖥𝗅𝗈𝗈𝖽"


__help__ = """**𝖠𝖽𝗆𝗂𝗇𝗌 𝗈𝗇𝗅𝗒:**
  ✧ `/𝖿𝗅𝗈𝗈𝖽` **:** 𝖣𝗂𝗌𝗉𝗅𝖺𝗒 𝖼𝗎𝗋𝗋𝖾𝗇𝗍 𝖺𝗇𝗍𝗂-𝖿𝗅𝗈𝗈𝖽 𝗌𝖾𝗍𝗍𝗂𝗇𝗀𝗌.
   ✧ `/𝗌𝖾𝗍𝖿𝗅𝗈𝗈𝖽 <𝗇𝗎𝗆𝖻𝖾𝗋/𝗈𝖿𝖿>` **:** 𝖲𝖾𝗍 𝗍𝗁𝖾 𝗇𝗎𝗆𝖻𝖾𝗋 𝗈𝖿 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌 𝗍𝗈 𝗍𝗋𝗂𝗀𝗀𝖾𝗋 𝖿𝗅𝗈𝗈𝖽 𝖺𝖼𝗍𝗂𝗈𝗇, 𝗈𝗋 𝖽𝗂𝗌𝖺𝖻𝗅𝖾 𝖺𝗇𝗍𝗂-𝖿𝗅𝗈𝗈𝖽.
   ✧ `/𝗌𝖾𝗍𝖿𝗅𝗈𝗈𝖽𝗍𝗂𝗆𝖾𝗋 <𝖼𝗈𝗎𝗇𝗍> <𝖽𝗎𝗋𝖺𝗍𝗂𝗈𝗇>` **:** 𝖲𝖾𝗍 𝗍𝗂𝗆𝖾𝖽 𝖿𝗅𝗈𝗈𝖽 𝗌𝖾𝗍𝗍𝗂𝗇𝗀𝗌 (𝖾.𝗀., `𝟥 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌 𝗂𝗇 𝟣𝟢 𝗌𝖾𝖼𝗈𝗇𝖽𝗌`).
   ✧ `/𝖿𝗅𝗈𝗈𝖽𝗆𝗈𝖽𝖾 <𝖻𝖺𝗇/𝗆𝗎𝗍𝖾/𝗄𝗂𝖼𝗄/𝗍𝖻𝖺𝗇/𝗍𝗆𝗎𝗍𝖾>` **:** 𝖲𝖾𝗍 𝗍𝗁𝖾 𝖺𝖼𝗍𝗂𝗈𝗇 𝗍𝗈 𝗍𝖺𝗄𝖾 𝗐𝗁𝖾𝗇 𝖿𝗅𝗈𝗈𝖽 𝖼𝗈𝗇𝗍𝗋𝗈𝗅 𝗂𝗌 𝗍𝗋𝗂𝗀𝗀𝖾𝗋𝖾𝖽.
   ✧ `/𝖺𝖼𝗍𝗂𝗈𝗇𝖽𝗎𝗋𝖺𝗍𝗂𝗈𝗇 <𝖽𝗎𝗋𝖺𝗍𝗂𝗈𝗇>` **:** 𝖲𝖾𝗍 𝗍𝗁𝖾 𝖽𝗎𝗋𝖺𝗍𝗂𝗈𝗇 𝗈𝖿 `𝗍𝗆𝗎𝗍𝖾` 𝗈𝗋 `𝗍𝖻𝖺𝗇` 𝖺𝖼𝗍𝗂𝗈𝗇𝗌 (𝖾.𝗀., `𝟣𝗁`, `𝟤𝖽 𝟥𝗁`, 𝖾𝗍𝖼.).
   ✧ `/𝖼𝗅𝖾𝖺𝗋𝖿𝗅𝗈𝗈𝖽 <𝗒𝖾𝗌/𝗇𝗈>` **:** 𝖤𝗇𝖺𝖻𝗅𝖾 𝗈𝗋 𝖽𝗂𝗌𝖺𝖻𝗅𝖾 𝗍𝗁𝖾 𝖽𝖾𝗅𝖾𝗍𝗂𝗈𝗇 𝗈𝖿 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌 𝗍𝗁𝖺𝗍 𝗍𝗋𝗂𝗀𝗀𝖾𝗋𝖾𝖽 𝗍𝗁𝖾 𝖺𝗇𝗍𝗂-𝖿𝗅𝗈𝗈𝖽.

*𝖤𝗑𝖺𝗆𝗉𝗅𝖾𝗌:*
  ✧ `/𝗌𝖾𝗍𝖿𝗅𝗈𝗈𝖽 𝟧` **:** 𝖳𝗋𝗂𝗀𝗀𝖾𝗋 𝖿𝗅𝗈𝗈𝖽 𝖺𝖼𝗍𝗂𝗈𝗇 𝖺𝖿𝗍𝖾𝗋 𝟧 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌.
   ✧ `/𝗌𝖾𝗍𝖿𝗅𝗈𝗈𝖽 𝗈𝖿𝖿` **:** 𝖣𝗂𝗌𝖺𝖻𝗅𝖾 𝖿𝗅𝗈𝗈𝖽 𝖼𝗈𝗇𝗍𝗋𝗈𝗅.
   ✧ `/𝗌𝖾𝗍𝖿𝗅𝗈𝗈𝖽𝗍𝗂𝗆𝖾𝗋 𝟥 𝟣𝟢` **:** 𝖳𝗋𝗂𝗀𝗀𝖾𝗋 𝖿𝗅𝗈𝗈𝖽 𝖺𝖼𝗍𝗂𝗈𝗇 𝗂𝖿 𝟥 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌 𝖺𝗋𝖾 𝗌𝖾𝗇𝗍 𝗐𝗂𝗍𝗁𝗂𝗇 𝟣𝟢 𝗌𝖾𝖼𝗈𝗇𝖽𝗌.
   ✧ `/𝖿𝗅𝗈𝗈𝖽𝗆𝗈𝖽𝖾 𝖻𝖺𝗇` **:** 𝖡𝖺𝗇 𝗎𝗌𝖾𝗋𝗌 𝗐𝗁𝗈 𝗍𝗋𝗂𝗀𝗀𝖾𝗋 𝖿𝗅𝗈𝗈𝖽 𝖼𝗈𝗇𝗍𝗋𝗈𝗅.
   ✧ `/𝖺𝖼𝗍𝗂𝗈𝗇𝖽𝗎𝗋𝖺𝗍𝗂𝗈𝗇 𝟤𝖽` **:** 𝖳𝖾𝗆𝗉𝗈𝗋𝖺𝗋𝗂𝗅𝗒 𝖻𝖺𝗇/𝗆𝗎𝗍𝖾 𝗎𝗌𝖾𝗋𝗌 𝖿𝗈𝗋 𝟤 𝖽𝖺𝗒𝗌 𝗐𝗁𝖾𝗇 𝖿𝗅𝗈𝗈𝖽 𝖼𝗈𝗇𝗍𝗋𝗈𝗅 𝗂𝗌 𝗍𝗋𝗂𝗀𝗀𝖾𝗋𝖾𝖽.
   ✧ `/𝖼𝗅𝖾𝖺𝗋𝖿𝗅𝗈𝗈𝖽 𝗒𝖾𝗌` **:** 𝖠𝗎𝗍𝗈𝗆𝖺𝗍𝗂𝖼𝖺𝗅𝗅𝗒 𝖽𝖾𝗅𝖾𝗍𝖾 𝖿𝗅𝗈𝗈𝖽-𝗍𝗋𝗂𝗀𝗀𝖾𝗋𝗂𝗇𝗀 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌.
 """
