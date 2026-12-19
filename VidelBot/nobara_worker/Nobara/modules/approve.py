from pyrogram import Client, filters
from pyrogram.types import Message, InlineKeyboardMarkup, CallbackQuery
from Nobara.database.approve_db import *
from Nobara import app
from Nobara.helper.user import UNMUTE
from pyrogram.errors import ChatAdminRequired
from pyrogram.enums import ChatMemberStatus
from Nobara.decorator.chatadmin import can_change_info , chatadmin , chatowner
from Nobara.helper.log_helper import send_log, format_log
from Nobara.decorator.errors import error
from Nobara.decorator.save import save
from Nobara.helper.rich_ui import colored_button, edit_note, reply_note

# Command: /approve
@app.on_message(filters.command("approve") & filters.group)
@can_change_info
@error
@save
async def approve_user_command(client: Client, message: Message):

    if not message.from_user:
        return

    user_id = None
    chat_id = message.chat.id
    user = None

    try:
        if message.reply_to_message:
            user = message.reply_to_message.from_user
            user_id = user.id
            user_name = user.first_name
        else:
            args = message.text.split(maxsplit=1)
            if len(args) < 2:
                await reply_note(message, "User needed", "Reply to a member or provide their user ID or username.")
                return
            user_id = args[1]
            if user_id.isdigit():
                user_id = int(user_id)
                user = await client.get_chat_member(chat_id, user_id)
                user_name = user.user.first_name
            else:
                user = await client.get_chat_member(chat_id, user_id)
                user_id = user.user.id
                user_name = user.user.first_name

        # Improved admin check
        chat_member = await client.get_chat_member(chat_id, user_id)
        if chat_member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]:
            await reply_note(message, "Already an admin", f"{user_name} is exempt from automated moderation.")
            return

        if await is_user_approved(chat_id, user_id):
            await reply_note(message, "Already approved", f"{user_name} is already on the approved list.")
            return

        if await approve_user(chat_id, user_id, user_name):
            await reply_note(message, "Approved", f"{user_name} is now exempt from automated moderation.")

            # Log the approval
            log_message = await format_log(
                action="User Approved",
                chat=message.chat.title,
                admin=message.from_user.first_name,
                user=user_name,
            )
            await send_log(chat_id, log_message)

        try:
            await app.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=UNMUTE
            )
        except ChatAdminRequired:
            await reply_note(message, "Admin rights needed", "The bot needs admin privileges for this action.")

    except ChatAdminRequired:
        await reply_note(message, "Admin rights needed", "The bot needs admin privileges for this action.")
    except Exception as e:
        await reply_note(message, "Something went wrong", "Please try again.")


# Command: /unapprove
@app.on_message(filters.command("unapprove") & filters.group)
@can_change_info
@error
@save
async def unapprove_user_command(client: Client, message: Message):
    try:
        if not message.from_user:
            return

        chat_id = message.chat.id
        if message.reply_to_message:
            user = message.reply_to_message.from_user
            user_id = user.id
            user_name = user.first_name
        else:
            args = message.text.split(maxsplit=1)
            if len(args) < 2:
                await reply_note(message, "User needed", "Reply to a member or provide their user ID or username to unapprove.")
                return

            user_id = args[1]
            if user_id.isdigit():
                user_id = int(user_id)
                user = await client.get_users(user_id)
                user_name = user.first_name
            else:
                user = await client.get_chat_member(chat_id, user_id)
                user_id = user.user.id
                user_name = user.user.first_name

        # Improved admin check
        chat_member = await client.get_chat_member(chat_id, user_id)
        if chat_member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]:
            await reply_note(message, "Already an admin", f"{user_name} is exempt from automated moderation.")
            return

        if not await is_user_approved(chat_id, user_id):
            await reply_note(message, "Not approved", f"{user_name} is not on the approved list.")
            return

        await unapprove_user(chat_id, user_id)
        await reply_note(message, "Removed", f"{user_name} is no longer approved.")
        # Log the approval
        log_message = await format_log(
            action="User Unapproved",
            chat=message.chat.title,
            admin=message.from_user.first_name,
            user=user_name,
        )
        await send_log(chat_id, log_message)

    except ChatAdminRequired:
        await reply_note(message, "Admin rights needed", "The bot needs admin privileges for this action.")
    except Exception as e:
        await reply_note(message, "Something went wrong", "Please try again.")


