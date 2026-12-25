"""Guardian: per-chat delayed cleanup for edited messages and common media."""
import html
import logging
from datetime import datetime, timedelta
from types import SimpleNamespace

from cachetools import TTLCache
from pyrogram import filters
from pyrogram.enums import ChatType
from pyrogram.errors import RPCError
from pyrogram.types import InlineKeyboardMarkup

from config import config
from Nobara import app, scheduler
from Nobara.database.guardian_db import (
    add_permit,
    clear_deletions,
    clear_message_deletions,
    clear_user_deletions,
    due_deletions,
    find_permit_by_username,
    get_settings,
    is_permitted,
    list_permits,
    remove_deletion,
    remove_permit,
    retry_deletion,
    schedule_deletion,
    update_settings,
)
from Nobara.helper.guardian import (
    format_delay,
    has_guardian_admin_rights,
    has_guardian_delete_permission,
    is_guardian_media,
    is_verified_anonymous_admin_message,
    parse_delay,
)
from Nobara.helper.rich_ui import bot_display_name, colored_button, edit_rich, reply_rich, rich_screen, small_caps

log = logging.getLogger("Manager.Guardian")
TRUST_CACHE = TTLCache(maxsize=4096, ttl=30)
TIMER_KINDS = {"edit": "edit_delay_seconds", "media": "media_delay_seconds"}


def _group_message(message):
    return bool(message.chat and message.chat.type in {ChatType.GROUP, ChatType.SUPERGROUP})


def _user_id(message):
    return message.from_user.id if message.from_user else None


def _is_owner(user_id):
    return bool(user_id and config.OWNER_ID and int(user_id) == int(config.OWNER_ID))


async def _verified_member(client, chat_id, user_id):
    try:
        member = await client.get_chat_member(chat_id, user_id)
    except (RPCError, ValueError, TypeError):
        return None
    except Exception:
        log.debug("Guardian could not verify a chat member")
        return None
    return member


async def _user_is_authorized(client, chat_id, user_id):
    if _is_owner(user_id):
        return True
    member = await _verified_member(client, chat_id, user_id)
    return has_guardian_admin_rights(member)


async def _bot_can_delete(client, chat_id):
    bot = getattr(client, "me", None)
    if bot is None:
        try:
            bot = await client.get_me()
        except Exception:
            return False
    member = await _verified_member(client, chat_id, bot.id)
    if not member:
        return False
    return has_guardian_delete_permission(member)


async def _authorize_command(client, message):
    """Authorize bot owner, chat owner, or a verified admin with both required rights."""
    if not _group_message(message):
        return False, None
    user_id = _user_id(message)
    if _is_owner(user_id):
        return True, user_id
    if message.from_user and message.from_user.is_bot:
        return False, None

    if message.sender_chat:
        # Match the actual group sender, then still verify its admin privileges below.
        if not is_verified_anonymous_admin_message(message):
            return False, None
        actor_id = message.sender_chat.id
    else:
        if user_id is None:
            return False, None
        actor_id = user_id

    return await _user_is_authorized(client, message.chat.id, actor_id), user_id or actor_id


async def _trusted_sender(client, message):
    user_id = _user_id(message)
    chat_id = message.chat.id
    if user_id and _is_owner(user_id):
        return True
    if message.sender_chat:
        # Linked-channel posts or other sender chats do not match this group identity.
        return is_verified_anonymous_admin_message(message)
    if not user_id:
        return False
    key = (chat_id, user_id)
    if key in TRUST_CACHE:
        return TRUST_CACHE[key]

    trusted = await is_permitted(chat_id, user_id)
    if not trusted:
        member = await _verified_member(client, chat_id, user_id)
        trusted = has_guardian_admin_rights(member)
    TRUST_CACHE[key] = trusted
    return trusted


