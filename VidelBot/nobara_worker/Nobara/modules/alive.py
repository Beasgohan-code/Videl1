import time
import html
import psutil
from pyrogram import Client, filters
from pyrogram.types import InlineKeyboardMarkup, Message
from config import config
from Nobara import app, start_time, start_time_str
from Nobara.helper.rich_ui import (
    bot_display_name, colored_button, edit_rich, is_valid_button_url, rich_image, rich_screen, small_caps,
)
import richgram as rg
import pyrogram
import telethon
import motor
from telegram import __version__ as ptb_version
import platform


@app.on_message(filters.command("alive", config.COMMAND_PREFIXES))
async def alive_command(client: Client, message: Message):
    current_time = time.time()
    uptime_seconds = int(current_time - start_time)
    uptime_str = time.strftime("%Hh %Mm %Ss", time.gmtime(uptime_seconds))

    cpu_usage = psutil.cpu_percent()
    memory_usage = psutil.virtual_memory().percent

    start_ping = time.time()
    bot_name = bot_display_name(client)
    status_message = await message.reply_text(small_caps(f"⏳ Checking {bot_name} status…"))
    ping = round((time.time() - start_ping) * 1000, 2)

    try:
        from Nobara.modules.music import get_voice_status
        voice = get_voice_status()
        if voice["assistant_ready"]:
            voice_status = "Ready for voice chats"
        elif not voice["session_configured"]:
            voice_status = "Session not configured · /song still works"
        else:
            voice_status = f"Unavailable ({voice['error'] or 'startup pending'})"
    except Exception:
        voice_status = "Status unavailable"

    stats = [
        ("Bot", bot_name),
        ("Uptime", uptime_str),
        ("Version", config.BOT_VERSION),
        ("Music assistant", voice_status),
        ("CPU usage", f"{cpu_usage}%"),
        ("Memory", f"{memory_usage}%"),
        ("Ping", f"{ping} ms"),
        ("Started", start_time_str),
    ]
    safe_stats = [(html.escape(label), html.escape(value)) for label, value in stats]
    rich_table = rg.rich_table(("Metric", "Live status"), safe_stats)
    fallback_table = "<br>".join(
        f"• <b>{label}:</b> <code>{value}</code>" for label, value in safe_stats
    )
    title = f"{bot_name} · System status"
    rich_html, fallback_html = rich_screen(
        title,
        rich_image(config.ALIVE_IMG_URL) + rich_table,
        note="Everything is humming along.",
        quote="Your community tools are ready when you are.",
        footer=f"{bot_name} · /help",
        profile_name=bot_name,
    )
    fallback_html = (
        f"<b>{html.escape(title)}</b><br>"
        f'<a href="{html.escape(config.ALIVE_IMG_URL, quote=True)}">View status image</a><br>'
        "<blockquote>Everything is humming along.</blockquote>"
        f"{fallback_table}<br><blockquote>Your community tools are ready when you are.</blockquote>"
    )

    contact_row = []
    if config.SUPPORT_CHAT_LINK and is_valid_button_url(config.SUPPORT_CHAT_LINK):
        contact_row.append(colored_button("🤝 Support", url=config.SUPPORT_CHAT_LINK, style="primary"))
    contact_row.append(colored_button("⚙️ Versions", callback_data="version_info", style="primary"))
    keyboard_rows = [contact_row]
    if config.OWNER_ID > 0:
        keyboard_rows.append([colored_button("👤 Owner", user_id=config.OWNER_ID, style="success")])
    keyboard = InlineKeyboardMarkup(keyboard_rows)
    await edit_rich(status_message, rich_html, fallback_html, reply_markup=keyboard)


@app.on_callback_query(filters.regex("version_info"))
async def callback_query_handler(client: Client, callback_query):
    if callback_query.data == "version_info":
        pyrogram_version = pyrogram.__version__
        telethon_version = telethon.__version__
        motor_version = motor.version
        python_version = platform.python_version()

        version_info = (
            f"✨ {bot_display_name(client)} {config.BOT_VERSION}\n"
            f"📦 Pyrogram {pyrogram_version}\n"
            f"📦 Telethon {telethon_version}\n"
            f"📦 PTB {ptb_version}\n"
            f"📦 Motor {motor_version}\n"
            f"🧬 Worker build {str(config.UPSTREAM_COMMIT)[:7]}\n"
            f"🐍 Python {python_version}"
        )
        await callback_query.answer(small_caps(version_info), show_alert=True)
