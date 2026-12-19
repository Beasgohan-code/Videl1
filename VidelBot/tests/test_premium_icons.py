"""Opt-in icons preserve actions and retry only confirmed emoji rejections."""
from pyrogram.types import InlineKeyboardButton as Button, InlineKeyboardMarkup
from tests import harness  # initialize fake credentials and Mongo before importing core
from core import botapi, premium_icons


def keyboard():
    return InlineKeyboardMarkup([
        [Button('✅ Confirm', callback_data='yes'), Button('🔗 Site', url='https://example.com')],
        [Button('📁 Other', callback_data='other', icon_custom_emoji_id='12345'),
         Button('❌ Chip', callback_data='noop:1')],
    ])


def enable(monkeypatch):
    premium_icons.reset_runtime()
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICONS', True)
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICON_BOT_IDS', [42])
    monkeypatch.setattr(botapi, 'BOT_TOKEN', '42:fake')


def test_opt_out_and_optional_bot_allowlist(monkeypatch):
    kb = keyboard()
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICONS', False)
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICON_BOT_IDS', [42])
    monkeypatch.setattr(botapi, 'BOT_TOKEN', '42:fake')
    assert botapi.convert_markup(kb, premium_icons=True).inline_keyboard[0][0].icon_custom_emoji_id is None
    enable(monkeypatch)
    for bot_id in (None, 43, '42', True, 0):
        assert not premium_icons.allowed_bot(bot_id)
    assert botapi.convert_markup(kb).inline_keyboard[0][0].icon_custom_emoji_id is None
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICON_BOT_IDS', [])
    assert premium_icons.allowed_bot(42)  # default rollout when no narrowing list is set
    result = botapi.convert_markup(kb, premium_icons=True)
    first, second = result.inline_keyboard[0]
    assert (first.text, first.callback_data, first.icon_custom_emoji_id) == ('Confirm', 'yes', '5774022692642492953')
    assert (second.text, second.url, second.icon_custom_emoji_id) == ('Site', 'https://example.com', '5271604874419647061')
    assert result.inline_keyboard[1][0].icon_custom_emoji_id == '12345'
    assert result.inline_keyboard[1][1].icon_custom_emoji_id is None
    assert kb.inline_keyboard[0][0].icon_custom_emoji_id is None
    monkeypatch.setattr(premium_icons.config, 'PREMIUM_BUTTON_ICON_BOT_IDS', [42])
    monkeypatch.setattr(botapi, 'BOT_TOKEN', '43:fake')
    assert botapi.convert_markup(kb, premium_icons=True).inline_keyboard[0][0].icon_custom_emoji_id is None


def test_wzgram_native_rich_text_uses_premium_emoji_registry(monkeypatch):
    from types import SimpleNamespace
    from core.rich import Doc, _wzgram_html

    enable(monkeypatch)
    text = _wzgram_html(Doc("📊", "Clone statistics"), SimpleNamespace(me=SimpleNamespace(id=42)))
    icon_id = premium_icons.emoji_id_for("📊")
    assert f'<tg-emoji emoji-id="{icon_id}">📊</tg-emoji>' in text


def test_native_rich_cards_pass_bot_id_to_button_icon_decoration(monkeypatch):
    from types import SimpleNamespace
    from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
    from core.rich import Doc, _wzgram_edit_rich, _wzgram_send_rich

    enable(monkeypatch)
    class RecordingWzgramClient:
        me = SimpleNamespace(id=42)
        calls = []
        async def send_rich_message(self, chat_id, rich_text, **kwargs):
            self.calls.append(("send", kwargs["reply_markup"], rich_text.html))
            return SimpleNamespace(id=77)
        async def edit_message_text(self, chat_id, message_id, **kwargs):
            self.calls.append(("edit", kwargs["reply_markup"], kwargs["rich_text"].html))
            return True

    client = RecordingWzgramClient()
    kb = InlineKeyboardMarkup([[InlineKeyboardButton("📊 Stats", callback_data="close_btn")]])
    doc = Doc("📊", "Stats")
    assert harness.run(_wzgram_send_rich(client, 5, doc, reply_markup=kb)) == 77
    assert harness.run(_wzgram_edit_rich(client, SimpleNamespace(chat=SimpleNamespace(id=5), id=77), doc,
                                          reply_markup=kb))

    expected = premium_icons.emoji_id_for("📊")
    for action, sent_markup, html_text in client.calls:
        button = sent_markup.inline_keyboard[0][0]
        assert button.text == "Stats" and button.icon_custom_emoji_id == expected
        assert f'<tg-emoji emoji-id="{expected}">📊</tg-emoji>' in html_text


