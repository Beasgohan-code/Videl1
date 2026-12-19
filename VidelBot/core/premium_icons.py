"""Premium custom emoji rendering with Unicode fallback.

The data registry contains every Fiona emoji registry/pack ID and the News
Emoji and Telegram iOS IDs supplied for Videl. Telegram support is confirmed by
its response; once a bot rejects an ID, this process falls back to Unicode for
that bot. Original glyphs remain in message text and button labels.
"""
from __future__ import annotations

from collections import defaultdict
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import unicodedata

import config

_UNSUPPORTED_BOTS: set[int] = set()
_DATA_PATH = Path(__file__).with_name("premium_emoji_ids.json")


def _normalize_emoji(value: str) -> str:
    return str(value).replace("\ufe0f", "")


def _load_registry():
    records = json.loads(_DATA_PATH.read_text(encoding="utf-8"))
    # Prefer the exact News list supplied in the request, then Telegram iOS
    # and Android lists, then Fiona's larger registry and packs. Preserve every ID.
    priority = {
        "user_news_list": 0,
        "user_telegram_ios_list": 1,
        "user_telegram_android_list": 2,
        "news_emoji": 3,
        "fiona_registry": 4,
        "fiona_custom_pack": 5,
        "fiona_rijif": 6,
        "fiona_summon": 7,
        "fiona_nyxa": 8,
    }
    records.sort(key=lambda row: priority.get(row.get("source"), 99))
    by_emoji: dict[str, list[str]] = defaultdict(list)
    seen_ids: dict[str, set[str]] = defaultdict(set)
    for row in records:
        emoji, emoji_id = row.get("emoji"), row.get("id")
        if (not isinstance(emoji, str) or not emoji or not isinstance(emoji_id, str)
                or not emoji_id.isascii() or not emoji_id.isdigit()
                or not 0 < int(emoji_id) < 2**63):
            continue
        key = _normalize_emoji(emoji)
        if emoji_id not in seen_ids[key]:
            by_emoji[key].append(emoji_id)
            seen_ids[key].add(emoji_id)
    return records, dict(by_emoji)


REGISTRY, _IDS_BY_EMOJI = _load_registry()
_EMOJI_BY_ID: dict[str, str] = {}
for _glyph, _emoji_ids in _IDS_BY_EMOJI.items():
    for _emoji_id in _emoji_ids:
        _EMOJI_BY_ID.setdefault(_emoji_id, _glyph)

# Explicit visual substitutes for requested glyphs absent from the verified
# catalog. Keep the source glyph as the text/Unicode fallback; only the premium
# custom-emoji artwork uses the mapped catalog glyph's verified ID.
_EMOJI_SUBSTITUTES = {"📜": "📋", "🧰": "🔧"}


def _pattern_for_emoji(emoji: str) -> str:
    """Match emoji with optional presentation selectors seen across platforms."""
    parts = []
    for char in emoji:
        if char == "\ufe0f":
            continue
        parts.append(re.escape(char))
        if ord(char) >= 0x2300 and char != "\u200d":
            parts.append(r"\ufe0f?")
    return "".join(parts)


_EMOJI_FORMS: dict[str, str] = {}
for _glyph in _IDS_BY_EMOJI:
    _EMOJI_FORMS[_glyph] = _glyph
    _EMOJI_FORMS[_glyph + "\ufe0f"] = _glyph
for _source, _target in _EMOJI_SUBSTITUTES.items():
    _EMOJI_FORMS[_source] = _source
    _EMOJI_FORMS[_source + "\ufe0f"] = _source
_EMOJI_RE = re.compile("|".join(
    _pattern_for_emoji(glyph)
    for glyph in sorted(_EMOJI_FORMS, key=len, reverse=True)
))

