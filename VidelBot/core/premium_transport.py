"""Best-effort premium custom-emoji decoration at the Pyrogram send boundary.

The shared UI helpers cover rich cards and their fallbacks. This transport hook
also covers messages sent directly by command handlers and worker plugins, so
emoji rendering does not depend on every call site remembering a helper.
Unicode remains the message text and is retained as the fallback. Only IDs in
the verified registry are emitted; an explicit Telegram rejection disables
premium rendering for that bot and retries that one send as Unicode.
"""
from __future__ import annotations

from contextvars import ContextVar
import functools
import inspect
import logging

log = logging.getLogger("videl.premium_transport")
_ACTIVE_PREMIUM_BOT: ContextVar[int | None] = ContextVar("videl_premium_emoji_bot", default=None)
_PATCHED = False

# High-level WzGram/Pyrogram methods that parse text/caption before sending or
# editing. Message.reply_text/edit_text delegate to these client methods.
_OUTGOING_METHODS = (
    "send_message", "edit_message_text", "edit_message_caption", "edit_message_media",
    "send_photo", "send_video", "send_animation", "send_audio", "send_document",
    "send_voice", "send_cached_media", "send_live_photo", "send_media_group",
    "send_paid_media", "send_ephemeral_message", "edit_ephemeral_message_text",
    "edit_ephemeral_message_caption", "edit_ephemeral_message_media",
    "edit_inline_text", "edit_inline_media", "edit_story_caption", "send_story",
    "send_message_draft", "send_rich_message_draft", "send_checklist",
    "edit_message_checklist", "send_invoice", "send_gift", "gift_premium_with_stars",
    "send_widget", "send_shared_widget",
)


def _utf16_length(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _bot_id(client):
    """Only decorate actual bot clients; user sessions are left untouched."""
    me = getattr(client, "me", None)
    if not me or getattr(me, "is_bot", False) is not True:
        return None
    bot_id = getattr(me, "id", None)
    return bot_id if type(bot_id) is int and bot_id > 0 else None


def _augment_entities(client, result, raw_types):
    """Add raw custom-emoji entities to already-parsed outgoing text.

    Doing this after the normal HTML/Markdown parser means offsets refer to the
    actual visible text (not source markup), and code/pre regions stay literal.
    """
    from core import premium_icons

    bot_id = _bot_id(client)
    text = result.get("message") if isinstance(result, dict) else None
    if not bot_id or not isinstance(text, str) or not text or not premium_icons.allowed_bot(bot_id):
        return result

    entities = list(result.get("entities") or ())
    protected = []
    existing_custom = []
    for entity in entities:
        name = type(entity).__name__.lower()
        start = getattr(entity, "offset", None)
        length = getattr(entity, "length", None)
        if type(start) is not int or type(length) is not int or length <= 0:
            continue
        end = start + length
        if "customemoji" in name or "custom_emoji" in name:
            existing_custom.append((start, end))
            _ACTIVE_PREMIUM_BOT.set(bot_id)
        if "code" in name or "pre" in name:
            # WzGram/Pyrogram generations have used both Python indexes and
            # protocol UTF-16 units; accept either when excluding code spans.
            protected.append((start, end))
            if end <= len(text):
                protected.append((_utf16_length(text[:start]), _utf16_length(text[:end])))

    additions = []
    for match in premium_icons._EMOJI_RE.finditer(text):
        glyph = match.group(0)
        emoji_id = premium_icons.emoji_id_for(glyph)
        if not emoji_id:
            continue
        start = _utf16_length(text[:match.start()])
        length = _utf16_length(glyph)
        end = start + length
        if any(start < stop and end > begin for begin, stop in protected):
            continue
        # Avoid duplicate entities for explicitly-authored <tg-emoji> markup or
        # an entity already supplied by the caller.
        already_decorated = (start, length) in existing_custom
        if not already_decorated:
            for entity_start, entity_end in existing_custom:
                if entity_end <= len(text):
                    normalized = (_utf16_length(text[:entity_start]),
                                  _utf16_length(text[:entity_end]))
                    if normalized == (start, end):
                        already_decorated = True
                        break
        if already_decorated:
            continue
        if len(entities) + len(additions) >= 100:
            break  # Telegram's entity-count limits; keep the rest Unicode.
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


def _custom_emoji_rejection(error) -> bool:
    text = str(error).lower()
    names_emoji = any(token in text for token in (
        "custom_emoji", "custom emoji", "emoji_id", "emoji id", "tg-emoji", "document_id",
        "button_icon", "button icon",
    ))
    rejects = any(token in text for token in (
        "invalid", "unsupported", "not supported", "not allowed", "forbidden",
        "not available", "can't parse", "cannot parse", "parse entities",
    ))
    return names_emoji and rejects


def _wrap_method(method):
    @functools.wraps(method)
    async def wrapped(self, *args, **kwargs):
        token = _ACTIVE_PREMIUM_BOT.set(None)
        original_markup = kwargs.get("reply_markup")
        decorated_markup = None
        bot_id = _bot_id(self)
        if original_markup is not None and bot_id:
            try:
                from core.ui import _custom_icon_in_markup, wzgram_markup
                decorated_markup = wzgram_markup(original_markup, bot_id=bot_id)
                kwargs["reply_markup"] = decorated_markup
                if _custom_icon_in_markup(decorated_markup):
                    _ACTIVE_PREMIUM_BOT.set(bot_id)
            except Exception as error:
                # Premium button decoration is cosmetic; leave the original keyboard usable.
                log.debug("premium button decoration skipped (%s)", type(error).__name__)
                kwargs["reply_markup"] = original_markup
        try:
            try:
                return await method(self, *args, **kwargs)
            except Exception as error:
                rejected_bot = _ACTIVE_PREMIUM_BOT.get()
                if not rejected_bot or not _custom_emoji_rejection(error):
                    raise
                from core import premium_icons
                premium_icons.mark_unsupported(rejected_bot)
                _ACTIVE_PREMIUM_BOT.set(None)
                if original_markup is not None and decorated_markup is not None:
                    try:
                        from core.ui import wzgram_markup
                        kwargs["reply_markup"] = wzgram_markup(
                            original_markup, bot_id=rejected_bot, premium_icons=False)
                    except Exception:
                        kwargs["reply_markup"] = original_markup
                log.debug("Telegram rejected premium emoji for bot %s; retrying this send as Unicode", rejected_bot)
                return await method(self, *args, **kwargs)
        finally:
            _ACTIVE_PREMIUM_BOT.reset(token)
    wrapped._videl_premium_emoji = True
    return wrapped


def install_pyrogram_premium_emoji() -> bool:
    """Install an idempotent parse/send hook for this process's Pyrogram clients."""
    global _PATCHED
    if _PATCHED:
        return True
    try:
        from pyrogram import Client, raw, utils
    except Exception:
        return False

    original_parse = utils.parse_text_entities

    @functools.wraps(original_parse)
    async def parse_text_entities(client, text, parse_mode, entities):
        result = await original_parse(client, text, parse_mode, entities)
        try:
            return _augment_entities(client, result, raw.types)
        except Exception as error:  # never let cosmetic decoration break a send
            log.debug("premium emoji entity decoration skipped (%s)", type(error).__name__)
            return result

    parse_text_entities._videl_premium_emoji = True
    utils.parse_text_entities = parse_text_entities

    for name in _OUTGOING_METHODS:
        method = getattr(Client, name, None)
        if (method is not None and inspect.iscoroutinefunction(method)
                and not getattr(method, "_videl_premium_emoji", False)):
            setattr(Client, name, _wrap_method(method))

    _PATCHED = True
    return True