def test_premium_button_icon_replaces_matching_leading_glyph():
    from core import premium_icons
    icon_id = premium_icons.emoji_id_for("✅")
    assert icon_id
    assert premium_icons.label_without_icon("✅ Confirm", icon_id) == "Confirm"
    assert premium_icons.label_without_icon("Confirm ✅", icon_id) == "Confirm ✅"
    assert premium_icons.label_without_icon("✅", icon_id) == "✅"
    assert premium_icons.label_without_icon("✅ Confirm", "not-the-check-id") == "✅ Confirm"


def test_actionable_buttons_receive_semantic_or_safe_fallback_icons(monkeypatch):
    from core.ui import copy_button
    enable(monkeypatch)
    assert premium_icons.icon_for(copy_button('📄 Copy', 'secret'), 42) == premium_icons.emoji_id_for('📄')
    assert premium_icons.icon_for(Button('✅ X', callback_data='noop:1'), 42) is None
    assert premium_icons.icon_for(Button('Unknown', callback_data='ok'), 42) == premium_icons.emoji_id_for('✨')
    assert premium_icons.icon_for(Button('Back to menu', callback_data='return'), 42) == premium_icons.emoji_id_for('⬅')
    assert premium_icons.icon_for(Button('Search tools', callback_data='search'), 42) == premium_icons.emoji_id_for('🔎')


def test_requested_glyphs_use_verified_visual_substitutes_with_unicode_fallback(monkeypatch):
    enable(monkeypatch)
    requested = '📜🧰📥'
    substitutes = {'📜': '📋', '🧰': '🔧'}
    substitute_ids = [premium_icons.emoji_id_for(substitute) for substitute in substitutes.values()]
    inbox_id = premium_icons.emoji_id_for('📥')
    assert all(substitute_ids) and inbox_id
    assert [premium_icons.emoji_id_for(glyph) for glyph in substitutes] == substitute_ids
    decorated = premium_icons.premiumize_html(requested, 42)
    for glyph, emoji_id in zip(substitutes, substitute_ids):
        assert f'<tg-emoji emoji-id="{emoji_id}">{glyph}</tg-emoji>' in decorated
    assert f'<tg-emoji emoji-id="{inbox_id}">📥</tg-emoji>' in decorated
    assert premium_icons.plain_html(decorated) == requested

    from aiogram.types import InputRichBlockSectionHeading, RichTextCustomEmoji
    block = InputRichBlockSectionHeading(text=requested, size=1)
    rich_parts = premium_icons.premiumize_rich_blocks([block], 42)[0].text
    custom_parts = [part for part in rich_parts if isinstance(part, RichTextCustomEmoji)]
    assert [part.alternative_text for part in custom_parts] == list(requested)
    assert [part.custom_emoji_id for part in custom_parts] == [*substitute_ids, inbox_id]


def test_settings_panel_buttons_are_decorated_by_shared_markup_path(monkeypatch):
    from saver.settings import saver_settings_view
    from core.ui import wzgram_markup

    enable(monkeypatch)
    _, markup = saver_settings_view(5, False)
    decorated = wzgram_markup(markup, bot_id=42)
    buttons = [button for row in decorated.inline_keyboard for button in row]

    # Registry-backed glyphs become custom button icons, with the glyph removed
    # from the label to avoid displaying it twice.
    assert buttons[1].icon_custom_emoji_id == premium_icons.emoji_id_for('📊')
    assert buttons[1].text == 'Usage Stats'
    assert buttons[2].icon_custom_emoji_id == premium_icons.emoji_id_for('🗑')
    assert buttons[2].text == 'Dump Chat Settings'
    assert all(button.icon_custom_emoji_id for button in buttons[1:])
    # 📜 uses the verified 📋 artwork while the label keeps Unicode on fallback.
    assert buttons[0].icon_custom_emoji_id == premium_icons.emoji_id_for('📋')
    assert buttons[0].text == 'Command List'
    assert all(button.icon_custom_emoji_id for button in buttons)