@app.on_message(filters.command("approved") & filters.group)
@chatadmin
@error
@save
async def approved_users_command(client: Client, message: Message):
    if not message.from_user:
        return

    chat_id = message.chat.id
    approved_users = await get_approved_users(chat_id)
    if not approved_users:
        await reply_note(message, "No approved users", "This chat has no approved members.")
    else:
        approved_list = "\n".join([f"- {user_name} (ID: {user_id})" for user_id, user_name in approved_users])
        await reply_note(message, "Approved users", f"{len(approved_users)} members are exempt from automated moderation.\n{approved_list}")


@app.on_message(filters.command("unapproveall") & filters.group)
@chatowner
@error
@save
async def remove_all_approve_users(client: Client, message: Message):

    # Send confirmation message with an inline button
    confirmation_buttons = InlineKeyboardMarkup([
        [colored_button("Unapprove all", callback_data="confirm_remove_approved_users", style="danger")],
        [colored_button("🗑️", callback_data="cancel", style="primary")],
    ])
    await reply_note(
        message,
        "Remove all approved users?",
        f"This clears the approved list for {message.chat.title}.",
        reply_markup=confirmation_buttons,
    )



@app.on_callback_query(filters.regex("^confirm_remove_approved_users"))
@chatowner
@error
async def confirm_remove_all(client: Client, callback_query: CallbackQuery):
    try:
        # Extract chat_id from callback_data
        chat_id = callback_query.message.chat.id

        # Remove all filters for the chat
        result = await unapprove_all_users(chat_id)

        if result:
            await edit_note(
                callback_query.message,
                "Approved list cleared",
                f"Removed all approved users from {callback_query.message.chat.title}.",
            )
        else:
            await edit_note(callback_query.message, "No approved users", "The list was already empty.")

        await callback_query.answer("Done.", show_alert=False)
    except Exception as error:
        print(f"Error during approval cleanup: {error}")
        await edit_note(callback_query.message, "Could not clear list", "Please try again.")
        await callback_query.answer("Could not complete the action.", show_alert=True)


__module__ = "𝖠𝗉𝗉𝗋𝗈𝗏𝖺𝗅"

