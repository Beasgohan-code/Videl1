from pyrogram.types import Message, CallbackQuery, ChatMember
from pyrogram.enums import ChatMemberStatus , ChatMembersFilter
from functools import wraps
from Nobara import app , admin_cache , log
from pyrogram.errors import RPCError
import json
from Nobara.yumeko import USER_NOT_ADMIN

def load_sudoers():
    """Load the sudoers.json file dynamically."""
    with open("sudoers.json", "r") as f:
        return json.load(f)

def get_privileged_users():
    """Combine all privileged user IDs into one list dynamically."""
    sudoers = load_sudoers()
    return (
        sudoers.get("Hokages", []) +
        sudoers.get("Jonins", []) +
        sudoers.get("Chunins", [])
    )

def _member_has_privilege(member, privilege_name):
    if member.status == ChatMemberStatus.OWNER:
        return True
    if member.status != ChatMemberStatus.ADMINISTRATOR:
        return False
    privileges = getattr(member, "privileges", None)
    return bool(privileges and getattr(privileges, privilege_name, False))


def _cache_member_privileges(cache, chat_id, member):
    user_id = member.user.id
    cache[(chat_id, user_id)] = {
        "is_admin": member.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER],
        "is_owner": member.status == ChatMemberStatus.OWNER,
        "privileges": member.privileges if member.privileges else None,
    }


def _replace_chat_admin_cache(cache, chat_id, admins):
    """Replace a single chat's cached admins without touching other chats."""
    for key in tuple(cache):
        if isinstance(key, tuple) and len(key) == 2 and key[0] == chat_id:
            cache.pop(key, None)
    for admin in admins:
        user_id = admin.user.id
        cache[(chat_id, user_id)] = {
            "is_admin": admin.status in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER],
            "is_owner": admin.status == ChatMemberStatus.OWNER,
            "privileges": admin.privileges if admin.privileges else None,
        }
    return len(admins)


async def cache_all_admin(chat_id):
    # Fetch completely before replacing: transient API failures leave the last
    # known cache intact rather than clearing it to a misleading empty state.
    admins = [admin async for admin in app.get_chat_members(chat_id, filter=ChatMembersFilter.ADMINISTRATORS)]
    _replace_chat_admin_cache(admin_cache, chat_id, admins)

async def fetch_admin_privileges(chat_id, user_id):
    """Fetch admin privileges from the Telegram API and cache them."""
    try :
        await cache_all_admin(chat_id)
        privileges = admin_cache.get((chat_id, user_id))
        return privileges
    except :
        return

def ensure_privilege(privilege_name):
    def decorator(func):
        @wraps(func)
        async def wrapper(client: app, update, *args, **kwargs):  # type: ignore
            if isinstance(update, Message):
                user_id = update.from_user.id
            elif isinstance(update, CallbackQuery):
                user_id = update.from_user.id
            else:
                return

            # Dynamically fetch privileged users
            privileged_users = get_privileged_users()

            # Allow privileged users to bypass checks
            if user_id in privileged_users:
                return await func(client, update, *args, **kwargs)

            chat_id = update.chat.id if isinstance(update, Message) else update.message.chat.id
            try:
                member = await app.get_chat_member(chat_id, user_id)
            except Exception as exc:
                log.warning("Could not verify current chat-admin privileges (%s)", type(exc).__name__)
                denial = "Could not verify your current admin rights; command denied."
                if isinstance(update, Message):
                    await update.reply(denial)
                elif isinstance(update, CallbackQuery):
                    await update.answer(denial, show_alert=True)
                return

            if member.status not in [ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.OWNER]:
                if isinstance(update, Message):
                    await update.reply(USER_NOT_ADMIN)
                elif isinstance(update, CallbackQuery):
                    await update.answer(USER_NOT_ADMIN, show_alert=True)
                return

            # Use the live Telegram member record for authorization and refresh
            # the cache; cached privileges alone can outlive a demotion/change.
            _cache_member_privileges(admin_cache, chat_id, member)
            if not _member_has_privilege(member, privilege_name):
                if isinstance(update, Message):
                    await update.reply(f"You need the {privilege_name} privilege to use this command.")
                elif isinstance(update, CallbackQuery):
                    await update.answer(f"You need the {privilege_name} privilege to use this.", show_alert=True)
                return

            return await func(client, update, *args, **kwargs)

        return wrapper
    return decorator

