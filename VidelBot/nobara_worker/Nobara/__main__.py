import os
import importlib
import asyncio
import json
import html
import time
import re
from pyrogram import idle, filters , Client
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery, Message
from Nobara.helper.rich_ui import (
    bot_display_name, colored_button, edit_rich, filter_module_names, format_start_message,
    help_html, is_valid_button_url, parse_help_query, reply_rich, rich_image, rich_screen, small_caps,
)
from Nobara import app, log, telebot, BACKUP_FILE_JSON, ptb, scheduler, start_time
from config import config
from Nobara.helper.on_start import edit_restart_message, clear_downloads_folder, notify_startup
from Nobara.admin.roleassign import ensure_owner_is_hokage
from Nobara.helper.state import initialize_services
from Nobara.database import clone_start_settings, setup_indexes, db
from Nobara.admin.backup import restore_db
from Nobara.decorator.save import save
from Nobara.decorator.errors import error

MODULES = ["modules", "watchers", "admin", "decorator"]
LOADED_MODULES = {}
MODULE_SEARCH_RESULTS = {}  # chat_id -> module names, retained while paging/search detail screens

# Load modules and extract __module__ and __help__
def load_modules_from_folder(folder_name):
    folder_path = os.path.join(os.path.dirname(__file__), folder_name)
    for filename in os.listdir(folder_path):
        if filename.endswith(".py") and filename != "__init__.py":
            # These single-instance administrative tools execute arbitrary code,
            # mutate the shared checkout, or replace their supervised process.
            # They are deliberately not exposed to clone owners.
            if folder_name == "admin" and filename in {"eval.py", "git.py"}:
                continue
            module_name = filename[:-3]
            module = importlib.import_module(f"Nobara.{folder_name}.{module_name}")
            __module__ = getattr(module, "__module__", None)
            __help__ = getattr(module, "__help__", None)
            if __module__ and __help__:
                LOADED_MODULES[__module__] = __help__

def load_all_modules():
    for folder in MODULES:
        load_modules_from_folder(folder)
    log.info(f"Loaded {len(LOADED_MODULES)} modules: {', '.join(sorted(LOADED_MODULES.keys()))}")

_MODULE_BUTTON_LABELS = {
    "afk": "AFK",
    "antichannel": "Anti-Channel",
    "antiflood": "Anti-Flood",
    "cust_filters": "Custom Filters",
    "ids": "IDs",
    "img": "Image Tools",
    "joinreq": "Join Requests",
    "log_channel": "Log Channel",
    "massaction": "Mass Actions",
    "mics": "Lyrics",
    "music": "Music Studio",
    "pokedex": "Pokédex",
    "sgen": "Session Generator",
    "social_media_downloader": "Social Downloader",
    "tgm_tgt": "Telegraph Upload",
    "tts": "Text to Speech",
    "ud": "Urban Dictionary",
    "upscale": "Image Upscaler",
    "writetool": "Writing Tools",
}


def module_button_label(name):
    """Turn module slugs into concise, readable labels without changing callbacks."""
    return _MODULE_BUTTON_LABELS.get(name, name.replace("_", " ").title())


_HELP_MODULE_ICON_RULES = (
    (("admin", "ban", "blacklist", "lock", "warn", "guardian", "channel", "flood", "massaction", "approve", "joinreq", "roleassign"), "🛡"),
    (("welcome", "afk", "alive", "dm_activity"), "👋"),
    (("music", "mics", "lyrics"), "🎵"),
    (("tts", "voice"), "🎤"),
    (("social_media", "downloader", "tgm_tgt", "telegraph"), "🎬"),
    (("img", "image", "upscale", "sticker", "logo"), "🖼"),
    (("anime", "pokedex", "games", "sports", "couple", "cosplay", "imposter", "fun"), "🎮"),
    (("backup", "session", "sgen", "botadmin"), "🔒"),
    (("write", "translate", "urban", "paste", "quotes", "quotly", "fonts", "ask", "tiny"), "📝"),
    (("stats", "speedtest", "news", "announcement", "broadcast", "bug", "errors"), "📊"),
    (("id", "info"), "ℹ"),
    (("filter", "search", "reverse"), "🔎"),
)
_HELP_DEFAULT_ICONS = ("✨", "📄", "🌐", "💬", "⚡", "🎨", "📣", "📰", "📂")