__help__ = """𝖲𝗈𝗆𝖾𝗍𝗂𝗆𝖾𝗌, 𝗒𝗈𝗎 𝗆𝗂𝗀𝗁𝗍 𝗍𝗋𝗎𝗌𝗍 𝖺 𝗎𝗌𝖾𝗋 𝗇𝗈𝗍 𝗍𝗈 𝗌𝖾𝗇𝖽 𝗎𝗇𝗐𝖺𝗇𝗍𝖾𝖽 𝖼𝗈𝗇𝗍𝖾𝗇𝗍.
 𝖬𝖺𝗒𝖻𝖾 𝗇𝗈𝗍 𝖾𝗇𝗈𝗎𝗀𝗁 𝗍𝗈 𝗆𝖺𝗄𝖾 𝗍𝗁𝖾𝗆 𝖺𝖽𝗆𝗂𝗇, 𝖻𝗎𝗍 𝗒𝗈𝗎 𝗆𝗂𝗀𝗁𝗍 𝖻𝖾 𝗈𝗄 𝗐𝗂𝗍𝗁 𝗅𝗈𝖼𝗄𝗌, 𝖻𝗅𝖺𝖼𝗄𝗅𝗂𝗌𝗍𝗌, 𝖺𝗇𝖽 𝖺𝗇𝗍𝗂𝖿𝗅𝗈𝗈𝖽 𝗇𝗈𝗍 𝖺𝗉𝗉𝗅𝗒𝗂𝗇𝗀 𝗍𝗈 𝗍𝗁𝖾𝗆.

𝖳𝗁𝖺𝗍'𝗌 𝗐𝗁𝖺𝗍 𝖺𝗉𝗉𝗋𝗈𝗏𝖺𝗅𝗌 𝖺𝗋𝖾 𝖿𝗈𝗋 - 𝖺𝗉𝗉𝗋𝗈𝗏𝖾 𝗈𝖿 𝗍𝗋𝗎𝗌𝗍𝗐𝗈𝗋𝗍𝗁𝗒 𝗎𝗌𝖾𝗋𝗌 𝗍𝗈 𝖺𝗅𝗅𝗈𝗐 𝗍𝗁𝖾𝗆 𝗍𝗈 𝗌𝖾𝗇𝖽 𝗆𝖾𝗌𝗌𝖺𝗀𝖾𝗌 𝖿𝗋𝖾𝖾𝗅𝗒.

**𝖮𝗐𝗇𝖾𝗋 𝖮𝗇𝗅𝗒:**
   ✧ `/𝗎𝗇𝖺𝗉𝗉𝗋𝗈𝗏𝖾𝖺𝗅𝗅` **:** 𝖴𝗇𝖺𝗉𝗉𝗋𝗈𝗏𝖾 **𝖠𝖫𝖫** 𝗎𝗌𝖾𝗋𝗌 𝗂𝗇 𝖺 𝖼𝗁𝖺𝗍. 𝖳𝗁𝗂𝗌 𝖺𝖼𝗍𝗂𝗈𝗇 𝖼𝖺𝗇𝗇𝗈𝗍 𝖻𝖾 𝗎𝗇𝖽𝗈𝗇𝖾.

**𝖠𝖽𝗆𝗂𝗇 𝖢𝗈𝗆𝗆𝖺𝗇𝖽𝗌:**
   ✧ `/𝖺𝗉𝗉𝗋𝗈𝗏𝖾` (𝗎𝗌𝖾𝗋) **:** 𝖠𝗉𝗉𝗋𝗈𝗏𝖾 𝖺 𝗎𝗌𝖾𝗋. 𝖫𝗈𝖼𝗄𝗌, 𝖻𝗅𝖺𝖼𝗄𝗅𝗂𝗌𝗍𝗌, 𝖺𝗇𝖽 𝖺𝗇𝗍𝗂𝖿𝗅𝗈𝗈𝖽 𝗐𝗈𝗇'𝗍 𝖺𝗉𝗉𝗅𝗒 𝗍𝗈 𝗍𝗁𝖾𝗆 𝖺𝗇𝗒𝗆𝗈𝗋𝖾.
   ✧ `/𝗎𝗇𝖺𝗉𝗉𝗋𝗈𝗏𝖾` (𝗎𝗌𝖾𝗋) **:** 𝖴𝗇𝖺𝗉𝗉𝗋𝗈𝗏𝖾 𝖺 𝗎𝗌𝖾𝗋. 𝖳𝗁𝖾𝗒 𝗐𝗂𝗅𝗅 𝗇𝗈𝗐 𝖻𝖾 𝗌𝗎𝖻𝗃𝖾𝖼𝗍 𝗍𝗈 𝗅𝗈𝖼𝗄𝗌, 𝖻𝗅𝖺𝖼𝗄𝗅𝗂𝗌𝗍𝗌, 𝖺𝗇𝖽 𝖺𝗇𝗍𝗂𝖿𝗅𝗈𝗈𝖽 𝖺𝗀𝖺𝗂𝗇.
   ✧ `/𝖺𝗉𝗉𝗋𝗈𝗏𝖾𝖽` **:** 𝖫𝗂𝗌𝗍 𝖺𝗅𝗅 𝖺𝗉𝗉𝗋𝗈𝗏𝖾𝖽 𝗎𝗌𝖾𝗋𝗌.
 """
