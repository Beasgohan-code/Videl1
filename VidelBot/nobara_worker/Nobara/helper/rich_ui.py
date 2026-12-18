"""Small Rich-message helpers used by the Manager clone worker screens."""
import html
import re
import unicodedata

import richgram as rg
from pyrogram.enums import ButtonStyle, ParseMode
from pyrogram.types import InputRichMessage, InlineKeyboardButton


_SMALL_CAPS = str.maketrans({
    **dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ")),
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ")),
})
_HTML_PARTS = re.compile(r"(<[^>]+>)")
_HTML_ENTITY_OR_LETTER = re.compile(r"&(?:#[0-9]+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]+);|[A-Za-z]")
HELP_CATEGORIES = {
    "all": "All modules",
    "moderation": "Management",
    "group": "Group tools",
    "entertainment": "Fun & anime",
    "media": "Media",
    "utilities": "Utilities",
    "other": "Other",
}
_CATEGORY_MODULES = {
    "moderation": {
        "admin", "announcement", "antichannel", "antiflood", "approve", "bans",
        "blacklist", "cleaner", "cust_filters", "guardian", "joinreq", "lock",
        "log_channel", "massaction", "nightmode", "warn", "welcome",
    },
    "group": {"afk", "chatbot", "ids", "imposter", "karma", "mics", "tagall"},
    "entertainment": {
        "anime", "anime_schedule", "ask", "cosplay", "couple", "extras", "fun",
        "games", "news", "pokedex", "quotes", "sports", "wish",
    },
    "media": {
        "fonts", "img", "logo", "quotly", "reverse", "social_media_downloader",
        "sticker", "tgm_tgt", "upscale", "writetool",
    },
    "utilities": {"alive", "paste", "sgen", "tiny", "translate", "tts", "ud"},
}


_MODULE_NAME_ALIASES = {
    "approval": "approve",
    "ban": "bans",
    "font": "fonts",
    "id": "ids",
    "image": "img",
    "locks": "lock",
    "downloader": "social_media_downloader",
    "uploader": "tgm_tgt",
    "translation": "translate",
    "urban_dictionary": "ud",
    "session": "sgen",
    "massactions": "massaction",
    "filters": "cust_filters",
    "greetings": "welcome",
    "join_request": "joinreq",
    "reverse_search": "reverse",
    "stickers": "sticker",
    "tag_all": "tagall",
    "write": "writetool",
}


def _module_key(name):
    normalized = unicodedata.normalize("NFKC", str(name)).casefold()
    key = re.sub(r"[^\w]+", "_", normalized, flags=re.UNICODE).strip("_")
    return _MODULE_NAME_ALIASES.get(key, key)


def filter_modules_by_category(module_names, category):
    """Return a stable module subset for one of the help-library categories."""
    names = sorted(set(module_names))
    if category == "all":
        return names
    if category == "other":
        categorized = set().union(*_CATEGORY_MODULES.values())
        return [name for name in names if _module_key(name) not in categorized]
    selected = _CATEGORY_MODULES.get(category)
    if selected is None:
        return []
    return [name for name in names if _module_key(name) in selected]


def small_caps(text):
    """Convert visible Latin copy to Unicode small caps without altering punctuation."""
    return str(text).translate(_SMALL_CAPS)


def bot_display_name(client, fallback="Bot"):
    """Return this clone's Telegram display name for branded UI screens."""
    me = getattr(client, "me", None)
    return (
        getattr(me, "first_name", None)
        or getattr(me, "username", None)
        or fallback
    )


def small_caps_markup(markup):
    """Style HTML text nodes while preserving tags, attributes, entities, and code spans."""
    parts = _HTML_PARTS.split(str(markup or ""))
    in_code = False
    rendered = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            rendered.append(part)
            tag = re.match(r"</?\s*(code|pre)\b", part, flags=re.I)
            if tag:
                if part.startswith("</"):
                    in_code = False
                elif not part.rstrip().endswith("/>"):
                    in_code = True
        elif in_code:
            rendered.append(part)
        else:
            rendered.append(_HTML_ENTITY_OR_LETTER.sub(
                lambda match: match.group(0) if match.group(0).startswith("&") else match.group(0).translate(_SMALL_CAPS),
                part,
            ))
    return "".join(rendered)


def colored_button(text, *, callback_data=None, url=None, user_id=None, style="primary"):
    """Build a colored clone-worker button with a small-caps label."""
    styles = {
        "default": ButtonStyle.PRIMARY,
        "primary": ButtonStyle.PRIMARY,
        "success": ButtonStyle.SUCCESS,
        "danger": ButtonStyle.DANGER,
    }
    text = small_caps(text)
    kwargs = {"callback_data": callback_data, "url": url, "user_id": user_id}
    kwargs = {key: value for key, value in kwargs.items() if value is not None}
    try:
        return InlineKeyboardButton(text, style=styles.get(style, ButtonStyle.PRIMARY), **kwargs)
    except (TypeError, ValueError):
        return InlineKeyboardButton(text, **kwargs)