def module_button_icon(name, index=0):
    """Choose a relevant registered premium emoji for each module help shortcut."""
    key = str(name or "").lower().replace("-", "_")
    for terms, glyph in _HELP_MODULE_ICON_RULES:
        if any(term in key for term in terms):
            return glyph
    return _HELP_DEFAULT_ICONS[index % len(_HELP_DEFAULT_ICONS)]


def help_button(text, *, icon="✨", callback_data=None, url=None, style="primary"):
    """Build a help-navigation button with its own registered premium icon."""
    return colored_button(f"{icon} {text}", callback_data=callback_data, url=url, style=style)


# Module library paging and search navigation.
def get_paginated_buttons(page=1, items_per_page=15, modules=None):
    all_modules = sorted(LOADED_MODULES.keys())
    module_indexes = {name: index for index, name in enumerate(all_modules)}
    visible_modules = all_modules if modules is None else list(modules)
    items_per_page = max(1, int(items_per_page))
    total_pages = max(1, (len(visible_modules) + items_per_page - 1) // items_per_page)
    page = max(1, min(int(page), total_pages))

    start_idx = (page - 1) * items_per_page
    current_modules = visible_modules[start_idx:start_idx + items_per_page]
    buttons = [
        help_button(
            module_button_label(name),
            icon=module_button_icon(name, start_idx + offset),
            callback_data=f"help_{module_indexes[name]}_{page}",
            style="success",
        )
        for offset, name in enumerate(current_modules)
    ]
    # Two columns keep long, human-readable command names tappable on phones.
    button_rows = [buttons[i:i + 2] for i in range(0, len(buttons), 2)]

    if total_pages > 1:
        if page == 1:
            button_rows.append([
                help_button("Next", icon="➡", callback_data=f"area_{page + 1}", style="primary")
            ])
        elif page == total_pages:
            button_rows.append([
                help_button("Back", icon="⬅", callback_data=f"area_{page - 1}", style="default")
            ])
        else:
            button_rows.append([
                help_button("Back", icon="⬅", callback_data=f"area_{page - 1}", style="default"),
                help_button("Next", icon="➡", callback_data=f"area_{page + 1}", style="primary"),
            ])

    button_rows.append([
        help_button("Search commands", icon="🔎", callback_data="search_help", style="primary"),
        help_button("Close", icon="🗑", callback_data="delete", style="danger"),
    ])
    return InlineKeyboardMarkup(button_rows)

# Helper to generate the main menu buttons
def get_main_menu_buttons():
    buttons = []
    bot_username = getattr(getattr(app, "me", None), "username", None)
    if isinstance(bot_username, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", bot_username, flags=re.ASCII):
        buttons.append([
            colored_button(
                "➕ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ",
                url=f"https://t.me/{bot_username}?startgroup=true",
                style="success",
            )
        ])

    contacts = []
    support_link = str(getattr(config, "SUPPORT_CHAT_LINK", "") or "").strip()
    if support_link.rstrip("/") not in {"", "https://t.me", "http://t.me"}:
        if is_valid_button_url(support_link):
            contacts.append(colored_button("🤝 Sᴜᴘᴘᴏʀᴛ", url=support_link, style="primary"))
        else:
            log.warning("Ignoring invalid clone support button URL")
    owner_id = int(getattr(config, "OWNER_ID", 0) or 0)
    if owner_id > 0:
        contacts.append(colored_button("👤 ᴏᴡɴᴇʀ", user_id=owner_id, style="primary"))
    if contacts:
        buttons.append(contacts)

    buttons.append([
        help_button("Commands", icon="📄", callback_data="yumeko_help", style="success"),
        colored_button("ℹ️ About", callback_data="about", style="primary"),
    ])
    return InlineKeyboardMarkup(buttons)


def format_uptime(seconds):
    """Render worker uptime compactly for the welcome card."""
    remaining = max(0, int(seconds or 0))
    days, remaining = divmod(remaining, 86400)
    hours, remaining = divmod(remaining, 3600)
    minutes, seconds = divmod(remaining, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes:
        parts.append(f"{minutes}m")
    if seconds or not parts:
        parts.append(f"{seconds}s")
    return " ".join(parts[:2])


def default_start_body(user_mention, bot_mention, start_picture, uptime, module_count):
    """Build a personalized, ordered default welcome; custom copy remains untouched."""
    picture = rich_image(start_picture)
    if picture:
        picture += "<br><br>"
    return (
        picture
        + f"<p><b>Hey, {user_mention}</b> 👋<br>"
        + f"I'm {bot_mention} — your versatile group-management assistant.</p>"
        + "<blockquote><b>What I can do</b><br>"
        + "01 · Seamless group management<br>"
        + "02 · Powerful moderation tools<br>"
        + "03 · Welcomes and community features<br>"
        + "04 · Music, media, and fun</blockquote>"
        + f"<p><i>Online · <code>{html.escape(uptime)}</code> · {int(module_count)} tools ready</i></p>"
    )


@app.on_message(filters.command("start" , config.COMMAND_PREFIXES) & filters.private)
@error
@save
async def start_cmd(_, message : Message):

    # Check for parameters passed with the start command
    if len(message.command) > 1 and message.command[1] == "help":
        await help_command(Client, message)
        return

    # Signal activity while clone-specific welcome settings are fetched.
    try:
        await message.reply_chat_action("typing")
    except Exception:
        pass

    # Do not send a hard-coded Telegram file_id here: file IDs are scoped to the
    # bot that obtained them, so this fails with MEDIA_EMPTY on Videl clones.
    try:
        start_settings = await clone_start_settings(config.BOT_ID)
    except Exception:
        log.warning("Clone welcome settings could not be loaded; using the built-in screen")
        start_settings = {}
    start_message = str(start_settings.get("start_message") or "").strip()
    start_picture = str(start_settings.get("start_pic") or "").strip() or config.START_IMG_URL
    user_mention = message.from_user.mention(style="html")
    bot_mention = app.me.mention(style="html")
    bot_name = bot_display_name(app)
    if start_message:
        picture = rich_image(start_picture)
        if picture:
            picture += "<br><br>"
        body = picture + format_start_message(
            start_message, message.from_user, app.me)
    else:
        body = default_start_body(
            user_mention,
            bot_mention,
            start_picture,
            format_uptime(time.time() - start_time),
            len(LOADED_MODULES),
        )
    rich_html, fallback_html = rich_screen(
        f"Welcome to {bot_name}" if not start_message else f"{bot_name} · Home",
        body,
        note="Your groups, made easier." if not start_message else None,
        quote="Tap Commands below to explore modules and commands." if not start_message else None,
        footer=f"{bot_name} · /help",
        profile_name=bot_name,
        preserve_profile_name_in_body=not bool(start_message),
    )
    await reply_rich(
        message, rich_html, fallback_html,
        reply_markup=get_main_menu_buttons(),
        small_caps=bool(start_message),
    )


def module_library_screen(prefixes):
    module_count = len(LOADED_MODULES)
    body = (
        rich_image(config.HELP_IMG_URL)
        + f"<p><b>🧩 {module_count} tools ready.</b> Pick a module below for its commands and quick tips.</p>"
        + "<blockquote><b>Quick start</b><br>Choose a module to open its guide.<br>Use Search to find tools by name or task.</blockquote>"
        + f"<p><b>Command prefixes:</b> <code>{help_html(prefixes)}</code></p>"
    )
    return rich_screen(
        f"{bot_display_name(app)} · Commands", body,
        note=f"{module_count} guides · choose a tool to get started.",
        quote="Need a shortcut? Send /help followed by a word, like /help music.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )


def remember_module_search(chat_id, query, results, limit=128):
    """Keep per-chat search navigation bounded for long-lived clone workers."""
    MODULE_SEARCH_RESULTS.pop(chat_id, None)
    MODULE_SEARCH_RESULTS[chat_id] = {"query": query, "modules": results}
    while len(MODULE_SEARCH_RESULTS) > limit:
        MODULE_SEARCH_RESULTS.pop(next(iter(MODULE_SEARCH_RESULTS)))


def module_search_screen(query, results):
    query_html = html.escape(query, quote=False)
    count = len(results)
    result_label = "match" if count == 1 else "matches"
    body = (
        f"<p><b>🔎 {count} {result_label}</b> for <code>{query_html}</code>.</p>"
        + ("<p>Tap a result to open its guide and commands.</p>" if count
           else "<blockquote>No matching tools yet. Try a shorter keyword, such as <code>music</code>, <code>admin</code>, or <code>image</code>.</blockquote>")
    )
    return rich_screen(
        f"{bot_display_name(app)} · Search", body,
        note="Search modules by name or by what you want to do.",
        quote="Try /help followed by a task, for example /help welcome.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )


@app.on_message(filters.command("help", prefixes=config.COMMAND_PREFIXES) & filters.private)
@error
@save
async def help_command(client, message: Message):
    query = parse_help_query(message.command)[:80]
    chat_id = message.chat.id
    if query:
        results = filter_module_names(LOADED_MODULES.keys(), LOADED_MODULES, query)
        remember_module_search(chat_id, query, results)
        rich_html, fallback_html = module_search_screen(query, results)
        if results:
            markup = get_paginated_buttons(modules=results)
        else:
            markup = InlineKeyboardMarkup([[
                help_button("All tools", icon="📂", callback_data="yumeko_help", style="primary")
            ]])
    else:
        MODULE_SEARCH_RESULTS.pop(chat_id, None)
        rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
        markup = get_paginated_buttons()
    await reply_rich(message, rich_html, fallback_html, reply_markup=markup)

@app.on_callback_query(filters.regex(r"^about$"))
@error
async def about_callback(_, clb: CallbackQuery):
    await clb.answer()
    body = (
        "<p><b>Developer:</b> Beast Gohan</p>"
        "<p>For source access, contact the bot admin.</p>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · About", body,
        quote="Thanks for using this bot.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    await edit_rich(
        clb.message, rich_html, fallback_html,
        reply_markup=InlineKeyboardMarkup([
            [colored_button("✉️ Contact admin for source", user_id=config.OWNER_ID, style="success")],
            [colored_button("↩ Back", callback_data="st_back", style="primary")],
        ]),
        disable_web_page_preview=True,
    )

@app.on_callback_query(filters.regex(r"^yumeko_help$"))
async def show_help_menu(client, query: CallbackQuery):
    await query.answer()
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_paginated_buttons(),
    )


@app.on_callback_query(filters.regex(r"^search_help$"))
async def show_module_search_help(client, query: CallbackQuery):
    await query.answer()
    body = (
        "<p>Search commands by name or task.</p>"
        "<p>For example: <code>/help moderation</code>.</p>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · Command search", body,
        note=f"{len(LOADED_MODULES)} tools available.",
        quote="Use /help welcome text for a focused search.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=InlineKeyboardMarkup([[
            help_button("All commands", icon="📝", callback_data="yumeko_help", style="primary")
        ]]),
    )


# Callback query handler for module help
@app.on_callback_query(filters.regex(r"^help_\d+_\d+$"))
async def handle_help_callback(client, query: CallbackQuery):
    parts = (query.data or "").split("_")
    try:
        module_index = int(parts[1])
        current_page = int(parts[2])
        modules = sorted(LOADED_MODULES.keys())
        module_name = modules[module_index]
    except (ValueError, IndexError):
        await query.answer(small_caps("That tool is no longer available. Refresh the help list."), show_alert=True)
        return

    await query.answer()
    help_text = LOADED_MODULES.get(module_name, "No help available for this module.")
    body = f"<blockquote>{help_html(help_text)}</blockquote>"
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · {module_name}", body,
        quote="Use Back to return to the command list.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=InlineKeyboardMarkup([[
            help_button("Back to commands", icon="⬅", callback_data=f"area_{current_page}", style="primary")
        ]]),
    )


