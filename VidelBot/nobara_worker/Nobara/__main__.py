import os
import importlib
import asyncio
import json
import html
from pyrogram import idle, filters , Client
from pyrogram.types import InlineKeyboardMarkup, CallbackQuery, Message
from Nobara.helper.rich_ui import (
    HELP_CATEGORIES, bot_display_name, colored_button, edit_rich,
    filter_module_names, filter_modules_by_category, help_html, parse_help_query,
    reply_rich, rich_image, rich_screen, small_caps,
)
from Nobara import app, log, telebot, BACKUP_FILE_JSON, ptb, scheduler
from config import config
from Nobara.helper.on_start import edit_restart_message, clear_downloads_folder, notify_startup
from Nobara.admin.roleassign import ensure_owner_is_hokage
from Nobara.helper.state import initialize_services
from Nobara.database import setup_indexes, db
from Nobara.admin.backup import restore_db
from asyncio import sleep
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
            # Music functionality remains intentionally disabled in Videl clones.
            if folder_name == "modules" and filename == "music.py":
                continue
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

# Module library paging and search navigation.
def get_paginated_buttons(page=1, items_per_page=15, modules=None, category="all"):
    all_modules = sorted(LOADED_MODULES.keys())
    module_indexes = {name: index for index, name in enumerate(all_modules)}
    visible_modules = all_modules if modules is None else list(modules)
    items_per_page = max(1, int(items_per_page))
    total_pages = max(1, (len(visible_modules) + items_per_page - 1) // items_per_page)
    page = max(1, min(int(page), total_pages))

    start_idx = (page - 1) * items_per_page
    current_modules = visible_modules[start_idx:start_idx + items_per_page]
    buttons = [
        colored_button(
            name.replace("_", " ").title(),
            callback_data=f"help_{module_indexes[name]}_{page}",
            style="primary",
        )
        for name in current_modules
    ]
    button_rows = [buttons[i:i + 3] for i in range(0, len(buttons), 3)]
    category_buttons = [
        colored_button(
            label,
            callback_data=f"help_category_{key}",
            style="success" if key == category else "primary",
        )
        for key, label in HELP_CATEGORIES.items()
        if key == "all" or filter_modules_by_category(all_modules, key)
    ]
    button_rows.extend(
        category_buttons[index:index + 3]
        for index in range(0, len(category_buttons), 3)
    )

    if total_pages > 1:
        if page == 1:
            button_rows.append([
                colored_button("➡️ Next", callback_data=f"area_{page + 1}", style="success")
            ])
        elif page == total_pages:
            button_rows.append([
                colored_button("⬅️ Back", callback_data=f"area_{page - 1}", style="primary")
            ])
        else:
            button_rows.append([
                colored_button("⬅️ Back", callback_data=f"area_{page - 1}", style="primary"),
                colored_button("➡️ Next", callback_data=f"area_{page + 1}", style="success"),
            ])

    button_rows.append([
        colored_button("🔎 Search modules", callback_data="search_help", style="primary"),
        colored_button("✖ Close", callback_data="delete", style="danger"),
    ])
    return InlineKeyboardMarkup(button_rows)

# Helper to generate the main menu buttons
def get_main_menu_buttons():
    buttons = [
        [
            colored_button(
                "➕ ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ", url=f"https://t.me/{app.me.username}?startgroup=true", style="success"
            )
        ],
        [
            colored_button("🤝 Sᴜᴘᴘᴏʀᴛ", url=config.SUPPORT_CHAT_LINK, style="primary"),
            colored_button("👤 ᴏᴡɴᴇʀ", user_id=config.OWNER_ID, style="primary")
        ],
        [
            colored_button("🆘 ʜᴇʟᴘ 🆘", callback_data="yumeko_help", style="success"),
            colored_button("ℹ️ About", callback_data="about", style="primary")
        ]
    ]
    return InlineKeyboardMarkup(buttons)

@app.on_message(filters.command("start" , config.COMMAND_PREFIXES) & filters.private)
@error
@save
async def start_cmd(_, message : Message):

    # Check for parameters passed with the start command
    if len(message.command) > 1 and message.command[1] == "help":
        await help_command(Client, message)
        return

    greeting = small_caps(f"Hie {message.from_user.first_name} <3")
    x = await message.reply_text(f"`{greeting}`")
    await sleep(0.3)
    await x.edit_text("🐾")
    await sleep(0.8)
    await x.edit_text("❄️")
    await sleep(0.8)
    await x.edit_text("🕊️")
    await sleep(0.8)
    await x.delete()

    # Do not send a hard-coded Telegram file_id here: file IDs are scoped to the
    # bot that obtained them, so this fails with MEDIA_EMPTY on Manager clones.
    user_mention = message.from_user.mention(style="html")
    bot_mention = app.me.mention(style="html")
    body = (
        rich_image(config.START_IMG_URL)
        + f"<p><b>Hey, {user_mention} 🧸</b></p>"
        f"<p>I'm {bot_mention}, your versatile group management assistant.</p>"
        "<b>What I can do</b>"
        "<ul><li>Seamless group management</li><li>Powerful moderation tools</li>"
        "<li>Fun and engaging features</li></ul>"
    )
    rich_html, fallback_html = rich_screen(
        f"Welcome to {bot_display_name(app)}", body,
        note="Your groups, made easier.",
        quote="Tap Help to explore modules and commands.",
    )
    await reply_rich(
        message, rich_html, fallback_html,
        reply_markup=get_main_menu_buttons(),
    )


def module_library_screen(prefixes):
    body = (
        rich_image(config.HELP_IMG_URL)
        + "<p>Choose a module below to see its guide and available commands.</p>"
        "<p>Filter modules by category or search by keyword.</p>"
        f"<p><b>Available prefixes:</b> <code>{help_html(prefixes)}</code></p>"
    )
    return rich_screen(
        f"{bot_display_name(app)} · Module Library", body,
        note="Browse the tools available to your clone.",
        quote="Try /help with a search term to filter the module list.",
    )


def remember_module_search(chat_id, query, results, limit=128, *, category=None):
    """Keep per-chat search/category navigation bounded for long-lived workers."""
    MODULE_SEARCH_RESULTS.pop(chat_id, None)
    MODULE_SEARCH_RESULTS[chat_id] = {
        "query": query,
        "modules": results,
        "category": category,
    }
    while len(MODULE_SEARCH_RESULTS) > limit:
        MODULE_SEARCH_RESULTS.pop(next(iter(MODULE_SEARCH_RESULTS)))


def module_search_screen(query, results):
    query_html = html.escape(query, quote=False)
    body = (
        f"<p>Results for <code>{query_html}</code></p>"
        "<p>Tap a result to open its module guide.</p>"
    )
    return rich_screen(
        f"{bot_display_name(app)} · Search results", body,
        note=f"{len(results)} matching modules found.",
        quote="Search looks through module names and help descriptions.",
    )


def module_category_screen(category, modules):
    label = HELP_CATEGORIES.get(category, "Other")
    body = (
        f"<p>Browsing the <b>{html.escape(label)}</b> category.</p>"
        "<p>Tap a module to open its guide, or choose another category below.</p>"
    )
    return rich_screen(
        f"{bot_display_name(app)} · {label}", body,
        note=f"{len(modules)} modules in this category.",
        quote="Search by keyword or switch categories any time.",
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
                colored_button("↩ All modules", callback_data="yumeko_help", style="primary")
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
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_paginated_buttons(),
    )


@app.on_callback_query(filters.regex(r"^search_help$"))
async def show_module_search_help(client, query: CallbackQuery):
    body = (
        "<p>Search module names and descriptions from any private chat.</p>"
        "<p>Try <code>/help moderation</code> or <code>/help welcome text</code>.</p>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · Find a module", body,
        note=f"Search across {len(LOADED_MODULES)} available modules.",
        quote="Use multiple words to narrow the results.",
    )
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=InlineKeyboardMarkup([[
            colored_button("↩ Module library", callback_data="yumeko_help", style="primary")
        ]]),
    )