async def _reply(message, title, body, *, note=None, quote=None, reply_markup=None):
    rich_html, fallback_html = rich_screen(
        f"🛡 {bot_display_name(app)} · {title}", body, note=note, quote=quote,
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    return await reply_rich(
        message, rich_html, fallback_html, reply_markup=reply_markup,
        disable_web_page_preview=True,
    )


async def _edit(message, title, body, *, note=None, quote=None, reply_markup=None):
    rich_html, fallback_html = rich_screen(
        f"🛡 {bot_display_name(app)} · {title}", body, note=note, quote=quote,
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    return await edit_rich(
        message, rich_html, fallback_html, reply_markup=reply_markup,
        disable_web_page_preview=True,
    )


async def _require_admin(client, message):
    allowed, _actor_id = await _authorize_command(client, message)
    if not allowed:
        await _reply(
            message,
            "Guardian access denied",
            "<p>Use Guardian only as the bot owner, chat owner, or an admin with both <b>Ban Users</b> and <b>Add Admins</b> rights.</p>",
            quote="Anonymous admins must be verifiable as this group and have both rights; otherwise run the command from your user account.",
        )
    return allowed


def _command_markup(callback="guardian_status"):
    return InlineKeyboardMarkup([[
        colored_button("🛡 Guardian status", callback_data=callback, style="primary")
    ]])


@app.on_message(
    filters.command(["setdelay", "editdelay", "mediadelay"], prefixes=config.COMMAND_PREFIXES)
    & filters.group
)
async def set_guardian_delay(client, message):
    if not await _require_admin(client, message):
        return
    command = (message.command[0] if message.command else "").lstrip("/!.").casefold()
    args = message.command[1:] if message.command else []
    if len(args) != 1:
        await _reply(
            message,
            "Timer format",
            "<p>Give one delay from <code>1s</code> to <code>6h</code>, such as <code>30s</code>, <code>1m30s</code>, or <code>2h</code>. Use <code>off</code> to disable it.</p>",
            quote=".setdelay changes both timers; .editdelay and .mediadelay change one.",
        )
        return
    try:
        seconds = parse_delay(args[0])
    except ValueError as exc:
        await _reply(message, "Invalid delay", f"<p>{html.escape(str(exc))}</p>")
        return

    if command == "setdelay":
        fields = {"edit_delay_seconds": seconds, "media_delay_seconds": seconds}
        kinds = ("edit", "media")
        label = "edit and media"
    elif command == "editdelay":
        fields = {"edit_delay_seconds": seconds}
        kinds = ("edit",)
        label = "edited-message"
    else:
        fields = {"media_delay_seconds": seconds}
        kinds = ("media",)
        label = "media"

    await update_settings(message.chat.id, fields)
    if seconds is None:
        for kind in kinds:
            await clear_deletions(message.chat.id, kind)
    body = (
        f"<p>The {label} deletion delay is now <code>{format_delay(seconds)}</code>.</p>"
        "<p>Existing scheduled deletions keep their original due time unless this timer is turned off.</p>"
    )
    await _reply(
        message,
        "Timer saved",
        body,
        note="Guardian is currently enabled." if (await get_settings(message.chat.id))["enabled"] else "Turn it on with .guard on when ready.",
        reply_markup=_command_markup(),
    )


@app.on_message(filters.command("guard", prefixes=config.COMMAND_PREFIXES) & filters.group)
async def guardian_toggle(client, message):
    if not await _require_admin(client, message):
        return
    args = message.command[1:] if message.command else []
    if len(args) > 1 or (args and args[0].casefold() not in {"on", "off"}):
        await _reply(
            message,
            "Guardian control",
            "<p>Use <code>.guard</code> to view status, or <code>.guard on</code> / <code>.guard off</code> to switch it.</p>",
        )
        return
    if args:
        enabled = args[0].casefold() == "on"
        if enabled and not await _bot_can_delete(client, message.chat.id):
            await _reply(
                message,
                "Delete permission needed",
                "<p>Promote this clone bot and grant it <b>Delete Messages</b> before enabling Guardian.</p>",
            )
            return
        await update_settings(message.chat.id, {"enabled": enabled})
        if not enabled:
            await clear_deletions(message.chat.id)
    settings = await get_settings(message.chat.id)
    await _reply(
        message,
        "Guardian status",
        _status_body(settings),
        note="On — new edits and configured media will be scheduled." if settings["enabled"] else "Off — no new deletion timers will be scheduled.",
        quote="Use .setdelay, .editdelay, or .mediadelay to adjust timers.",
        reply_markup=_command_markup(),
    )


def _status_body(settings):
    return (
        "<table border=\"1\"><tr><th>Rule</th><th>Delay</th></tr>"
        f"<tr><td>Edited messages</td><td><code>{format_delay(settings.get('edit_delay_seconds'))}</code></td></tr>"
        f"<tr><td>Supported media</td><td><code>{format_delay(settings.get('media_delay_seconds'))}</code></td></tr>"
        "</table>"
    )


@app.on_callback_query(filters.regex(r"^guardian_status$"))
async def guardian_status_callback(client, query):
    if not _group_message(query.message):
        await query.answer(small_caps("Guardian settings are available in groups."), show_alert=True)
        return
    if not await _user_is_authorized(client, query.message.chat.id, query.from_user.id):
        await query.answer(small_caps("Guardian status is limited to authorized admins."), show_alert=True)
        return
    settings = await get_settings(query.message.chat.id)
    await _edit(
        query.message,
        "Guardian status",
        _status_body(settings),
        note="On" if settings["enabled"] else "Off",
        quote="Timers are configured independently per chat.",
    )
    await query.answer()


async def _resolve_target(client, message):
    if message.reply_to_message and message.reply_to_message.from_user:
        return message.reply_to_message.from_user
    args = message.command[1:] if message.command else []
    if len(args) != 1:
        return None
    value = args[0]
    try:
        if value.lstrip("+").isdigit():
            user_id = int(value)
            if user_id > 0:
                # Telegram cannot resolve every numeric user ID via get_users; a
                # numeric permit is still useful for IDs not previously seen here.
                try:
                    target = await client.get_users(user_id)
                    if target:
                        return target
                except Exception:
                    pass
                return SimpleNamespace(id=user_id, username=None, first_name="User", is_bot=False)
            return None
        if value.startswith("@") and len(value) > 1:
            try:
                target = await client.get_users(value)
                if target:
                    return target
            except Exception:
                pass
            permit = await find_permit_by_username(message.chat.id, value)
            if permit:
                return SimpleNamespace(
                    id=int(permit["user_id"]),
                    username=permit.get("username"),
                    first_name=permit.get("first_name") or "User",
                    is_bot=False,
                )
            return None
    except (RPCError, ValueError, TypeError):
        return None
    except Exception:
        return None
    return None


@app.on_message(filters.command("permit", prefixes=config.COMMAND_PREFIXES) & filters.group)
async def guardian_permit(client, message):
    if not await _require_admin(client, message):
        return
    target = await _resolve_target(client, message)
    if not target:
        await _reply(
            message,
            "Permit a trusted user",
            "<p>Reply to a user's message, or use <code>.permit 123456</code> / <code>.permit @username</code>.</p>",
        )
        return
    if target.is_bot:
        await _reply(message, "Cannot permit bots", "<p>Only human accounts can be added to the permit list.</p>")
        return
    _, actor_id = await _authorize_command(client, message)
    await add_permit(
        message.chat.id,
        target.id,
        username=target.username,
        first_name=target.first_name,
        added_by=actor_id,
    )
    TRUST_CACHE[(message.chat.id, target.id)] = True
    await clear_user_deletions(message.chat.id, target.id)
    label = f"{html.escape(target.first_name or 'User')} · <code>{target.id}</code>"
    if target.username:
        label += f" · @{html.escape(target.username)}"
    await _reply(
        message,
        "Trusted user added",
        f"<p>{label}</p><p>Their pending Guardian deletion timers were cancelled.</p>",
    )


@app.on_message(filters.command("unpermit", prefixes=config.COMMAND_PREFIXES) & filters.group)
async def guardian_unpermit(client, message):
    if not await _require_admin(client, message):
        return
    target = await _resolve_target(client, message)
    if not target:
        await _reply(
            message,
            "Remove a trusted user",
            "<p>Reply to a user's message, or use <code>.unpermit 123456</code> / <code>.unpermit @username</code>.</p>",
        )
        return
    await remove_permit(message.chat.id, target.id)
    TRUST_CACHE.pop((message.chat.id, target.id), None)
    await _reply(
        message,
        "Permit removed",
        f"<p><code>{target.id}</code> is no longer explicitly trusted. Future edits and media follow the chat's Guardian rules.</p>",
    )


@app.on_message(filters.command("permitlist", prefixes=config.COMMAND_PREFIXES) & filters.group)
async def guardian_permit_list(client, message):
    if not await _require_admin(client, message):
        return
    entries = await list_permits(message.chat.id, limit=100)
    if not entries:
        body = "<p>No trusted users are currently permitted.</p>"
    else:
        visible = entries[:30]
        lines = []
        for item in visible:
            label = html.escape(item.get("first_name") or "User")
            if item.get("username"):
                label += f" · @{html.escape(item['username'])}"
            lines.append(f"<li>{label} <code>{int(item['user_id'])}</code></li>")
        remainder = len(entries) - len(visible)
        if remainder:
            lines.append(f"<li>… and {remainder} more</li>")
        body = "<ul>" + "".join(lines) + "</ul>"
    await _reply(message, "Permitted users", body, note=f"{len(entries)} trusted users")


async def _schedule_message(client, message, kind):
    if not _group_message(message) or message.service:
        return
    if kind == "media" and not is_guardian_media(message):
        return
    if message.from_user and message.from_user.is_bot:
        return
    settings = await get_settings(message.chat.id)
    delay = settings.get(TIMER_KINDS[kind])
    if not settings.get("enabled") or delay is None or int(delay) < 1:
        return
    if await _trusted_sender(client, message):
        return
    sender_id = _user_id(message)
    await schedule_deletion(
        message.chat.id,
        message.id,
        kind,
        datetime.utcnow() + timedelta(seconds=int(delay)),
        sender_id=sender_id,
    )


@app.on_message(filters.group & filters.media)
async def guardian_media_message(client, message):
    await _schedule_message(client, message, "media")


@app.on_edited_message(filters.group)
async def guardian_edited_message(client, message):
    await _schedule_message(client, message, "edit")


async def process_due_deletions():
    now = datetime.utcnow()
    tasks = await due_deletions(now, limit=100)
    processed_messages = set()
    for task in tasks:
        chat_id = int(task["chat_id"])
        message_id = int(task["message_id"])
        message_key = (chat_id, message_id)
        if message_key in processed_messages:
            continue
        try:
            settings = await get_settings(chat_id)
            field = TIMER_KINDS.get(task.get("kind"))
            if not settings.get("enabled"):
                await clear_message_deletions(chat_id, message_id)
                processed_messages.add(message_key)
                continue
            if not field or settings.get(field) is None:
                await remove_deletion(task["_id"])
                continue
            sender_id = task.get("sender_id")
            if sender_id and await is_permitted(chat_id, int(sender_id)):
                await clear_message_deletions(chat_id, message_id)
                processed_messages.add(message_key)
                continue
            await app.delete_messages(chat_id, message_id)
            processed_messages.add(message_key)
        except Exception as exc:
            processed_messages.add(message_key)
            attempts = int(task.get("attempts", 0)) + 1
            if attempts >= 5:
                await remove_deletion(task["_id"])
                log.warning("Guardian removed a deletion timer after repeated Telegram errors")
            else:
                retry_after = getattr(exc, "value", None)
                try:
                    backoff = min(3600, max(5, int(retry_after))) if retry_after else min(60, 2 ** attempts * 5)
                except (TypeError, ValueError):
                    backoff = min(60, 2 ** attempts * 5)
                await retry_deletion(task["_id"], attempts, now + timedelta(seconds=backoff))
            continue
        await clear_message_deletions(chat_id, message_id)


async def initialize_guardian():
    """Resume persisted due timers, then poll the durable queue every second."""
    try:
        await process_due_deletions()
    except Exception:
        log.exception("Guardian recovery pass failed; the scheduled worker will retry")
    scheduler.add_job(
        process_due_deletions,
        "interval",
        seconds=1,
        id="guardian-persisted-deletions",
        replace_existing=True,
        max_instances=1,
        coalesce=True,
    )


__module__ = "Guardian"
__help__ = """🛡 Guardian — delayed edit and media cleanup

• `.setdelay 30s` / `.setdelay 5m` — set the edit and media timers together.
• `.editdelay 15s` / `.editdelay off` — set or disable edited-message cleanup.
• `.mediadelay 30s` / `.mediadelay off` — set or disable media cleanup.
• `.guard` — inspect status; `.guard on` / `.guard off` controls Guardian.
• `.permit` (reply, ID, or @username) — exempt a trusted user from cleanup.
• `.unpermit` (reply, ID, or @username) — remove a user's exemption.
• `.permitlist` — list trusted users.

Timer range: 1 second to 6 hours; supports 10s, 1m30s, 5m, and 2h.
Supported media: photo, video, voice, audio, document, GIF/animation, and sticker.
Commands require the clone owner, chat owner, or an admin with both Ban Users and Add Admins rights.
"""