_BUTTON_ICON_RULES = (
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


def allowed_bot(bot_id):
    """Premium rendering is on by default; an optional list narrows rollout."""
    if (type(bot_id) is not int or bot_id <= 0 or bot_id in _UNSUPPORTED_BOTS
            or not config.PREMIUM_BUTTON_ICONS):
        return False
    allowlist = config.PREMIUM_BUTTON_ICON_BOT_IDS
    return not allowlist or bot_id in allowlist


def mark_unsupported(bot_id):
    """Remember an explicit Telegram rejection for this process lifetime."""
    if type(bot_id) is int and bot_id > 0:
        _UNSUPPORTED_BOTS.add(bot_id)


def reset_runtime():
    """Clear cached support observations (used by tests after config changes)."""
    _UNSUPPORTED_BOTS.clear()


def emoji_id_for(emoji: str) -> str | None:
    """Return a verified catalog ID, using an explicit visual substitute if needed."""
    glyph = _normalize_emoji(emoji)
    ids = _IDS_BY_EMOJI.get(glyph, ())
    if not ids and glyph in _EMOJI_SUBSTITUTES:
        ids = _IDS_BY_EMOJI.get(_normalize_emoji(_EMOJI_SUBSTITUTES[glyph]), ())
    return next(iter(ids), None)


def label_without_icon(label: str, emoji_id) -> str:
    """Drop a button's leading glyph only when its custom icon replaces that glyph.

    If the glyph is the entire label, leave it intact: an emoji-only button still
    needs readable text and should not become an empty or whitespace-only button.
    Fallback calls use the original markup, so the Unicode label is restored.
    """
    if not isinstance(label, str) or not emoji_id:
        return label
    leading = len(label) - len(label.lstrip())
    match = _EMOJI_RE.match(label[leading:])
    if not match:
        return label
    glyph = match.group(0)
    if str(emoji_id) != emoji_id_for(glyph):
        return label
    remainder = (label[:leading] + label[leading + len(glyph):]).strip()
    return remainder or label


def _render_text_segment(text: str) -> str:
    def wrap(match):
        glyph = match.group(0)
        emoji_id = emoji_id_for(glyph)
        if not emoji_id:
            return glyph
        return f'<tg-emoji emoji-id="{emoji_id}">{glyph}</tg-emoji>'
    return _EMOJI_RE.sub(wrap, text)


def _rich_text_parts(text: str, bot_id):
    """Split a rich-message text value into plain strings and premium emoji entities."""
    if not allowed_bot(bot_id):
        return text
    matches = list(_EMOJI_RE.finditer(text))
    if not matches:
        return text
    from aiogram.types import RichTextCustomEmoji

    parts = []
    cursor = 0
    changed = False
    for match in matches:
        glyph = match.group(0)
        emoji_id = emoji_id_for(glyph)
        if not emoji_id:
            continue
        if match.start() > cursor:
            parts.append(text[cursor:match.start()])
        parts.append(RichTextCustomEmoji(custom_emoji_id=emoji_id, alternative_text=glyph))
        cursor = match.end()
        changed = True
    if not changed:
        return text
    if cursor < len(text):
        parts.append(text[cursor:])
    return parts


def premiumize_rich_blocks(value, bot_id):
    """Apply custom emoji entities recursively to Bot API rich-message block objects.

    Rich-message ``sendRichMessage`` accepts custom emoji as ``RichTextCustomEmoji``
    objects, not as HTML markup. Only rich-text fields are transformed; URLs,
    callback data, styles, and other structural values remain untouched.
    """
    if not allowed_bot(bot_id):
        return value
    if isinstance(value, str):
        return _rich_text_parts(value, bot_id)
    if isinstance(value, list):
        return [premiumize_rich_blocks(item, bot_id) for item in value]
    if isinstance(value, tuple):
        return tuple(premiumize_rich_blocks(item, bot_id) for item in value)

    fields = getattr(type(value), "model_fields", None)
    if not fields or not hasattr(value, "model_copy"):
        return value
    updates = {}
    for name in fields:
        current = getattr(value, name, None)
        if name in ("text", "summary"):
            transformed = premiumize_rich_blocks(current, bot_id)
        elif name in ("blocks", "cells", "buttons", "items"):
            transformed = premiumize_rich_blocks(current, bot_id)
        else:
            continue
        if transformed is not current:
            updates[name] = transformed
    return value.model_copy(update=updates) if updates else value


def has_premium_rich(value) -> bool:
    """Whether a structured rich-message payload contains custom emoji entities."""
    if type(value).__name__ == "RichTextCustomEmoji":
        return True
    if isinstance(value, (list, tuple)):
        return any(has_premium_rich(item) for item in value)
    fields = getattr(type(value), "model_fields", None)
    return bool(fields and any(has_premium_rich(getattr(value, name, None)) for name in fields))


class _PremiumHTML(HTMLParser):
    """Preserve existing HTML while decorating only visible text-node emoji."""
    _NO_WRAP = {"pre", "code", "tg-emoji"}

    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts: list[str] = []
        self.stack: list[str] = []
        self.blocked = 0

    def handle_starttag(self, tag, attrs):
        self.parts.append(self.get_starttag_text() or f"<{tag}>")
        self.stack.append(tag.lower())
        if tag.lower() in self._NO_WRAP:
            self.blocked += 1

    def handle_startendtag(self, tag, attrs):
        self.parts.append(self.get_starttag_text() or f"<{tag}/>")

    def handle_endtag(self, tag):
        tag = tag.lower()
        self.parts.append(f"</{tag}>")
        # Be tolerant of lightly malformed HTML without letting a code block
        # suppress everything that follows it.
        if tag in self.stack:
            while self.stack:
                popped = self.stack.pop()
                if popped in self._NO_WRAP:
                    self.blocked = max(0, self.blocked - 1)
                if popped == tag:
                    break

    def handle_data(self, data):
        self.parts.append(data if self.blocked else _render_text_segment(data))

    def handle_entityref(self, name):
        self.parts.append(f"&{name};")

    def handle_charref(self, name):
        self.parts.append(f"&#{name};")

    def handle_comment(self, data):
        self.parts.append(f"<!--{data}-->")

    def handle_decl(self, decl):
        self.parts.append(f"<!{decl}>")

    def unknown_decl(self, data):
        self.parts.append(f"<![{data}]>")


def premiumize_html(text: str, bot_id) -> str:
    """Decorate known emoji in visible HTML text for an eligible bot.

    The Unicode glyph remains inside every ``tg-emoji`` element, so fallback
    can safely unwrap the tags without reconstructing or guessing the text.
    """
    text = str(text or "")
    if not allowed_bot(bot_id) or not _IDS_BY_EMOJI:
        return text
    parser = _PremiumHTML()
    try:
        parser.feed(text)
        parser.close()
    except Exception:
        # Malformed HTML should not make an otherwise normal message fail.
        return text
    return "".join(parser.parts)


def has_premium_html(text: str) -> bool:
    return "<tg-emoji" in str(text or "").lower()


def plain_html(text: str) -> str:
    """Unwrap custom-emoji elements, keeping their literal Unicode fallback."""
    return re.sub(r"<tg-emoji\b[^>]*>(.*?)</tg-emoji\s*>", r"\1", str(text or ""),
                  flags=re.IGNORECASE | re.DOTALL)


def icon_for(button, bot_id):
    """Pick a relevant premium icon for each safe, actionable button."""
    if not allowed_bot(bot_id) or getattr(button, "icon_custom_emoji_id", None):
        return None
    if (getattr(button, "disabled", None) is not None or getattr(button, "pay", False)
            or getattr(button, "login_url", None) is not None or getattr(button, "callback_game", None) is not None):
        return None
    callback = getattr(button, "callback_data", None)
    url = getattr(button, "url", None)
    user_id = getattr(button, "user_id", None)
    has_other_action = any(getattr(button, name, None) is not None for name in (
        "web_app", "switch_inline_query", "switch_inline_query_current_chat",
        "switch_inline_query_chosen_chat", "copy_text",
    ))
    if callback is None and not url and not user_id and not has_other_action:
        return None
    if isinstance(callback, bytes):
        try:
            callback = callback.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(callback, str) and (callback == "noop" or callback.startswith("noop:")):
        return None
    text = getattr(button, "text", "")
    if not isinstance(text, str):
        return None

    leading = text.lstrip()
    match = _EMOJI_RE.match(leading)
    if match:
        emoji_id = emoji_id_for(match.group(0))
        if emoji_id and match.end() < len(leading) and leading[match.end():].strip():
            return emoji_id

    searchable = unicodedata.normalize("NFKC", f"{text} {callback or ''}").casefold()
    for terms, glyph in _BUTTON_ICON_RULES:
        if any(re.search(rf"(?<!\w){re.escape(term)}(?!\w)", searchable) for term in terms):
            emoji_id = emoji_id_for(glyph)
            if emoji_id:
                return emoji_id

    if url:
        return emoji_id_for("🔗")
    # A consistent fallback keeps unclassified but actionable buttons polished.
    return emoji_id_for("✨")


def plain_markup(markup):
    """Remove custom button icons and restore a Unicode glyph for safe fallbacks."""
    rows = getattr(markup, "inline_keyboard", None)
    if rows is None:
        return markup
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    plain_rows = []
    fields = (
        "callback_data", "url", "user_id", "login_url", "web_app",
        "switch_inline_query", "switch_inline_query_current_chat",
        "switch_inline_query_chosen_chat", "copy_text", "callback_game",
        "pay", "requires_password", "disabled", "style",
    )
    for row in rows:
        plain_row = []
        for button in row:
            icon_id = getattr(button, "icon_custom_emoji_id", None)
            label = getattr(button, "text", "")
            glyph = _EMOJI_BY_ID.get(str(icon_id)) if icon_id else None
            if glyph and label:
                leading = _EMOJI_RE.match(label.lstrip())
                if not leading or emoji_id_for(leading.group(0)) != str(icon_id):
                    label = f"{glyph} {label}"
            kwargs = {
                name: getattr(button, name, None)
                for name in fields
                if getattr(button, name, None) is not None
            }
            try:
                plain_row.append(InlineKeyboardButton(label, **kwargs))
            except (TypeError, ValueError):
                plain_row.append(button)
        plain_rows.append(plain_row)
    try:
        return InlineKeyboardMarkup(plain_rows)
    except (TypeError, ValueError):
        return markup
