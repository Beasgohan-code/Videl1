"""Small Rich-message helpers used by Videl clone worker screens."""
from contextvars import ContextVar
import functools
import html
import inspect
import json
import logging
import re
import unicodedata
from pathlib import Path
from urllib.parse import urlsplit

import richgram as rg
from pyrogram import Client
from pyrogram.enums import ButtonStyle, ParseMode
from pyrogram.types import InputRichMessage, InlineKeyboardButton, InlineKeyboardMarkup


_SMALL_CAPS = str.maketrans({
    **dict(zip("abcdefghijklmnopqrstuvwxyz", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ")),
    **dict(zip("ABCDEFGHIJKLMNOPQRSTUVWXYZ", "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ")),
})
_HTML_PARTS = re.compile(r"(<[^>]+>)")
_HTML_ENTITY_OR_LETTER = re.compile(r"&(?:#[0-9]+|#x[0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]+);|[A-Za-z]")
_PREMIUM_EMOJI_FALLBACKS = {
    "✨": "5325547803936572038",
    "🔎": "5874960879434338403",
    "🛡": "5251203410396458957",
    "ℹ": "5334544901428229844",
    "⚙": "5877260593903177342",
    "✅": "5084979757905347540",
    "➕": "5877219383691972108",
    "👤": "5771887475421090729",
    "➡": "5877468380125990242",
    "⬅": "5875082500023258804",
}


def _load_premium_emoji_ids():
    """Use the supplied emoji catalog, falling back to core UI icons if absent."""
    ids = {}
    catalog = Path(__file__).resolve().parents[3] / "core" / "premium_emoji_ids.json"
    try:
        records = json.loads(catalog.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return dict(_PREMIUM_EMOJI_FALLBACKS)

    source_priority = {
        "user_news_list": 0,
        "user_telegram_android_list": 1,
        "user_telegram_ios_list": 2,
        "news_emoji": 3,
        "fiona_registry": 4,
        "fiona_custom_pack": 5,
        "fiona_rijif": 6,
        "fiona_summon": 7,
        "fiona_nyxa": 8,
    }
    records.sort(key=lambda row: source_priority.get(row.get("source"), 99))
    for record in records:
        glyph = record.get("emoji")
        emoji_id = record.get("id")
        if (isinstance(glyph, str) and glyph and isinstance(emoji_id, str)
                and emoji_id.isascii() and emoji_id.isdigit()
                and 0 < int(emoji_id) < 2**63):
            ids.setdefault(glyph.replace("\ufe0f", ""), emoji_id)
    for glyph, emoji_id in _PREMIUM_EMOJI_FALLBACKS.items():
        ids.setdefault(glyph.replace("\ufe0f", ""), emoji_id)
    return ids


_PREMIUM_EMOJI_IDS = _load_premium_emoji_ids()
_PREMIUM_EMOJI_BY_ID = {value: key for key, value in _PREMIUM_EMOJI_IDS.items()}
_PREMIUM_BUTTON_RULES = (
    (("delete", "remove", "clear", "cancel", "close"), "🗑"),
    (("back", "previous", "return"), "⬅"),
    (("next", "continue", "forward"), "➡"),
    (("help", "guide", "command"), "❓"),
    (("search", "find"), "🔎"),
    (("support", "contact", "message"), "💬"),
    (("owner", "profile", "user"), "👤"),
    (("setting", "configure", "option"), "⚙"),
    (("approve", "confirm", "enable", "start", "yes"), "✅"),
    (("disable", "stop", "no"), "⛔"),
    (("ban", "moderation", "security", "guardian"), "🛡"),
    (("stat", "usage", "analytics", "count"), "📊"),
    (("add", "create", "new", "invite"), "➕"),
    (("file", "document", "copy"), "📄"),
    (("link", "website", "url"), "🔗"),
    (("download", "get"), "⬇"),
    (("upload", "send"), "📤"),
    (("list", "folder", "module"), "🗂"),
    (("refresh", "reset", "reload", "change", "update"), "🔁"),
    (("warn", "warning"), "⚠"),
    (("info", "about", "version"), "ℹ"),
)
_PREMIUM_BUTTON_ICON_ALTERNATES = {
    "🗑": ("❌", "🧹", "🚫", "❎"),
    "⬅": ("↩", "◀", "⏮", "↖"),
    "➡": ("↪", "▶", "⏭", "↗"),
    "❓": ("ℹ", "💡", "📝", "📌"),
    "🔎": ("🔍", "🧭", "👁", "🎯"),
    "💬": ("✉", "📞", "🗣", "📨"),
    "👤": ("👑", "👥", "🪪", "🤖"),
    "⚙": ("🔧", "🛠", "🎛", "🔩"),
    "✅": ("✔", "🟢", "👍", "🏁"),
    "⛔": ("🚫", "🔴", "🔕", "⏹"),
    "🛡": ("🔒", "🔑", "🚨", "⚠"),
    "📊": ("📈", "📉", "📋", "🧮"),
    "➕": ("🆕", "🎁", "📥", "🔼"),
    "📄": ("📁", "📂", "📋", "📰"),
    "🔗": ("🌐", "📡", "🔌", "↗"),
    "⬇": ("📥", "📦", "💾", "🔽"),
    "📤": ("⬆", "📨", "📦", "🔼"),
    "🗂": ("📚", "📋", "📑", "🗃"),
    "🔁": ("🔄", "🔀", "♻", "🔂"),
    "⚠": ("🚨", "❗", "‼", "🛡"),
    "ℹ": ("💡", "📌", "🔎", "❓"),
    "🔴": ("⛔", "🚫", "🔕", "🛑"),
    "🟢": ("✅", "✔", "👍", "🆗"),
}
_PREMIUM_BUTTON_LOG = logging.getLogger("Nobara.premium_buttons")


def _emoji_pattern(glyph):
    parts = []
    for char in glyph:
        if char == "\ufe0f":
            continue
        parts.append(re.escape(char))
        if ord(char) >= 0x2000 and char != "\u200d":
            parts.append(r"\ufe0f?")
    return "".join(parts)


_PREMIUM_EMOJI_PATTERN = re.compile("|".join(
    _emoji_pattern(glyph)
    for glyph in sorted(_PREMIUM_EMOJI_IDS, key=len, reverse=True)
))
_UNSUPPORTED_PREMIUM_BOTS = set()
_ACTIVE_PREMIUM_BOT = ContextVar("nobara_premium_emoji_bot", default=None)
_PREMIUM_PARSE_PATCHED = False


def small_caps(text):
    """Normalize decorative Unicode, then render Latin labels in consistent small caps."""
    return unicodedata.normalize("NFKC", str(text)).translate(_SMALL_CAPS)


def bot_display_name(client=None, fallback="Videl Manager"):
    """Use this clone's Telegram profile name, with safe fallbacks before bot info loads."""
    me = getattr(client, "me", None)
    name = " ".join(
        str(getattr(me, field, "") or "").strip()
        for field in ("first_name", "last_name")
        if str(getattr(me, field, "") or "").strip()
    )
    if not name:
        name = str(getattr(me, "username", "") or "").strip().lstrip("@")
    if not name:
        name = str(fallback or "Videl Manager").strip()
    return name[:64] or "Videl Manager"


def _hide_upstream_brand(markup, *, preserve=None):
    """Hide upstream references while retaining the clone's trusted profile name."""
    value = str(markup or "")
    protected = []
    profile_name = str(preserve or "").strip()
    if profile_name:
        def protect(match):
            marker = f"\x00CLONE_PROFILE_{len(protected)}\x00"
            protected.append((marker, match.group(0)))
            return marker

        value = re.sub(re.escape(profile_name), protect, value, flags=re.I)
    parts = _HTML_PARTS.split(value)
    rendered = "".join(
        part if part.startswith("<") and part.endswith(">")
        else re.sub(r"(?i)\bnobara\b", "Videl Manager", part)
        for part in parts
    )
    for marker, name in protected:
        rendered = rendered.replace(marker, name)
    return rendered


def format_start_message(template, user, bot):
    """Expand supported owner-authored /start placeholders as safe Telegram HTML."""
    mention_bot = getattr(bot, "mention", None)
    bot_mention = mention_bot(style="html") if callable(mention_bot) else html.escape(
        " ".join(
            str(getattr(bot, field, "") or "").strip()
            for field in ("first_name", "last_name")
            if str(getattr(bot, field, "") or "").strip()
        ) or str(getattr(bot, "username", "") or "this bot")
    )
    values = {
        "mention": user.mention(style="html"),
        "first": html.escape(getattr(user, "first_name", "") or ""),
        "last": html.escape(getattr(user, "last_name", "") or ""),
        "id": str(getattr(user, "id", "")),
        "username": html.escape(getattr(user, "username", "") or ""),
        "bot_mention": bot_mention,
    }
    rendered = re.sub(
        r"\{([A-Za-z_][A-Za-z0-9_]*)\}",
        lambda match: values.get(match.group(1), match.group(0)),
        str(template or ""),
    )
    return _hide_upstream_brand(rendered)


def premium_emoji_markup(markup):
    """Add verified Telegram custom-emoji entities in HTML text, preserving glyph fallbacks."""
    parts = _HTML_PARTS.split(str(markup or ""))
    in_code = False
    in_custom_emoji = False
    rendered = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            rendered.append(part)
            match = re.match(r"</?\s*(code|pre|tg-emoji)\b", part, flags=re.I)
            if match:
                tag = match.group(1).casefold()
                if part.startswith("</"):
                    if tag in {"code", "pre"}:
                        in_code = False
                    else:
                        in_custom_emoji = False
                elif not part.rstrip().endswith("/>"):
                    if tag in {"code", "pre"}:
                        in_code = True
                    else:
                        in_custom_emoji = True
        elif in_code or in_custom_emoji:
            rendered.append(part)
        else:
            rendered.append(_PREMIUM_EMOJI_PATTERN.sub(
                lambda item: (
                    f'<tg-emoji emoji-id="{_PREMIUM_EMOJI_IDS[item.group().replace(chr(0xFE0F), "")]}">'
                    f"{item.group()}</tg-emoji>"
                ),
                part,
            ))
    return "".join(rendered)


def _message_bot_id(message):
    client = getattr(message, "_client", None)
    return getattr(getattr(client, "me", None), "id", None)


def _keyboard_has_premium_icons(markup):
    return any(
        getattr(button, "icon_custom_emoji_id", None)
        for row in getattr(markup, "inline_keyboard", ()) or ()
        for button in row
    )


def _custom_emoji_rejected(error):
    value = str(error).casefold()
    mentions_icon = any(term in value for term in (
        "custom emoji", "custom_emoji", "emoji id", "emoji-id", "tg-emoji",
        "button icon", "button_icon", "icon_custom_emoji",
    ))
    rejected = any(term in value for term in (
        "invalid", "unsupported", "not supported", "not allowed", "forbidden",
        "not available", "can't parse", "cannot parse", "parse entities",
    ))
    return mentions_icon and rejected


def _rich_message_rejected(error):
    value = str(error).casefold()
    mentions_rich = any(term in value for term in (
        "rich message", "rich_message", "rich text", "rich_text", "inputrichmessage",
    ))
    rejected = any(term in value for term in (
        "invalid", "unsupported", "not supported", "not allowed", "forbidden",
        "not available", "can't parse", "cannot parse", "unknown field",
    ))
    return mentions_rich and rejected


def rich_command_markup(text):
    """Give safe, unformatted multi-line command output a Rich heading/table/list layout.

    The source message remains untouched and is retained as a transport fallback. Messages
    containing Markdown/HTML, links, or code are deliberately left to their existing renderer.
    """
    if not isinstance(text, str) or "\n" not in text or len(text) > 3500:
        return None
    if any(token in text for token in ("*", "_", "`", "[", "]", "<", ">", "://")):
        return None
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if line]
    if len(lines) < 2 or len(lines) > 40:
        return None

    def safe(value):
        return html.escape(value, quote=False)

    parts = []
    structured = [re.match(r"^([^:]{1,64}):\s*(.+)$", line) for line in lines]
    if len(lines) >= 3 and structured[0] is None and all(structured[1:]):
        rows = [(safe(match.group(1)), safe(match.group(2))) for match in structured[1:]]
        return "\n".join((rg.rich_heading(safe(lines[0]), level=2),
                           rg.rich_table(("Field", "Value"), rows)))
    if all(structured):
        rows = [(safe(match.group(1)), safe(match.group(2))) for match in structured]
        parts.append(rg.rich_table(("Field", "Value"), rows))
        return "\n".join(parts)

    first = lines[0]
    parts.append(rg.rich_heading(safe(first), level=2))
    body = lines[1:]
    if body and all(re.match(r"^(?:[-•])\s+", line) for line in body):
        items = []
        for line in body:
            item = re.sub(r"^(?:[-•])\s+", "", line)
            items.append(f"<li>{safe(item)}</li>")
        parts.append(f"<ul>{''.join(items)}</ul>")
    else:
        body_fields = [re.match(r"^([^:]{1,64}):\s*(.+)$", line) for line in body]
        if len(body) >= 2 and all(body_fields):
            rows = [(safe(match.group(1)), safe(match.group(2))) for match in body_fields]
            parts.append(rg.rich_table(("Field", "Value"), rows))
        else:
            parts.extend(f"<p>{safe(line)}</p>" for line in body)
    return "\n".join(parts)


def small_caps_markup(markup):
    """Small-cap headings and labels; keep prose, quotes, entities, and code readable."""
    parts = _HTML_PARTS.split(str(markup or ""))
    stack = []
    rendered = []
    for part in parts:
        if part.startswith("<") and part.endswith(">"):
            rendered.append(part)
            match = re.match(r"</?\s*([a-z][a-z0-9]*)\b", part, flags=re.I)
            if not match:
                continue
            tag = match.group(1).casefold()
            if part.startswith("</"):
                if tag in stack:
                    while stack:
                        popped = stack.pop()
                        if popped == tag:
                            break
            elif not part.rstrip().endswith("/>"):
                stack.append(tag)
        elif any(tag in {"code", "pre", "tg-emoji"} for tag in stack):
            rendered.append(part)
        else:
            normalized = unicodedata.normalize("NFKC", part)
            if any(tag in {"h1", "h2", "h3", "h4", "h5", "h6", "b", "strong", "th"} for tag in stack):
                normalized = _HTML_ENTITY_OR_LETTER.sub(
                    lambda match: match.group(0) if match.group(0).startswith("&") else match.group(0).translate(_SMALL_CAPS),
                    normalized,
                )
            rendered.append(normalized)
    return "".join(rendered)


def note_html(label, body=None):
    """Format a compact status/help note with a small-caps label and readable copy."""
    parts = [f"<b>{html.escape(str(label or ''), quote=False)}</b>"]
    if body:
        parts.append(html.escape(str(body), quote=False))
    return small_caps_markup(f"<blockquote>{'<br>'.join(parts)}</blockquote>")


def _html_parse_mode(message):
    """Use the parse-mode spelling expected by Pyrogram or python-telegram-bot."""
    return ParseMode.HTML if getattr(message, "_client", None) is not None else "HTML"


async def reply_note(message, label, body=None, **kwargs):
    """Send a short HTML-quoted UI note without changing its plain-language body."""
    kwargs.setdefault("parse_mode", _html_parse_mode(message))
    return await message.reply_text(note_html(label, body), **kwargs)


async def edit_note(message, label, body=None, **kwargs):
    """Edit a message with the same compact status-note style."""
    kwargs.setdefault("parse_mode", _html_parse_mode(message))
    return await message.edit_text(note_html(label, body), **kwargs)


def _button_premium_icon(text):
    leading = len(text) - len(text.lstrip())
    match = _PREMIUM_EMOJI_PATTERN.match(text[leading:])
    if not match:
        return None, text
    glyph = match.group()
    emoji_id = _PREMIUM_EMOJI_IDS.get(glyph.replace("\ufe0f", ""))
    label = text[:leading] + text[leading + len(glyph):]
    label = label.lstrip()
    return (emoji_id, label) if emoji_id and label else (None, text)


def is_valid_button_url(value):
    """Return whether a URL is syntactically safe for Telegram inline buttons."""
    if not isinstance(value, str) or not value or len(value) > 2048:
        return False
    if any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in value):
        return False
    if re.search(r"%(?![0-9A-Fa-f]{2})", value) or any(char in value for char in '<>"\\^`{}|'):
        return False
    try:
        parsed = urlsplit(value)
        host = parsed.hostname
        _ = parsed.port  # Validate malformed/out-of-range ports.
    except (TypeError, ValueError):
        return False
    if parsed.scheme.lower() not in {"http", "https"} or not host or parsed.username or parsed.password:
        return False
    try:
        host.encode("idna")
    except UnicodeError:
        return False
    return True


def _keyboard_without_url_buttons(markup):
    """Return an inline keyboard without URL buttons, preserving all other actions."""
    keyboard = getattr(markup, "inline_keyboard", None)
    if not isinstance(keyboard, (list, tuple)):
        return markup
    cleaned = [[button for button in row if getattr(button, "url", None) is None]
               for row in keyboard]
    cleaned = [row for row in cleaned if row]
    return InlineKeyboardMarkup(cleaned) if cleaned else None


def _button_url_rejected(error):
    return "BUTTON_URL_INVALID" in str(error).upper()


def sanitize_button_urls(markup):
    """Drop malformed HTTP(S) URL buttons before they reach Telegram's API."""
    keyboard = getattr(markup, "inline_keyboard", None)
    if not isinstance(keyboard, (list, tuple)):
        return markup
    cleaned = []
    removed = 0
    for row in keyboard:
        kept = []
        for button in row:
            url = getattr(button, "url", None)
            if url is not None and not is_valid_button_url(url):
                removed += 1
                continue
            kept.append(button)
        if kept:
            cleaned.append(kept)
    if not removed:
        return markup
    if removed:
        _PREMIUM_BUTTON_LOG.warning("Removed %d invalid URL button(s) from an outgoing keyboard", removed)
    return InlineKeyboardMarkup(cleaned) if cleaned else None


def colored_button(text, *, callback_data=None, url=None, user_id=None, style="primary"):
    """Build a compact small-caps button with a color and supported premium icon."""
    styles = {
        "default": ButtonStyle.DEFAULT,
        "primary": ButtonStyle.PRIMARY,
        "success": ButtonStyle.SUCCESS,
        "danger": ButtonStyle.DANGER,
    }
    original_text = str(text)
    icon_id, label = _button_premium_icon(original_text)
    button_text = small_caps(label if icon_id else original_text)
    kwargs = {"callback_data": callback_data, "url": url, "user_id": user_id}
    kwargs = {key: value for key, value in kwargs.items() if value is not None}
    button_style = styles.get(style, ButtonStyle.PRIMARY)
    if icon_id:
        try:
            return InlineKeyboardButton(
                button_text,
                icon_custom_emoji_id=icon_id,
                style=button_style,
                **kwargs,
            )
        except (TypeError, ValueError):
            pass
    try:
        return InlineKeyboardButton(original_text if icon_id else button_text, style=button_style, **kwargs)
    except (TypeError, ValueError):
        return InlineKeyboardButton(original_text if icon_id else button_text, **kwargs)


def _button_icon_for_button(button):
    if (getattr(button, "icon_custom_emoji_id", None)
            or getattr(button, "disabled", None) is not None
            or getattr(button, "pay", False)
            or getattr(button, "login_url", None) is not None
            or getattr(button, "callback_game", None) is not None):
        return None
    callback = getattr(button, "callback_data", None)
    if isinstance(callback, bytes):
        try:
            callback = callback.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(callback, str) and (callback == "noop" or callback.startswith("noop:")):
        return None
    url = getattr(button, "url", None)
    has_other_action = any(getattr(button, name, None) is not None for name in (
        "web_app", "switch_inline_query", "switch_inline_query_current_chat",
        "switch_inline_query_chosen_chat", "copy_text", "user_id",
    ))
    if callback is None and not url and not has_other_action:
        return None

    text = getattr(button, "text", "")
    if not isinstance(text, str):
        return None
    leading = text.lstrip()
    match = _PREMIUM_EMOJI_PATTERN.match(leading)
    if match and match.end() < len(leading) and leading[match.end():].strip():
        glyph = match.group().replace("\ufe0f", "")
        icon_id = _PREMIUM_EMOJI_IDS.get(glyph)
        if icon_id:
            return icon_id

    searchable = unicodedata.normalize("NFKC", f"{text} {callback or ''}").casefold()
    for terms, glyph in _PREMIUM_BUTTON_RULES:
        if any(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", searchable) for term in terms):
            icon_id = _PREMIUM_EMOJI_IDS.get(glyph)
            if icon_id:
                return icon_id
    if url:
        return _PREMIUM_EMOJI_IDS.get("🔗")
    return _PREMIUM_EMOJI_IDS.get("✨")


def _distinct_button_icon(icon_id, used_icons):
    """Avoid repeating a button icon in one keyboard, using an action-related variant."""
    icon_id = str(icon_id) if icon_id else None
    if not icon_id or icon_id not in used_icons:
        return icon_id
    glyph = _PREMIUM_EMOJI_BY_ID.get(icon_id)
    for alternate in _PREMIUM_BUTTON_ICON_ALTERNATES.get(glyph, ()):
        alternate_id = _PREMIUM_EMOJI_IDS.get(alternate)
        if alternate_id and alternate_id not in used_icons:
            return alternate_id
    return icon_id


def _button_action_label(button):
    """Give icon-only legacy buttons accessible labels while retaining their callbacks."""
    callback = getattr(button, "callback_data", None)
    if isinstance(callback, bytes):
        callback = callback.decode("utf-8", "ignore")
    action = str(callback or "").casefold().split(":", 1)[0]
    action = re.sub(r"[0-9]+", "", action).strip("_- ")
    labels = (
        (("delete", "remove", "clear"), "Delete"),
        (("cancel", "abort"), "Cancel"),
        (("close", "dismiss"), "Close"),
        (("back", "previous", "prev"), "Back"),
        (("next", "forward"), "Next"),
        (("pause",), "Pause"),
        (("resume", "play"), "Play"),
        (("stop",), "Stop"),
        (("skip",), "Skip"),
        (("help", "guide"), "Help"),
        (("search", "find"), "Search"),
        (("refresh", "reload", "reset"), "Refresh"),
    )
    for terms, label in labels:
        if any(action == term or action.startswith(term + "_") for term in terms):
            return label
    return "Open"


def premium_button_markup(markup):
    """Decorate every supported inline action with a catalog icon and preserve actions."""
    rows = getattr(markup, "inline_keyboard", None)
    if rows is None or not rows:
        return markup
    decorated_rows = []
    changed = False
    used_icons = set()
    for row in rows:
        decorated_row = []
        for button in row:
            preferred_icon_id = (getattr(button, "icon_custom_emoji_id", None)
                                 or _button_icon_for_button(button))
            icon_id = _distinct_button_icon(preferred_icon_id, used_icons)
            if not icon_id:
                decorated_row.append(button)
                continue
            text = getattr(button, "text", "")
            icon_match = _PREMIUM_EMOJI_PATTERN.match(text.lstrip())
            label = text
            if icon_match and _PREMIUM_EMOJI_IDS.get(icon_match.group().replace("\ufe0f", "")) == str(preferred_icon_id):
                label = text[:len(text) - len(text.lstrip())] + text.lstrip()[icon_match.end():].lstrip()
                if not label.strip():
                    label = _button_action_label(button)
            fields = (
                "callback_data", "url", "user_id", "login_url", "web_app",
                "switch_inline_query", "switch_inline_query_current_chat",
                "switch_inline_query_chosen_chat", "copy_text", "callback_game",
                "pay", "requires_password", "disabled", "style",
            )
            kwargs = {name: getattr(button, name, None) for name in fields}
            kwargs = {name: value for name, value in kwargs.items() if value is not None}
            kwargs["icon_custom_emoji_id"] = str(icon_id)
            try:
                decorated_row.append(InlineKeyboardButton(label, **kwargs))
                used_icons.add(str(icon_id))
                changed = True
            except (TypeError, ValueError):
                decorated_row.append(button)
        decorated_rows.append(decorated_row)
    if not changed:
        return markup
    try:
        return InlineKeyboardMarkup(decorated_rows)
    except (TypeError, ValueError):
        return markup


def _utf16_length(value):
    return len(value.encode("utf-16-le")) // 2


def _augment_premium_entities(client, result, raw_types):
    """Attach catalog custom-emoji entities to every eligible outgoing text/caption."""
    text = result.get("message") if isinstance(result, dict) else None
    me = getattr(client, "me", None)
    bot_id = getattr(me, "id", None)
    if (not isinstance(text, str) or not text or not me
            or getattr(me, "is_bot", False) is not True
            or type(bot_id) is not int or bot_id in _UNSUPPORTED_PREMIUM_BOTS):
        return result
    try:
        from core.premium_icons import allowed_bot
        if not allowed_bot(bot_id):
            return result
    except (ImportError, AttributeError):
        pass

    entities = list(result.get("entities") or ())
    protected = []
    custom_spans = set()
    for entity in entities:
        start = getattr(entity, "offset", None)
        length = getattr(entity, "length", None)
        if type(start) is not int or type(length) is not int or length <= 0:
            continue
        end = start + length
        kind = type(entity).__name__.casefold()
        if "customemoji" in kind or "custom_emoji" in kind:
            custom_spans.add((start, length))
            _ACTIVE_PREMIUM_BOT.set(bot_id)
        if "code" in kind or "pre" in kind:
            protected.append((start, end))
            if end <= len(text):
                protected.append((_utf16_length(text[:start]), _utf16_length(text[:end])))

    additions = []
    for match in _PREMIUM_EMOJI_PATTERN.finditer(text):
        glyph = match.group()
        emoji_id = _PREMIUM_EMOJI_IDS.get(glyph.replace("\ufe0f", ""))
        if not emoji_id:
            continue
        start = _utf16_length(text[:match.start()])
        length = _utf16_length(glyph)
        end = start + length
        already_decorated = (start, length) in custom_spans
        if not already_decorated:
            for entity_start, entity_length in custom_spans:
                if entity_start + entity_length <= len(text):
                    normalized = (
                        _utf16_length(text[:entity_start]),
                        _utf16_length(text[:entity_start + entity_length]),
                    )
                    if normalized == (start, end):
                        already_decorated = True
                        break
        if already_decorated:
            continue
        if any(start < stop and end > begin for begin, stop in protected):
            continue
        if len(entities) + len(additions) >= 100:
            break
        additions.append(raw_types.MessageEntityCustomEmoji(
            offset=start, length=length, document_id=int(emoji_id)))

    if not additions:
        return result
    _ACTIVE_PREMIUM_BOT.set(bot_id)
    output = dict(result)
    output["entities"] = sorted(
        [*entities, *additions],
        key=lambda entity: (getattr(entity, "offset", 0), -getattr(entity, "length", 0)),
    )
    return output


def _install_premium_parse_hook():
    global _PREMIUM_PARSE_PATCHED
    if _PREMIUM_PARSE_PATCHED:
        return
    try:
        from pyrogram import raw, utils
    except Exception:
        return
    original = utils.parse_text_entities
    if (getattr(original, "_nobara_premium_emoji", False)
            or getattr(original, "_videl_premium_emoji", False)):
        _PREMIUM_PARSE_PATCHED = True
        return

    @functools.wraps(original)
    async def parse_text_entities(client, text, parse_mode, entities):
        parsed = await original(client, text, parse_mode, entities)
        try:
            return _augment_premium_entities(client, parsed, raw.types)
        except Exception as error:
            _PREMIUM_BUTTON_LOG.debug(
                "Premium text emoji decoration skipped (%s)", type(error).__name__)
            return parsed

    parse_text_entities._nobara_premium_emoji = True
    utils.parse_text_entities = parse_text_entities
    _PREMIUM_PARSE_PATCHED = True


def install_premium_button_transport():
    """Decorate Pyrogram command text and supported buttons with catalog emoji IDs."""
    _install_premium_parse_hook()
    methods = (
        "send_message", "edit_message_text", "edit_message_caption", "edit_message_media",
        "send_photo", "send_video", "send_animation", "send_audio", "send_document",
        "send_voice", "send_cached_media",
    )
    for method_name in methods:
        method = getattr(Client, method_name, None)
        if (method is None or not inspect.iscoroutinefunction(method)
                or getattr(method, "_nobara_premium_buttons", False)):
            continue
        try:
            parameter_names = list(inspect.signature(method).parameters)
            markup_position = parameter_names.index("reply_markup") - 1
        except (TypeError, ValueError):
            markup_position = None

        def replace_markup(args, kwargs, value, position=markup_position):
            updated_args = list(args)
            updated_kwargs = dict(kwargs)
            if position is not None and len(updated_args) > position:
                updated_args[position] = value
            else:
                updated_kwargs["reply_markup"] = value
            return tuple(updated_args), updated_kwargs

        @functools.wraps(method)
        async def wrapped(self, *args, __method=method, __method_name=method_name,
                          __position=markup_position, __replace=replace_markup, **kwargs):
            if __position is not None and len(args) > __position:
                original_markup = args[__position]
            else:
                original_markup = kwargs.get("reply_markup")
            safe_markup = sanitize_button_urls(original_markup) if original_markup is not None else None
            base_args, base_kwargs = args, kwargs
            if safe_markup is not original_markup:
                base_args, base_kwargs = __replace(args, kwargs, safe_markup)

            me = getattr(self, "me", None)
            bot_id = getattr(me, "id", None)
            if (not me or getattr(me, "is_bot", False) is not True
                    or type(bot_id) is not int):
                return await __method(self, *base_args, **base_kwargs)

            premium_allowed = bot_id not in _UNSUPPORTED_PREMIUM_BOTS
            token = _ACTIVE_PREMIUM_BOT.set(None)
            call_args, call_kwargs = base_args, base_kwargs
            decorated = None
            fallback = None
            generated_rich = False
            try:
                if safe_markup is not None and premium_allowed:
                    decorated = premium_button_markup(safe_markup)
                    if _keyboard_has_premium_icons(decorated):
                        fallback = _keyboard_without_premium_icons(decorated)
                        call_args, call_kwargs = __replace(call_args, call_kwargs, decorated)
                        _ACTIVE_PREMIUM_BOT.set(bot_id)
                    else:
                        decorated = None

                if __method_name in {"send_message", "edit_message_text"} and not call_kwargs.get("rich_text"):
                    text_position = 1 if __method_name == "send_message" else 2
                    mode_position = text_position + 1
                    entity_position = mode_position + 1
                    text = args[text_position] if len(args) > text_position else kwargs.get("text")
                    has_explicit_parse = (
                        len(args) > mode_position and args[mode_position] is not None
                    ) or kwargs.get("parse_mode") is not None
                    has_entities = (
                        len(args) > entity_position and args[entity_position] is not None
                    ) or kwargs.get("entities") is not None
                    if not has_explicit_parse and not has_entities:
                        rich_html = rich_command_markup(text)
                        if rich_html:
                            rich_html = small_caps_markup(rich_html)
                            if premium_allowed:
                                premium_html = premium_emoji_markup(rich_html)
                                if premium_html != rich_html:
                                    rich_html = premium_html
                                    _ACTIVE_PREMIUM_BOT.set(bot_id)
                            call_kwargs = dict(call_kwargs)
                            call_kwargs["rich_text"] = InputRichMessage(html=rich_html)
                            generated_rich = True

                try:
                    return await __method(self, *call_args, **call_kwargs)
                except Exception as error:
                    if safe_markup is not None and _button_url_rejected(error):
                        no_url_markup = _keyboard_without_url_buttons(safe_markup)
                        retry_args, retry_kwargs = __replace(base_args, base_kwargs, no_url_markup)
                        _PREMIUM_BUTTON_LOG.warning(
                            "Telegram rejected an inline-button URL; retrying without URL buttons")
                        return await __method(self, *retry_args, **retry_kwargs)
                    active_bot = _ACTIVE_PREMIUM_BOT.get()
                    if active_bot and _custom_emoji_rejected(error):
                        _UNSUPPORTED_PREMIUM_BOTS.add(active_bot)
                        retry_args, retry_kwargs = base_args, base_kwargs
                        if decorated is not None:
                            retry_args, retry_kwargs = __replace(base_args, base_kwargs, fallback)
                        _PREMIUM_BUTTON_LOG.info(
                            "Telegram rejected premium emoji for bot %s; retrying with Unicode", active_bot)
                        return await __method(self, *retry_args, **retry_kwargs)
                    if generated_rich and _rich_message_rejected(error):
                        _PREMIUM_BUTTON_LOG.debug(
                            "Rich message format rejected; retrying with the original command text")
                        return await __method(self, *base_args, **base_kwargs)
                    raise
            finally:
                _ACTIVE_PREMIUM_BOT.reset(token)

        wrapped._nobara_premium_buttons = True
        setattr(Client, method_name, wrapped)


def _keyboard_without_premium_icons(markup):
    rows = getattr(markup, "inline_keyboard", None)
    if rows is None:
        return markup
    clean_rows = []
    for row in rows:
        clean_row = []
        for button in row:
            icon_id = getattr(button, "icon_custom_emoji_id", None)
            label = getattr(button, "text", "")
            glyph = _PREMIUM_EMOJI_BY_ID.get(str(icon_id)) if icon_id else None
            if glyph and label:
                leading = _PREMIUM_EMOJI_PATTERN.match(label.lstrip())
                matches_label = (leading and _PREMIUM_EMOJI_IDS.get(
                    leading.group().replace("\ufe0f", "")) == str(icon_id))
                if not matches_label:
                    label = f"{glyph} {label}"
            fields = (
                "callback_data", "url", "user_id", "login_url", "web_app",
                "switch_inline_query", "switch_inline_query_current_chat",
                "switch_inline_query_chosen_chat", "copy_text", "callback_game",
                "pay", "requires_password", "disabled",
            )
            kwargs = {name: getattr(button, name, None) for name in fields}
            kwargs = {name: value for name, value in kwargs.items() if value is not None}
            style = getattr(button, "style", None)
            try:
                clean_row.append(InlineKeyboardButton(label, style=style, **kwargs))
            except (TypeError, ValueError):
                try:
                    clean_row.append(InlineKeyboardButton(label, **kwargs))
                except (TypeError, ValueError):
                    clean_row.append(button)
        clean_rows.append(clean_row)
    try:
        return InlineKeyboardMarkup(clean_rows)
    except (TypeError, ValueError):
        return markup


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


def rich_screen(title, body, *, note=None, quote=None, footer="Videl Manager · /help", profile_name=None,
                preserve_profile_name_in_body=False):
    """Compose a concise rich screen and an HTML-only fallback for older clients."""
    title = _hide_upstream_brand(str(title or "Videl Manager"), preserve=profile_name)
    body = _hide_upstream_brand(
        body or "", preserve=profile_name if preserve_profile_name_in_body else None
    )
    note = _hide_upstream_brand(note) if note else note
    quote = _hide_upstream_brand(quote) if quote else quote
    footer = _hide_upstream_brand(str(footer or "Videl Manager · /help"), preserve=profile_name)
    rich_parts = [
        rg.rich_heading(html.escape(title, quote=False), level=1),
        rg.rich_hr(),
    ]
    classic_parts = [f"<b>{html.escape(title)}</b>", "━━━━━━━━━━━━━━━━━━━━"]
    if note:
        note_card = f"<blockquote>{html.escape(note)}</blockquote>"
        rich_parts.append(note_card)
        classic_parts.append(note_card)
    if body:
        rich_parts.append(body)
        classic_parts.append(_classic_body(body))
    if quote:
        quote_card = f"<blockquote>{html.escape(quote)}</blockquote>"
        rich_parts.append(quote_card)
        classic_parts.append(quote_card)
    rich_footer = html.escape(footer, quote=False)
    rich_parts.append(rg.rich_footer(rich_footer))
    classic_parts.append(f"<i>{rich_footer}</i>")
    return "\n".join(rich_parts), "\n".join(classic_parts)


async def _deliver_screen(message, operation, rich_html, fallback_html, *, reply_markup=None, small_caps=True, **kwargs):
    plain_rich = small_caps_markup(rich_html) if small_caps else rich_html
    plain_fallback = small_caps_markup(fallback_html) if small_caps else fallback_html
    bot_id = _message_bot_id(message)
    premium_enabled = bot_id not in _UNSUPPORTED_PREMIUM_BOTS
    rich_content = premium_emoji_markup(plain_rich) if premium_enabled else plain_rich
    premium_used = rich_content != plain_rich or _keyboard_has_premium_icons(reply_markup)
    fallback_markup = (
        _keyboard_without_premium_icons(reply_markup)
        if not premium_enabled or premium_used else reply_markup
    )

    try:
        return await operation(
            rich_text=InputRichMessage(html=rich_content),
            reply_markup=reply_markup,
            **kwargs,
        )
    except Exception as rich_error:
        if premium_used:
            premium_fallback = premium_emoji_markup(plain_fallback)
            if small_caps:
                premium_fallback = small_caps_markup(premium_fallback)
            if premium_fallback != plain_fallback:
                try:
                    return await operation(
                        premium_fallback,
                        parse_mode=ParseMode.HTML,
                        reply_markup=fallback_markup,
                        **kwargs,
                    )
                except Exception as premium_error:
                    if bot_id and _custom_emoji_rejected(premium_error):
                        _UNSUPPORTED_PREMIUM_BOTS.add(bot_id)
            if bot_id and _custom_emoji_rejected(rich_error):
                _UNSUPPORTED_PREMIUM_BOTS.add(bot_id)
        return await operation(
            plain_fallback,
            parse_mode=ParseMode.HTML,
            reply_markup=fallback_markup,
            **kwargs,
        )


async def reply_rich(message, rich_html, fallback_html, *, reply_markup=None, **kwargs):
    return await _deliver_screen(
        message,
        message.reply_text,
        rich_html,
        fallback_html,
        reply_markup=reply_markup,
        **kwargs,
    )


async def edit_rich(message, rich_html, fallback_html, *, reply_markup=None, **kwargs):
    return await _deliver_screen(
        message,
        message.edit_text,
        rich_html,
        fallback_html,
        reply_markup=reply_markup,
        **kwargs,
    )


install_premium_button_transport()