def test_settings_command_sends_premium_markup_through_shared_sender(monkeypatch):
    from types import SimpleNamespace
    from core import menus, ui
    from database.db import db
    from tests.harness import FakeMsg, run

    enable(monkeypatch)
    captured = {}
    class FakeWzgramClient:
        me = SimpleNamespace(id=42)
        async def send_message(self, chat_id, text, **kwargs):
            captured.update(chat_id=chat_id, text=text, **kwargs)
            return True

    monkeypatch.setattr(db, 'is_user_exist', lambda uid: _async_value(True)())
    monkeypatch.setattr(db, 'check_premium', lambda uid: _async_value(False)())
    monkeypatch.setattr(ui, 'is_wzgram_client', lambda client: True)
    client = FakeWzgramClient()
    message = FakeMsg('/settings', uid=5, client=client)
    run(menus.render_settings(message, 5, edit=False))
    sent_markup = captured['reply_markup']
    assert sent_markup.inline_keyboard[0][0].text == 'Command List'
    assert sent_markup.inline_keyboard[0][0].icon_custom_emoji_id == premium_icons.emoji_id_for('📋')
    assert sent_markup.inline_keyboard[1][0].text == 'Usage Stats'
    assert sent_markup.inline_keyboard[1][0].icon_custom_emoji_id == premium_icons.emoji_id_for('📊')
    assert sent_markup.inline_keyboard[1][0].callback_data == 'user_stats_btn'


def _async_value(value):
    async def result(*args, **kwargs):
        return value
    return result