# Callback query handler for module help
@app.on_callback_query(filters.regex(r"^help_\d+_\d+$"))
async def handle_help_callback(client, query: CallbackQuery):
    data = query.data
    try:
        parts = data.split("_")
        module_index = int(parts[1])
        current_page = int(parts[2])
        modules = sorted(LOADED_MODULES.keys())
        module_name = modules[module_index]
        help_text = LOADED_MODULES.get(module_name, "No help available for this module.")
        body = f"<blockquote>{help_html(help_text)}</blockquote>"
        rich_html, fallback_html = rich_screen(
            f"{bot_display_name(app)} · {module_name}", body,
            quote="Use Back to return to the module library.",
        )
        await edit_rich(
            query.message, rich_html, fallback_html,
            reply_markup=InlineKeyboardMarkup([[
                colored_button("↩ Back to modules", callback_data=f"area_{current_page}", style="primary")
            ]]),
        )
    except (ValueError, IndexError):
        await query.answer(small_caps("Invalid module selected. Please try again."))


# Callback query handler for pagination
@app.on_callback_query(filters.regex(r"^help_category_[a-z_]+$"))
async def handle_help_category_callback(client, query: CallbackQuery):
    category = query.data.removeprefix("help_category_")
    if category not in HELP_CATEGORIES:
        await query.answer(small_caps("Unknown help category."), show_alert=True)
        return
    modules = filter_modules_by_category(LOADED_MODULES.keys(), category)
    remember_module_search(
        query.message.chat.id,
        "" if category == "all" else None,
        modules,
        category=category,
    )
    if category == "all":
        rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
    else:
        rich_html, fallback_html = module_category_screen(category, modules)
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_paginated_buttons(modules=modules, category=category),
    )
    await query.answer()


