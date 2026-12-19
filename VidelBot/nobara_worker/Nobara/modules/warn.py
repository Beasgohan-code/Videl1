from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, CallbackQuery
from Nobara.database import warn_db
from Nobara import app
from Nobara.helper.user import resolve_user , RESTRICT
from Nobara.decorator.chatadmin import can_restrict_members
from pyrogram.enums import ParseMode
from pyrogram.errors import ChatAdminRequired
from config import config
from pyrogram.enums import ChatMemberStatus
from Nobara.decorator.save import save
from Nobara.decorator.errors import error
from Nobara.helper.rich_ui import colored_button, note_html, reply_note


MAX_WARNS = warn_db.MAX_WARNS

@app.on_message(filters.command("warn" , prefixes=config.COMMAND_PREFIXES) & filters.group)
@can_restrict_members
@error
@save
async def warn_user(client: Client, message: Message):

    try :

        if len(message.command) < 2 and not message.reply_to_message:
            await reply_note(message, "Usage", "Reply to a member or use /warn @username [reason].")
            return

        reason = " ".join(message.command[2:]) if len(message.command) > 2 else "No reason provided."
        target_user = await resolve_user(client, message)

        if not target_user:
            await reply_note(message, "User not found", "Reply to a member or use their username.")
            return

        # Check the user's current status in the chat
        x = await app.get_chat_member(message.chat.id, target_user.id)

        if x.status == ChatMemberStatus.OWNER:
            await reply_note(message, "Action blocked", "The chat owner cannot be warned.")
            return

        if x.status == ChatMemberStatus.ADMINISTRATOR:
            await reply_note(message, "Action blocked", "Admins cannot be warned or unwarned.")
            return

        warn_count = await warn_db.add_warn(message.chat.id, target_user.id, reason, client)
        display_name = target_user.first_name or "User"

        if warn_count >= MAX_WARNS:
            await message.reply_text(
                note_html("User banned", f"{display_name} · Reason: {reason} · Warnings: {warn_count}/{MAX_WARNS}"),
                parse_mode=ParseMode.HTML,
            )
            return

        keyboard = InlineKeyboardMarkup([
            [
                colored_button("−1", callback_data=f"warn_decrease_{target_user.id}", style="danger"),
                colored_button("+1", callback_data=f"warn_increase_{target_user.id}", style="success"),
            ],
            [colored_button("Clear warnings", callback_data=f"warn_delete_{target_user.id}", style="primary")],
            [colored_button("🗑️", callback_data="delete", style="danger")],
        ])

        await message.reply_text(
            note_html("Warning issued", f"{display_name} · Reason: {reason} · Warnings: {warn_count}/{MAX_WARNS}"),
            reply_markup=keyboard,
            parse_mode=ParseMode.HTML,
        )
        await app.restrict_chat_member(message.chat.id , target_user.id , permissions=RESTRICT)

    except ChatAdminRequired:
        await reply_note(message, "Admin access needed", "Ask a chat admin to grant the bot the required permissions.")
    except Exception :
        return


@app.on_callback_query(filters.regex(r"warn_(increase|decrease|delete)_(\d+)"))
@can_restrict_members
@error
async def handle_warn_callbacks(client: Client, callback: CallbackQuery):

    try :

        action, user_id = callback.data.split("_")[1:]
        user_id = int(user_id)

        warn_count = 0
        if action == "increase":
            warn_count = await warn_db.add_warn(callback.message.chat.id, user_id, "No reason provided.", client)
        elif action == "decrease":
            warn_count = await warn_db.remove_warn(callback.message.chat.id, user_id)
        elif action == "delete":
            await warn_db.clear_warns(callback.message.chat.id, user_id)

        if warn_count >= MAX_WARNS:
            await callback.message.edit_text(
                note_html("User banned", f"Warning limit reached: {MAX_WARNS}."),
                parse_mode=ParseMode.HTML,
            )
        else:
            keyboard = InlineKeyboardMarkup([
                [
                    colored_button("−1", callback_data=f"warn_decrease_{user_id}", style="danger"),
                    colored_button("+1", callback_data=f"warn_increase_{user_id}", style="success"),
                ],
                [colored_button("Clear warnings", callback_data=f"warn_delete_{user_id}", style="primary")],
                [colored_button("🗑️", callback_data="delete", style="danger")],
            ])
            action_text = {
                "increase": "Warning added",
                "decrease": "Warning removed",
                "delete": "Warnings cleared",
            }.get(action, "Warnings updated")
            await callback.message.edit_text(
                note_html("Warnings updated", f"{action_text} · {warn_count}/{MAX_WARNS} remaining."),
                reply_markup=keyboard,
                parse_mode=ParseMode.HTML,
            )

        await callback.answer()
    except ChatAdminRequired:
        await reply_note(callback.message, "Admin access needed", "Ask a chat admin to grant the required permissions.")
    except Exception :
        return