def test_retry_only_confirmed_emoji_bad_request(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
    enable(monkeypatch)
    calls = []
    class FakeBot:
        async def send_message(self, **kw):
            calls.append(kw)
            if len(calls) == 1:
                raise TelegramBadRequest(method=None, message='BUTTON_ICON_INVALID')
            return True
    async def call(factory):
        return await factory(FakeBot())
    monkeypatch.setattr(botapi, 'colored', lambda: True)
    monkeypatch.setattr(botapi, 'call', call)
    assert harness.run(botapi.send_text(5, 'hi', keyboard()))
    assert len(calls) == 2
    assert calls[0]['reply_markup'].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[0]['reply_markup'].inline_keyboard[0][0].text == 'Confirm'
    assert calls[1]['reply_markup'].inline_keyboard[0][0].icon_custom_emoji_id is None
    assert calls[1]['reply_markup'].inline_keyboard[0][0].text == '✅ Confirm'
    assert calls[1]['reply_markup'].inline_keyboard[1][0].icon_custom_emoji_id is None
    assert not botapi._premium_icon_rejected(TelegramNetworkError(method=None, message='emoji invalid'))
    assert not botapi._premium_icon_rejected(TelegramBadRequest(method=None, message='chat not found'))


def test_wzgram_buttons_get_default_icons_and_plain_fallback(monkeypatch):
    from types import SimpleNamespace
    from core import ui
    enable(monkeypatch)
    kb = keyboard()
    decorated = ui.wzgram_markup(kb, bot_id=42)
    assert decorated.inline_keyboard[0][0].text == "Confirm"
    assert decorated.inline_keyboard[0][0].callback_data == "yes"
    assert decorated.inline_keyboard[0][0].icon_custom_emoji_id == "5774022692642492953"
    assert decorated.inline_keyboard[0][1].icon_custom_emoji_id == "5271604874419647061"

    calls = []
    async def operation(markup):
        calls.append(markup)
        if len(calls) == 1:
            raise RuntimeError("BUTTON_ICON_INVALID")
        return "sent"

    client = SimpleNamespace(me=SimpleNamespace(id=42))
    result = harness.run(ui._wzgram_markup_call(client, operation, kb))
    assert result == "sent" and len(calls) == 2
    assert calls[0].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[1].inline_keyboard[0][0].icon_custom_emoji_id is None
    assert calls[1].inline_keyboard[0][0].text == "✅ Confirm"
    assert calls[1].inline_keyboard[0][0].callback_data == "yes"
    assert not premium_icons.allowed_bot(42)  # avoid retrying rejected IDs this run
    assert ui.wzgram_markup(kb, bot_id=42).inline_keyboard[0][0].icon_custom_emoji_id is None


def test_rich_and_ephemeral_botapi_paths_retry_with_unicode_fallback(monkeypatch):
    from pyrogram.types import InlineKeyboardButton as Button, InlineKeyboardMarkup
    enable(monkeypatch)
    kb = InlineKeyboardMarkup([[Button("✅ Site", url="https://example.com")]])
    calls = []

    class FakeBot:
        async def send_rich_message(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                from aiogram.exceptions import TelegramBadRequest
                raise TelegramBadRequest(method=None, message="BUTTON_ICON_INVALID")
            return type("Sent", (), {"message_id": 123})()

        async def send_message(self, **kwargs):
            calls.append(kwargs)
            if kwargs["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id:
                from aiogram.exceptions import TelegramBadRequest
                raise TelegramBadRequest(method=None, message="BUTTON_ICON_INVALID")
            return type("Sent", (), {"message_id": 124})()

    async def call(factory):
        return await factory(FakeBot())

    monkeypatch.setattr(botapi, "enabled", lambda: True)
    monkeypatch.setattr(botapi, "call", call)
    monkeypatch.setattr(botapi, "try_call", lambda factory, default=None: call(factory))
    assert harness.run(botapi.send_rich_html(5, "<b>Menu</b>", kb)) == 123
    assert calls[0]["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[1]["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id is None

    premium_icons.reset_runtime()
    monkeypatch.setattr(botapi, "EPHEMERAL_REPLIES", True)
    assert harness.run(botapi.ephemeral(-5, 7, "Menu", kb)) is True
    assert calls[2]["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[3]["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id is None
    assert calls[3]["reply_markup"].inline_keyboard[0][0].text == "✅ Site"


def test_html_emoji_rendering_preserves_markup_and_unicode_fallback(monkeypatch):
    from core import ui
    enable(monkeypatch)
    original = "<b>✅ Ready</b> <code>🔥 literal</code> <tg-emoji emoji-id=\"999\">🌟</tg-emoji>"
    decorated = premium_icons.premiumize_html(original, 42)
    assert '<b><tg-emoji emoji-id="5774022692642492953">✅</tg-emoji> Ready</b>' in decorated
    assert "<code>🔥 literal</code>" in decorated
    assert '<tg-emoji emoji-id="999">🌟</tg-emoji>' in decorated
    assert premium_icons.plain_html(decorated).find("✅ Ready") >= 0
    assert premium_icons.has_premium_html(decorated)
    assert not ui._premium_rejected(RuntimeError("chat not found"))
    assert ui._premium_rejected(RuntimeError("Unsupported start tag tg-emoji"))


def test_registry_contains_fiona_and_user_sources_and_valid_ids():
    sources = {record["source"] for record in premium_icons.REGISTRY}
    assert {
        "fiona_registry", "fiona_custom_pack", "fiona_rijif", "fiona_summon",
        "fiona_nyxa", "news_emoji", "user_news_list", "user_telegram_ios_list",
        "user_telegram_android_list",
    } <= sources
    assert len(premium_icons.REGISTRY) == 957
    assert premium_icons.emoji_id_for("🍔") == "5875271289605722323"
    assert premium_icons.emoji_id_for("🛜") == "5967432491684860012"
    assert all(record["id"].isascii() and record["id"].isdigit()
               and 0 < int(record["id"]) < 2**63 for record in premium_icons.REGISTRY)


def test_shared_wzgram_send_decorates_body_and_falls_back(monkeypatch):
    from types import SimpleNamespace
    from core import ui
    enable(monkeypatch)
    calls = []

    async def operation(markup, body):
        calls.append((markup, body))
        if len(calls) == 1:
            raise RuntimeError("Unsupported start tag tg-emoji")
        return "sent"

    client = SimpleNamespace(me=SimpleNamespace(id=42))
    result = harness.run(ui._wzgram_markup_call(
        client, operation, keyboard(),
        text='<b>✅ Ready</b> <tg-emoji emoji-id="999">🌟</tg-emoji>'))
    assert result == "sent" and len(calls) == 2
    assert "<tg-emoji" in calls[0][1]
    assert calls[1][1] == "<b>✅ Ready</b> 🌟"
    assert calls[0][0].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[1][0].inline_keyboard[0][0].icon_custom_emoji_id is None


def test_rich_doc_classic_fallback_still_decorates_body(monkeypatch):
    from core import rich, ui
    from core.rich import Doc
    from tests.harness import FakeClient

    enable(monkeypatch)
    client = FakeClient()
    client.me.id = 42
    monkeypatch.setattr(botapi, "enabled", lambda: False)
    monkeypatch.setattr(rich, "_wzgram_rich_enabled", lambda _client: False)
    monkeypatch.setattr(ui, "is_wzgram_client", lambda _client: True)

    assert harness.run(rich.send(client, 5, Doc("💎", "Guide")))
    call = client.called("send_message")[-1]
    assert "<tg-emoji" in call[1][1]


def test_non_wzgram_classic_card_decorates_html_and_keeps_unicode_on_rejection(monkeypatch):
    from types import SimpleNamespace
    from core import rich, ui
    from core.rich import Doc

    enable(monkeypatch)
    monkeypatch.setattr(botapi, "enabled", lambda: False)
    monkeypatch.setattr(rich, "_wzgram_rich_enabled", lambda _client: False)
    monkeypatch.setattr(ui, "is_wzgram_client", lambda _client: False)
    bodies = []

    class LegacyClient:
        me = SimpleNamespace(id=42)
        async def send_message(self, chat_id, body, **kwargs):
            bodies.append(body)
            if len(bodies) == 1:
                raise RuntimeError('Unsupported start tag "tg-emoji"')
            return SimpleNamespace(id=88)

    assert harness.run(rich.send(LegacyClient(), 5, Doc("💎", "Guide"))) == 88
    assert "<tg-emoji" in bodies[0]
    assert "💎" in bodies[1] and "<tg-emoji" not in bodies[1]
    assert not premium_icons.allowed_bot(42)


def test_structured_rich_blocks_use_custom_emoji_and_fall_back(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest
    from aiogram.types import InputRichBlockSectionHeading, RichTextCustomEmoji

    enable(monkeypatch)
    heading = InputRichBlockSectionHeading(text="💎 Videl · Guide", size=1)
    decorated = premium_icons.premiumize_rich_blocks([heading], 42)
    icon = decorated[0].text[0]
    assert isinstance(icon, RichTextCustomEmoji)
    assert icon.custom_emoji_id == premium_icons.emoji_id_for("💎")
    assert icon.alternative_text == "💎"

    calls = []

    class FakeBot:
        async def send_rich_message(self, **kwargs):
            calls.append(kwargs["rich_message"].blocks)
            if len(calls) == 1:
                raise TelegramBadRequest(method=None, message="CUSTOM_EMOJI_INVALID")
            return object()

    async def call(factory):
        return await factory(FakeBot())

    monkeypatch.setattr(botapi, "enabled", lambda: True)
    monkeypatch.setattr(botapi, "call", call)
    assert harness.run(botapi.send_rich(5, [heading]))
    assert isinstance(calls[0][0].text[0], RichTextCustomEmoji)
    assert calls[1][0].text == "💎 Videl · Guide"
    assert not premium_icons.allowed_bot(42)


def test_global_transport_adds_icons_to_all_actionable_markup_and_falls_back(monkeypatch):
    from types import SimpleNamespace
    from core import premium_transport

    enable(monkeypatch)
    original = InlineKeyboardMarkup([[Button("Help", callback_data="help")]])
    calls = []

    class Sender:
        me = SimpleNamespace(id=42, is_bot=True)

        async def send_message(self, chat_id, text, reply_markup=None):
            calls.append((text, reply_markup))
            if len(calls) == 1:
                raise RuntimeError("BUTTON_ICON_INVALID")
            return True

    wrapped = premium_transport._wrap_method(Sender.send_message)
    assert harness.run(wrapped(Sender(), 5, "Hello", reply_markup=original)) is True

    premium_id = premium_icons.emoji_id_for("❓")
    assert calls[0][1].inline_keyboard[0][0].text == "Help"
    assert calls[0][1].inline_keyboard[0][0].icon_custom_emoji_id == premium_id
    assert calls[1][1].inline_keyboard[0][0].icon_custom_emoji_id is None
    assert calls[1][1].inline_keyboard[0][0].text == "❓ Help"
    assert original.inline_keyboard[0][0].icon_custom_emoji_id is None
    assert not premium_icons.allowed_bot(42)


def test_global_pyrogram_transport_adds_custom_entities_and_preserves_code_as_unicode(monkeypatch):
    from pyrogram import enums, raw, utils
    from tests.harness import FakeClient
    from core.premium_transport import install_pyrogram_premium_emoji

    enable(monkeypatch)
    assert install_pyrogram_premium_emoji()
    client = FakeClient()
    client.me.id = 42
    parsed = harness.run(utils.parse_text_entities(
        client, "x <code>💎</code> ✅", enums.ParseMode.HTML, None))

    assert parsed["message"] == "x 💎 ✅"
    entities = parsed["entities"]
    custom = [entity for entity in entities if isinstance(entity, raw.types.MessageEntityCustomEmoji)]
    code = [entity for entity in entities if isinstance(entity, raw.types.MessageEntityCode)]
    assert len(code) == 1 and (code[0].offset, code[0].length) == (2, 2)
    assert len(custom) == 1
    assert (custom[0].offset, custom[0].length, custom[0].document_id) == (
        5, 1, int(premium_icons.emoji_id_for("✅")))
    assert premium_icons.allowed_bot(42)


def test_transport_retries_only_emoji_rejections_with_unicode(monkeypatch):
    from pyrogram import enums, raw, utils
    from tests.harness import FakeClient
    from core import premium_transport

    enable(monkeypatch)
    client = FakeClient()
    client.me.id = 42
    sent = []

    class Sender:
        me = client.me
        async def send(self, text):
            parsed = await utils.parse_text_entities(client, text, enums.ParseMode.DISABLED, None)
            sent.append(parsed)
            if len(sent) == 1:
                raise RuntimeError("CUSTOM_EMOJI_INVALID")
            return parsed

    wrapped_send = premium_transport._wrap_method(Sender.send)
    result = harness.run(wrapped_send(Sender(), "💎 ✅"))
    assert result["message"] == "💎 ✅"
    assert len(sent) == 2
    custom = [entity for entity in sent[0]["entities"]
              if isinstance(entity, raw.types.MessageEntityCustomEmoji)]
    assert [(entity.offset, entity.length, entity.document_id) for entity in custom] == [
        (0, 2, int(premium_icons.emoji_id_for("💎"))),
        (3, 1, int(premium_icons.emoji_id_for("✅"))),
    ]
    assert not sent[1]["entities"]
    assert not premium_icons.allowed_bot(42)


def test_text_custom_emoji_rejection_retries_plain_html(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest
    enable(monkeypatch)
    calls = []

    class FakeBot:
        async def send_message(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                raise TelegramBadRequest(method=None, message='Unsupported start tag "tg-emoji"')
            return True

    async def call(factory):
        return await factory(FakeBot())

    monkeypatch.setattr(botapi, 'colored', lambda: True)
    monkeypatch.setattr(botapi, 'call', call)
    assert harness.run(botapi.send_text(
        5, '<b>✅ Ready</b> <tg-emoji emoji-id="999">🌟</tg-emoji>'))
    assert len(calls) == 2
    assert '<tg-emoji' in calls[0]['text']
    assert calls[1]['text'] == '<b>✅ Ready</b> 🌟'
    assert not premium_icons.allowed_bot(42)


def test_botapi_shared_ephemeral_and_rich_html_render_text(monkeypatch):
    enable(monkeypatch)
    calls = []

    class FakeBot:
        async def send_rich_message(self, **kwargs):
            calls.append(kwargs)
            if len(calls) == 1:
                from aiogram.exceptions import TelegramBadRequest
                raise TelegramBadRequest(method=None, message="Unsupported start tag tg-emoji")
            return type("Sent", (), {"message_id": 900})()

    async def call(factory):
        return await factory(FakeBot())

    monkeypatch.setattr(botapi, "enabled", lambda: True)
    monkeypatch.setattr(botapi, "call", call)
    monkeypatch.setattr(botapi, "try_call", lambda factory, default=None: call(factory))
    assert harness.run(botapi.send_rich_html(5, "<b>✅ Hello</b>")) == 900
    assert "<tg-emoji" in calls[0]["rich_message"].html
    assert calls[1]["rich_message"].html == "<b>✅ Hello</b>"


def test_edit_retry_and_no_network_retry(monkeypatch):
    from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
    enable(monkeypatch)
    calls = []
    class FakeBot:
        async def edit_message_text(self, **kw):
            calls.append(kw)
            if len(calls) == 1:
                raise TelegramBadRequest(method=None, message='custom emoji invalid')
            return True
        async def send_message(self, **kw):
            calls.append(kw)
            raise TelegramNetworkError(method=None, message='connection lost')
    async def call(factory):
        return await factory(FakeBot())
    monkeypatch.setattr(botapi, 'colored', lambda: True)
    monkeypatch.setattr(botapi, 'call', call)
    assert harness.run(botapi.edit_text(5, 8, 'hi', keyboard()))
    assert len(calls) == 2 and calls[0]['reply_markup'].inline_keyboard[0][0].icon_custom_emoji_id
    assert calls[1]['reply_markup'].inline_keyboard[0][0].icon_custom_emoji_id is None
    calls.clear()
    assert not harness.run(botapi.send_text(5, 'hi', keyboard()))
    assert len(calls) == 1