# Callback query handler for pagination
@app.on_callback_query(filters.regex(r"^area_\d+$"))
async def handle_pagination_callback(client, query: CallbackQuery):
    try:
        page = int(query.data[5:])
    except (TypeError, ValueError):
        await query.answer(small_caps("That page is unavailable. Refresh the help list."), show_alert=True)
        return

    await query.answer()
    try:
        rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
        search = MODULE_SEARCH_RESULTS.get(query.message.chat.id)
        modules = search["modules"] if search is not None else None
        if search is not None:
            rich_html, fallback_html = module_search_screen(search["query"], modules)
        await edit_rich(
            query.message, rich_html, fallback_html,
            reply_markup=get_paginated_buttons(page, modules=modules),
        )
    except Exception:
        log.exception("Help pagination failed for chat %s", query.message.chat.id)


# Callback query handler for main menu
@app.on_callback_query(filters.regex(r"^st_back$"))
async def handle_home_callback(client, query: CallbackQuery):
    await query.answer()
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    body = (
        rich_image(config.START_IMG_URL)
        + "<p>Your toolkit for a calmer, friendlier group.</p>"
        "<b>Explore</b><ul><li>Keep chats tidy</li>"
        "<li>Welcome members</li><li>Make groups more fun</li></ul>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · Home", body,
        note="Group tools, all in one place.",
        quote="Tap Commands to browse the command list.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_main_menu_buttons(),
    )