def parse_help_query(command_parts):
    """Read `/help term` while keeping the existing `/start help` deep link intact."""
    parts = list(command_parts or [])
    if not parts:
        return ""
    command = str(parts[0]).lstrip("/").split("@", 1)[0].casefold()
    arguments = parts[1:]
    if command == "start" and [str(arg).casefold() for arg in arguments] == ["help"]:
        return ""
    return " ".join(str(argument) for argument in arguments).strip()


def filter_module_names(module_names, help_by_name, query):
    """Find modules by name/help text, normalizing stylized Unicode and punctuation."""
    def normalize(value):
        compatible = unicodedata.normalize("NFKC", str(value or "")).casefold()
        return " ".join(re.sub(r"[^\w]+", " ", compatible, flags=re.UNICODE).split())

    terms = normalize(query).split()
    if not terms:
        return sorted(module_names)
    matches = []
    for name in sorted(module_names):
        searchable = normalize(f"{name} {help_by_name.get(name, '')}")
        if all(term in searchable for term in terms):
            matches.append(name)
    return matches


def rich_image(url):
    """Build an inline Rich image from a configured URL."""
    return rg.rich_img(html.escape(str(url or ""), quote=True)) if url else ""


def help_html(text):
    """Convert the lightweight Markdown used in module help strings to safe HTML."""
    value = html.escape(str(text or ""), quote=False)
    value = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", value, flags=re.S)
    value = re.sub(r"`(.+?)`", r"<code>\1</code>", value, flags=re.S)
    value = re.sub(r"\[(.+?)\]\((https?://[^\s)]+)\)", r'<a href="\2">\1</a>', value)
    return value.replace("\n", "<br>")


def _classic_body(body):
    """Map the structural tags used in these screens to Telegram-safe HTML."""
    value = re.sub(
        r'<img\s+src="([^"]+)"\s*/?>',
        lambda match: f'<a href="{html.escape(html.unescape(match.group(1)), quote=True)}">View image</a>',
        body,
        flags=re.I,
    )
    value = re.sub(r"</?p>", "<br>", value, flags=re.I)
    value = re.sub(r"<ul\s*>", "", value, flags=re.I)
    value = re.sub(r"</ul>", "<br>", value, flags=re.I)
    value = re.sub(r"<li\s*>", "• ", value, flags=re.I)
    value = re.sub(r"</li>", "<br>", value, flags=re.I)
    value = re.sub(r"<table[^>]*>", "", value, flags=re.I)
    value = re.sub(r"</table>", "", value, flags=re.I)
    value = re.sub(r"</?(?:tr|th|td)[^>]*>", " · ", value, flags=re.I)
    return value


def rich_screen(title, body, *, note=None, quote=None):
    """Compose a concise rich screen and an HTML-only fallback for older clients."""
    rich_parts = [rg.rich_heading(html.escape(title, quote=False), level=1)]
    classic_parts = [f"<b>{html.escape(title)}</b>"]
    if note:
        rich_parts.append(rg.rich_note(html.escape(note)))
        classic_parts.append(f"<blockquote>{html.escape(note)}</blockquote>")
    if body:
        rich_parts.append(body)
        classic_parts.append(_classic_body(body))
    if quote:
        rich_parts.append(rg.rich_pull_quote(html.escape(quote)))
        classic_parts.append(f"<blockquote>{html.escape(quote)}</blockquote>")
    return "\n".join(rich_parts), "\n".join(classic_parts)


async def reply_rich(message, rich_html, fallback_html, *, reply_markup=None, **kwargs):
    rich_html = small_caps_markup(rich_html)
    fallback_html = small_caps_markup(fallback_html)
    try:
        return await message.reply_text(
            rich_text=InputRichMessage(html=rich_html),
            reply_markup=reply_markup,
            **kwargs,
        )
    except Exception:
        return await message.reply_text(
            fallback_html,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            **kwargs,
        )


async def edit_rich(message, rich_html, fallback_html, *, reply_markup=None, **kwargs):
    rich_html = small_caps_markup(rich_html)
    fallback_html = small_caps_markup(fallback_html)
    try:
        return await message.edit_text(
            rich_text=InputRichMessage(html=rich_html),
            reply_markup=reply_markup,
            **kwargs,
        )
    except Exception:
        return await message.edit_text(
            fallback_html,
            parse_mode=ParseMode.HTML,
            reply_markup=reply_markup,
            **kwargs,
        )