@app.on_callback_query(filters.regex(r"^area_\d+$"))
async def handle_pagination_callback(client, query: CallbackQuery):
    try:
        page = int(query.data[5:])
        rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
        search = MODULE_SEARCH_RESULTS.get(query.message.chat.id)
        modules = search["modules"] if search is not None else None
        category = (search.get("category") or "all") if search is not None else "all"
        if search is not None:
            if category and category != "all":
                rich_html, fallback_html = module_category_screen(category, modules)
            elif search.get("query"):
                rich_html, fallback_html = module_search_screen(search["query"], modules)
        await edit_rich(
            query.message, rich_html, fallback_html,
            reply_markup=get_paginated_buttons(page, modules=modules, category=category),
        )
    except Exception:
        await query.answer(small_caps("Error occurred while navigating pages. Please try again."))


# Callback query handler for main menu
@app.on_callback_query(filters.regex(r"^st_back$"))
async def handle_manager_home_callback(client, query: CallbackQuery):
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    body = (
        rich_image(config.START_IMG_URL)
        + "<p>Your versatile group management assistant.</p>"
        "<b>What I can do</b><ul><li>Group management</li>"
        "<li>Moderation tools</li><li>Fun and engaging features</li></ul>"
    )
    rich_html, fallback_html = rich_screen(
        f"Welcome to {bot_display_name(app)}", body,
        note="Your groups, made easier.",
        quote="Tap Help to explore modules and commands.",
    )
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_main_menu_buttons(),
    )


@app.on_callback_query(filters.regex(r"^main_menu$"))
async def handle_main_menu_callback(client, query: CallbackQuery):
    MODULE_SEARCH_RESULTS.pop(query.message.chat.id, None)
    rich_html, fallback_html = module_library_screen(" ".join(config.COMMAND_PREFIXES))
    await edit_rich(
        query.message, rich_html, fallback_html,
        reply_markup=get_paginated_buttons(),
    )

@app.on_message(filters.command(["start" , "help"], prefixes=config.COMMAND_PREFIXES) & filters.group)
async def start_command(client, message: Message):
    body = (
        f"<p>Hello, {html.escape(message.from_user.first_name)} 👋</p>"
        f"<p>Explore {html.escape(bot_display_name(app))}'s group tools and commands in private chat.</p>"
    )
    rich_html, fallback_html = rich_screen(
        f"{bot_display_name(app)} · Group help", body,
        quote="Open the private menu to browse the module library.",
    )
    button = InlineKeyboardMarkup([[
        colored_button(
            f"↗ Open {bot_display_name(app)} in PM",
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
            scheduler.start()
            log.info("Async components initialized.")

            bot_details = await app.get_me()
            log.info(f"Bot Configured: Name: {bot_details.first_name}, ID: {bot_details.id}, Username: @{bot_details.username}")

        loop.run_until_complete(initialize_async_components())
        ptb.run_polling(timeout=15, drop_pending_updates=True)
        log.info("Bot started. Press Ctrl+C to stop.")
        idle()

    except Exception as e:
        log.exception(e)