@app.on_callback_query(filters.regex(r"^main_menu$"))
async def handle_main_menu_callback(client, query: CallbackQuery):
    await query.answer()
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_paginated_buttons(),
    )

@app.on_message(filters.command(["start" , "help"], prefixes=config.COMMAND_PREFIXES) & filters.group)
async def start_command(client, message: Message):
    body = (
        f"<p>Hi, {html.escape(message.from_user.first_name)} 👋</p>"
        "<p>Open me in private chat for commands and group tools.</p>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · Group help", body,
        quote="Use the button to browse commands.",
        footer=f"{bot_display_name(app)} · /help",
        profile_name=bot_display_name(app),
    )
    button = InlineKeyboardMarkup([[
        help_button(
            "Open private commands",
            icon="🔗",
            url=f"https://t.me/{app.me.username}?start=help",
            style="primary",
        )
    ]])
    await reply_rich(message, rich_html, fallback_html, reply_markup=button)


async def is_database_empty():
    collections = [db.users, db.afk_collection, db.rules_collection, db.announcement_collection]
    for collection in collections:
        if await collection.count_documents({}) > 0:
            return False
    return True

def get_last_backup_file_id():
    if os.path.exists(BACKUP_FILE_JSON):
        with open(BACKUP_FILE_JSON, "r") as f:
            data = json.load(f)
            return data.get("file_id")
    return None