def can_manage_chat(func):
    return ensure_privilege("can_manage_chat")(func)

def can_delete_messages(func):
    return ensure_privilege("can_delete_messages")(func)

def can_manage_video_chats(func):
    return ensure_privilege("can_manage_video_chats")(func)

def can_restrict_members(func):
    return ensure_privilege("can_restrict_members")(func)

def can_promote_members(func):
    return ensure_privilege("can_promote_members")(func)

def can_change_info(func):
    return ensure_privilege("can_change_info")(func)

def can_post_messages(func):
    return ensure_privilege("can_post_messages")(func)

def can_edit_messages(func):
    return ensure_privilege("can_edit_messages")(func)

def can_invite_users(func):
    return ensure_privilege("can_invite_users")(func)

def can_pin_messages(func):
    return ensure_privilege("can_pin_messages")(func)

def is_anonymous(func):
    return ensure_privilege("is_anonymous")(func)

#==================================================================================================================================#

def ensure_admin_or_owner(required_role=None):
    """
    Ensure the user is an admin or owner. Optionally specify required_role ('admin' or 'owner').
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(client, update, *args, **kwargs):
            if isinstance(update, Message):
                chat_id = update.chat.id
                user_id = update.from_user.id
            elif isinstance(update, CallbackQuery):
                chat_id = update.message.chat.id
                user_id = update.from_user.id
            else:
                await update.reply("Unsupported update type.")
                return

            # Dynamically fetch privileged users
            privileged_users = get_privileged_users()

            # Allow privileged users to bypass checks
            if user_id in privileged_users:
                return await func(client, update, *args, **kwargs)

            try:
                member_status = await client.get_chat_member(chat_id, user_id)

                is_admin = member_status.status in [
                    ChatMemberStatus.ADMINISTRATOR,
                    ChatMemberStatus.OWNER,
                ]
                is_owner = member_status.status == ChatMemberStatus.OWNER

                if not is_admin:
                    if isinstance(update, Message):
                        await update.reply(USER_NOT_ADMIN)
                    elif isinstance(update, CallbackQuery):
                        await update.answer(USER_NOT_ADMIN, show_alert=True)
                    return

                if required_role == "owner" and not is_owner:
                    if isinstance(update, Message):
                        await update.reply("𝖸𝗈𝗎 𝖬𝗎𝗌𝗍 𝖡𝖾 𝖳𝗁𝖾 𝖢𝗁𝖺𝗍 𝖮𝗐𝗇𝖾𝗋 𝖳𝗈 𝖴𝗌𝖾 𝖳𝗁𝗂𝗌 𝖢𝗈𝗆𝗆𝖺𝗇𝖽.")
                    elif isinstance(update, CallbackQuery):
                        await update.answer("𝖸𝗈𝗎 𝖬𝗎𝗌𝗍 𝖡𝖾 𝖳𝗁𝖾 𝖢𝗁𝖺𝗍 𝖮𝗐𝗇𝖾𝗋 𝖳𝗈 𝖴𝗌𝖾 𝖳𝗁𝗂𝗌.", show_alert=True)
                    return

                return await func(client, update, *args, **kwargs)

            except RPCError as e:
                log.info(f"Failed to verify privileges: {e}")
                if isinstance(update, Message):
                    return
                elif isinstance(update, CallbackQuery):
                    return

        return wrapper
    return decorator


def chatadmin(func):
    return ensure_admin_or_owner(required_role="admin")(func)

def chatowner(func):
    return ensure_admin_or_owner(required_role="owner")(func)