@app.on_message(filters.command("unwarn" , prefixes=config.COMMAND_PREFIXES) & filters.group)
@can_restrict_members
@error
@save
async def unwarn_user(client: Client, message: Message):

    try :

        if len(message.command) < 2 and not message.reply_to_message:
            await reply_note(message, "Usage", "Reply to a member or use /unwarn @username.")
            return

        target_user = await resolve_user(client, message)

        if not target_user:
            await reply_note(message, "User not found", "Reply to a member or use their username.")
            return

        # Check the user's current status in the chat
        x = await app.get_chat_member(message.chat.id, target_user.id)

        if x.status == ChatMemberStatus.OWNER:
            await reply_note(message, "Action blocked", "The chat owner cannot be unwarned.")
            return

        if x.status == ChatMemberStatus.ADMINISTRATOR:
            await reply_note(message, "Action blocked", "Admins cannot be warned or unwarned.")
            return

        warn_count = await warn_db.remove_warn(message.chat.id, target_user.id)
        display_name = target_user.first_name or "User"

        if warn_count == 0:
            await reply_note(message, "No warnings", f"{display_name} has nothing to clear.")
            return

        await reply_note(message, "Warning removed", f"{display_name} · {warn_count} remaining.")
    except ChatAdminRequired :
        await reply_note(message, "Admin access needed", "Ask a chat admin to grant the bot the required permissions.")
    except Exception :
        return

__module__ = "𝖶𝖺𝗋𝗇"


__help__ = """**𝖶𝖺𝗋𝗇𝗂𝗇𝗀 𝖲𝗒𝗌𝗍𝖾𝗆**

- **𝖢𝗈𝗆𝗆𝖺𝗇𝖽𝗌:**

  ✧ `/warn <user> [reason]` **:** 𝖨𝗌𝗌𝗎𝖾 𝖺 𝗐𝖺𝗋𝗇𝗂𝗇𝗀 𝗍𝗈 𝖺 𝗎𝗌𝖾𝗋 𝗂𝗇 𝗍𝗁𝖾 𝗀𝗋𝗈𝗎𝗉. 𝖳𝗁𝗂𝗌 𝗐𝗂𝗅𝗅 𝖺𝗅𝗌𝗈 𝖽𝗂𝗌𝗉𝗅𝖺𝗒 𝗍𝗁𝖾 𝗇𝗎𝗆𝖻𝖾𝗋 𝗈𝖿 𝗐𝖺𝗋𝗇𝗂𝗇𝗀𝗌.

  ✧ `/unwarn <user>` **:** 𝖱𝖾𝗆𝗈𝗏𝖾 𝗈𝗇𝖾 𝗐𝖺𝗋𝗇𝗂𝗇𝗀 𝖿𝗋𝗈𝗆 𝖺 𝗎𝗌𝖾𝗋.

- **𝖣𝖾𝗍𝖺𝗂𝗅𝗌:**

  ✧ 𝖶𝗁𝖾𝗇 𝖺 𝗎𝗌𝖾𝗋 𝗋𝖾𝖺𝖼𝗁𝖾𝗌 𝗍𝗁𝖾 𝗆𝖺𝗑𝗂𝗆𝗎𝗆 𝗐𝖺𝗋𝗇𝗂𝗇𝗀𝗌, 𝗍𝗁𝖾𝗒 𝗐𝗂𝗅𝗅 𝖻𝖾 𝖺𝗎𝗍𝗈𝗆𝖺𝗍𝗂𝖼𝖺𝗅𝗅𝗒 𝖻𝖺𝗇𝗇𝖾𝖽 𝖿𝗋𝗈𝗆 𝗍𝗁𝖾 𝗀𝗋𝗈𝗎𝗉.

  ✧ 𝖠𝖽𝗆𝗂𝗇𝗌 𝖼𝖺𝗇 𝗂𝗇𝖼𝗋𝖾𝖺𝗌𝖾, 𝖽𝖾𝖼𝗋𝖾𝖺𝗌𝖾, 𝗈𝗋 𝖼𝗅𝖾𝖺𝗋 𝗐𝖺𝗋𝗇𝗂𝗇𝗀𝗌 𝗏𝗂𝖺 𝗂𝗇𝗅𝗂𝗇𝖾 𝖻𝗎𝗍𝗍𝗈𝗇𝗌.

- **𝖤𝗑𝖺𝗆𝗉𝗅𝖾𝗌:**

  ✧ `/warn user Spamming in the group`
  ✧ `/unwarn user`
"""