async def restore_from_last_backup():
    file_id = get_last_backup_file_id()
    if not file_id:
        return "No backup file ID found. Please perform a backup first."

    log.info(f"Restoring from backup file with ID: {file_id}")
    file_path = await app.download_media(file_id)
    response = restore_db(file_path)
    os.remove(file_path)
    return response

if __name__ == "__main__":
    load_all_modules()

    try:
        app.start()
        telebot.start(bot_token=config.BOT_TOKEN)
        initialize_services()
        ensure_owner_is_hokage()
        edit_restart_message()
        clear_downloads_folder()
        notify_startup()

        loop = asyncio.get_event_loop()

        async def initialize_async_components():
            await setup_indexes()
            if await is_database_empty():
                log.warning("Database is empty. Attempting to restore from the last backup...")
                # try :
                #     restore_status = await restore_from_last_backup()
                #     log.info(restore_status)
                # except:
                #     pass
            else:
                log.info("Database is not empty. Proceeding with startup.")
            from Nobara.modules.guardian import initialize_guardian
            await initialize_guardian()
            from Nobara.modules.music import start_music_services
            await start_music_services()
            scheduler.start()
            log.info("Async components initialized.")

            bot_details = await app.get_me()
            log.info(f"Bot Configured: Name: {bot_details.first_name}, ID: {bot_details.id}, Username: @{bot_details.username}")

        loop.run_until_complete(initialize_async_components())
        ptb.run_polling(timeout=15, drop_pending_updates=True)
        log.info("Bot started. Press Ctrl+C to stop.")
        idle()
        from Nobara.modules.music import stop_music_services
        loop.run_until_complete(stop_music_services())

    except Exception as e:
        log.exception(e)
