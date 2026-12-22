import ast
import asyncio
import html
import importlib.util
import re
from pathlib import Path
from types import SimpleNamespace

from pyrogram.enums import ButtonStyle
from pyrogram.types import InlineKeyboardMarkup


_WORKER_ROOT = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara"
_HELPER_PATH = _WORKER_ROOT / "helper" / "rich_ui.py"
_SPEC = importlib.util.spec_from_file_location("manager_worker_rich_ui", _HELPER_PATH)
_RICH_UI = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_RICH_UI)


def _load_pagination_function(module_names):
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "get_paginated_buttons"
    )
    label_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "module_button_label"
    )
    help_button_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "help_button"
    )
    module_icon_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "module_button_icon"
    )
    icon_rules = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_HELP_MODULE_ICON_RULES" for target in node.targets)
    )
    default_icons = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_HELP_DEFAULT_ICONS" for target in node.targets)
    )
    label_map = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "_MODULE_BUTTON_LABELS" for target in node.targets)
    )
    namespace = {
        "LOADED_MODULES": {name: "" for name in module_names},
        "_MODULE_BUTTON_LABELS": ast.literal_eval(label_map.value),
        "_HELP_MODULE_ICON_RULES": ast.literal_eval(icon_rules.value),
        "_HELP_DEFAULT_ICONS": ast.literal_eval(default_icons.value),
        "InlineKeyboardMarkup": InlineKeyboardMarkup,
        "colored_button": _RICH_UI.colored_button,
    }
    isolated = ast.Module(
        body=[label_function, icon_rules, default_icons, module_icon_function, help_button_function, function],
        type_ignores=[],
    )
    exec(compile(isolated, "Manager pagination test", "exec"), namespace)
    return namespace["get_paginated_buttons"]


def _load_start_copy_helpers():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    helpers = [
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in {"format_uptime", "default_start_body"}
    ]
    namespace = {"html": html, "rich_image": lambda url: f"<img src=\"{url}\" />" if url else ""}
    exec(compile(ast.Module(body=helpers, type_ignores=[]), "Manager start copy tests", "exec"), namespace)
    return namespace


def test_telegram_button_url_validator_rejects_malformed_configured_links():
    valid = _RICH_UI.is_valid_button_url
    for value in (
        "https://t.me/example_support", "https://t.me/+invite_code", "http://example.com/help",
    ):
        assert valid(value), value
    for value in (
        "", "@example_support", "https://", "https://t.me/with spaces",
        "https://user:pass@example.com", "javascript:alert(1)", "https://example.com:99999",
    ):
        assert not valid(value), value


def test_manager_welcome_is_compact_spaced_and_uses_live_details():
    helpers = _load_start_copy_helpers()
    assert helpers["format_uptime"](90061) == "1d 1h"
    assert helpers["format_uptime"](-2) == "0s"

    body = helpers["default_start_body"](
        '<a href="tg://user?id=42">Ari</a>',
        '<a href="tg://user?id=99">Videl</a>',
        "https://example.com/welcome.jpg",
        "1d 1h&<",
        57,
    )
    assert '<img src="https://example.com/welcome.jpg" /><br><br>' in body
    assert "<p><b>Hey, <a href=\"tg://user?id=42\">Ari</a></b> 👋<br>" in body
    assert "I'm <a href=\"tg://user?id=99\">Videl</a> — your versatile group-management assistant.</p>" in body
    assert "<blockquote><b>What I can do</b><br>" in body
    assert "01 · Seamless group management<br>" in body
    assert "02 · Powerful moderation tools<br>" in body
    assert "03 · Welcomes and community features<br>" in body
    assert "04 · Music, media, and fun</blockquote>" in body
    assert "<p><i>Online · <code>1d 1h&amp;&lt;</code> · 57 tools ready</i></p>" in body
    assert "Nobara" not in body and "ExampleBot" not in body

    rich_html, fallback_html = _RICH_UI.rich_screen(
        "Welcome to BEAST.GOHAN", body,
        note="Your groups, made easier.",
        quote="Tap Commands below to explore modules and commands.",
        footer="BEAST.GOHAN · /help", profile_name="BEAST.GOHAN",
    )
    assert "<h1>Welcome to BEAST.GOHAN</h1>" in rich_html
    assert "<blockquote>Your groups, made easier.</blockquote>" in rich_html
    assert "<blockquote>Tap Commands below to explore modules and commands.</blockquote>" in rich_html
    assert "01 · Seamless group management" in fallback_html


def test_user_visible_music_and_version_copy_avoids_upstream_brand():
    music_source = (_WORKER_ROOT / "modules" / "music.py").read_text(encoding="utf-8")
    music_tree = ast.parse(music_source)
    help_assignment = next(
        node for node in music_tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "__help__" for target in node.targets)
    )
    help_copy = ast.literal_eval(help_assignment.value)
    alive_source = (_WORKER_ROOT / "modules" / "alive.py").read_text(encoding="utf-8")
    assert "Nobara" not in help_copy
    assert "Music Studio" in help_copy
    assert "Videl" not in help_copy
    assert "Worker build" in alive_source
    assert 'f"🧬 Nobara' not in alive_source


def test_start_handler_skips_fake_spinner_and_keeps_owner_custom_message():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    start = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "start_cmd"
    )
    assert not any(
        isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sleep"
        for node in ast.walk(start)
    )
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "format_start_message"
        for node in ast.walk(start)
    )
    assert "start_picture = str(start_settings.get(\"start_pic\")" in source
    assert 'picture += "<br><br>"' in source
    assert "small_caps=bool(start_message)" in source


def test_restart_notice_uses_the_clone_profile_name():
    source = (_WORKER_ROOT / "admin" / "git.py").read_text(encoding="utf-8")
    assert "bot_display_name(app)" in source
    assert "is restarting" in source
    assert "Videl Manager is restarting" not in source


def test_worker_screens_use_clone_profile_name_with_safe_fallbacks():
    assert _RICH_UI.bot_display_name(SimpleNamespace(
        me=SimpleNamespace(first_name="BEAST.GOHAN 𖤍", username="beastgohanbot")
    )) == "BEAST.GOHAN 𖤍"
    assert _RICH_UI.bot_display_name(SimpleNamespace(
        me=SimpleNamespace(first_name="Beast", last_name="Gohan 𖤍", username="beastgohanbot")
    )) == "Beast Gohan 𖤍"
    assert _RICH_UI.bot_display_name(SimpleNamespace(
        me=SimpleNamespace(first_name="", username="beastgohanbot")
    )) == "beastgohanbot"
    assert _RICH_UI.bot_display_name(SimpleNamespace(me=None), fallback="Videl Worker") == "Videl Worker"


def test_clone_start_template_escapes_user_values_and_preserves_owner_html():
    user = SimpleNamespace(
        first_name="A < B", last_name="Last &", id=987, username="name<&",
        mention=lambda style: '<a href="tg://user?id=987">A &lt; B</a>',
    )
    bot = SimpleNamespace(mention=lambda style: '<a href="https://t.me/clone">@clone</a>')
    rendered = _RICH_UI.format_start_message(
        "<b>Nobara says hi {mention}</b> · {first} {last} {id} @{username} {bot_mention} {unknown}",
        user,
        bot,
    )
    assert rendered == (
        '<b>Videl Manager says hi <a href="tg://user?id=987">A &lt; B</a></b> · '
        "A &lt; B Last &amp; 987 @name&lt;&amp; "
        '<a href="https://t.me/clone">@clone</a> {unknown}'
    )
    fallback = _RICH_UI.format_start_message(
        "{bot_mention}", user, SimpleNamespace(first_name="Beast", last_name="Gohan")
    )
    assert fallback == "Beast Gohan"


def _load_main_menu_buttons(support_link="https://example.com", owner_id=123, username="example_bot"):
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "get_main_menu_buttons"
    )
    help_button_function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "help_button"
    )
    namespace = {
        "InlineKeyboardMarkup": InlineKeyboardMarkup,
        "colored_button": _RICH_UI.colored_button,
        "is_valid_button_url": _RICH_UI.is_valid_button_url,
        "re": re,
        "log": SimpleNamespace(warning=lambda *_args, **_kwargs: None),
        "config": SimpleNamespace(SUPPORT_CHAT_LINK=support_link, OWNER_ID=owner_id),
        "app": SimpleNamespace(me=SimpleNamespace(username=username)),
    }
    exec(compile(ast.Module(body=[help_button_function, function], type_ignores=[]), "Manager main menu test", "exec"), namespace)
    return namespace["get_main_menu_buttons"]


def test_help_and_main_menu_button_labels_are_all_small_caps():
    pages = _load_pagination_function([f"module_{index}" for index in range(18)])
    main_menu = _load_main_menu_buttons()
    keyboards = (pages(), pages(page=2), main_menu())

    for keyboard in keyboards:
        for row in keyboard.inline_keyboard:
            for button in row:
                assert button.text == _RICH_UI.small_caps(button.text)


def test_main_menu_omits_malformed_support_urls_and_invalid_usernames():
    buttons = _load_main_menu_buttons(support_link="javascript:alert(1)", owner_id=0, username="bad username")()
    labels = [button.text for row in buttons.inline_keyboard for button in row]
    assert not any("sᴜᴘᴘᴏʀᴛ" in label for label in labels)
    assert not any("ᴀᴅᴅ ᴍᴇ" in label for label in labels)


def test_main_menu_hides_unconfigured_support_and_owner_links():
    buttons = _load_main_menu_buttons(support_link="https://t.me/", owner_id=0, username="examplebot")()
    labels = [button.text for row in buttons.inline_keyboard for button in row]

    assert "ᴀᴅᴅ ᴍᴇ ᴛᴏ ʏᴏᴜʀ ɢʀᴏᴜᴘ" in labels
    assert "ᴄᴏᴍᴍᴀɴᴅꜱ" in labels
    assert not any("sᴜᴘᴘᴏʀᴛ" in label for label in labels)
    assert not any("ᴏᴡɴᴇʀ" in label for label in labels)


def test_clone_worker_buttons_use_small_caps_and_explicit_colors():
    button = _RICH_UI.colored_button("Continue", callback_data="continue", style="success")

    assert button.callback_data == "continue"
    assert button.text == "ᴄᴏɴᴛɪɴᴜᴇ"
    assert button.style == ButtonStyle.SUCCESS
    assert _RICH_UI.colored_button("Help", callback_data="help").style == ButtonStyle.PRIMARY


def test_all_supported_clone_buttons_receive_catalog_icons_and_unicode_fallbacks():
    from pyrogram.types import InlineKeyboardButton

    original = InlineKeyboardMarkup([[
        InlineKeyboardButton("Help", callback_data="help"),
        InlineKeyboardButton("Open Link", url="https://example.com"),
        InlineKeyboardButton("✅ Confirm", callback_data="confirm"),
    ]])
    decorated = _RICH_UI.premium_button_markup(original)
    buttons = decorated.inline_keyboard[0]
    assert [button.icon_custom_emoji_id for button in buttons] == [
        _RICH_UI._PREMIUM_EMOJI_IDS["❓"],
        _RICH_UI._PREMIUM_EMOJI_IDS["🔗"],
        _RICH_UI._PREMIUM_EMOJI_IDS["✅"],
    ]
    assert [button.text for button in buttons] == ["Help", "Open Link", "Confirm"]
    assert [button.text for button in original.inline_keyboard[0]] == [
        "Help", "Open Link", "✅ Confirm",
    ]

    fallback = _RICH_UI._keyboard_without_premium_icons(decorated)
    assert [button.icon_custom_emoji_id for button in fallback.inline_keyboard[0]] == [None, None, None]
    assert [button.text for button in fallback.inline_keyboard[0]] == [
        "❓ Help", "🔗 Open Link", "✅ Confirm",
    ]
    assert [button.callback_data for button in fallback.inline_keyboard[0]] == [
        "help", None, "confirm",
    ]


def test_short_status_note_uses_html_blockquote_and_readable_body():
    rendered = _RICH_UI.note_html("Settings saved", "Your welcome message is now active.")

    assert rendered == (
        "<blockquote><b>ꜱᴇᴛᴛɪɴɢꜱ ꜱᴀᴠᴇᴅ</b><br>"
        "Your welcome message is now active.</blockquote>"
    )
    assert _RICH_UI._html_parse_mode(SimpleNamespace(_client=object())) == _RICH_UI.ParseMode.HTML
    assert _RICH_UI._html_parse_mode(SimpleNamespace()) == "HTML"
    assert _RICH_UI.note_html("Warning", "<b>literal</b> & safe") == (
        "<blockquote><b>ᴡᴀʀɴɪɴɢ</b><br>&lt;b&gt;literal&lt;/b&gt; &amp; safe</blockquote>"
    )


def test_buttons_use_custom_emoji_icons_with_unicode_fallback():
    button = _RICH_UI.colored_button("✨ Explore", callback_data="explore", style="success")
    markup = InlineKeyboardMarkup([[button]])
    fallback = _RICH_UI._keyboard_without_premium_icons(markup)

    assert button.icon_custom_emoji_id == "5325547803936572038"
    assert button.text == "ᴇxᴘʟᴏʀᴇ"
    assert fallback.inline_keyboard[0][0].icon_custom_emoji_id is None
    assert fallback.inline_keyboard[0][0].text == "✨ ᴇxᴘʟᴏʀᴇ"

    info = _RICH_UI.colored_button("ℹ️ About", callback_data="about")
    assert info.icon_custom_emoji_id == _RICH_UI._PREMIUM_EMOJI_IDS["ℹ"]
    assert info.text == "ᴀʙᴏᴜᴛ"


def test_duplicate_icon_only_actions_get_distinct_relevant_icons_and_readable_labels():
    from pyrogram.types import InlineKeyboardButton

    original = InlineKeyboardMarkup([
        [InlineKeyboardButton("🗑️", callback_data="delete:first")],
        [InlineKeyboardButton("🗑️", callback_data="delete:second")],
        [InlineKeyboardButton("🗑️", callback_data="delete:third")],
    ])
    decorated = _RICH_UI.premium_button_markup(original)
    buttons = [button for row in decorated.inline_keyboard for button in row]

    assert len({button.icon_custom_emoji_id for button in buttons}) == 3
    assert [button.text for button in buttons] == ["Delete", "Delete", "Delete"]
    assert [button.callback_data for button in buttons] == [
        "delete:first", "delete:second", "delete:third",
    ]
    fallback = _RICH_UI._keyboard_without_premium_icons(decorated)
    labels = [button.text for row in fallback.inline_keyboard for button in row]
    assert len(set(labels)) == 3
    assert all(label.endswith("Delete") for label in labels)


def test_start_handler_sends_one_polished_screen_without_fake_animation_or_cached_media():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    start_handler = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "start_cmd"
    )
    calls = [node for node in ast.walk(start_handler) if isinstance(node, ast.Call)]
    assert not any(
        isinstance(node.func, ast.Attribute) and node.func.attr == "reply_cached_media"
        for node in calls
    )
    assert not any(
        isinstance(node.func, ast.Attribute) and node.func.attr in {"edit_text", "delete"}
        for node in calls
    )
    assert not any(
        isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "asyncio"
        and node.func.attr == "sleep"
        for node in calls
    )
    assert sum(isinstance(node.func, ast.Name) and node.func.id == "reply_rich" for node in calls) == 1
    assert "default_start_body(\n            user_mention," in source
    assert 'f"Welcome to {bot_name}" if not start_message else f"{bot_name} · Home"' in source
    assert 'note="Your groups, made easier." if not start_message else None' in source
    assert 'quote="Tap Commands below to explore modules and commands." if not start_message else None' in source
    assert "preserve_profile_name_in_body=not bool(start_message)" in source


def test_help_callback_navigation_acknowledges_queries_and_handles_stale_buttons():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    functions = {
        node.name: node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef)
    }
    for name in (
        "show_help_menu", "show_module_search_help", "handle_help_callback",
        "handle_pagination_callback", "handle_home_callback", "handle_main_menu_callback",
    ):
        calls = [node for node in ast.walk(functions[name]) if isinstance(node, ast.Call)]
        assert any(
            isinstance(node.func, ast.Attribute)
            and node.func.attr == "answer"
            and isinstance(node.func.value, ast.Name)
            and node.func.value.id == "query"
            for node in calls
        ), name
    assert "That tool is no longer available" in source
    assert "That page is unavailable" in source


def test_main_menu_uses_commands_and_removes_explore_and_find_buttons():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")

    assert 'help_button("Commands", icon="📄", callback_data="yumeko_help"' in source
    assert 'colored_button("ℹ️ About", callback_data="about"' in source
    assert 'colored_button("✨ Explore tools"' not in source
    assert 'colored_button("🔎 Find a tool"' not in source
    assert "bot_name = bot_display_name(app)" in source
    assert 'f"{bot_name} · Home"' in source
    assert 'footer=f"{bot_name} · /help"' in source
    assert "Tap Commands to browse the command list." in source
    assert "Manager ·" not in source
    assert "your clone" not in source


def test_about_hides_external_source_and_related_bots_but_contacts_admin():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")

    assert 'callback_data="about"' in source
    assert "Beast Gohan" in source
    assert "Contact admin for source" in source
    assert "source_code" not in source
    assert "github.com/Beasgohan-code/Videl1" not in source
    assert "Maki Zenin" not in source
    assert "Mikasa Ackerman" not in source


def test_search_query_parser_preserves_start_help_deep_link():
    assert _RICH_UI.parse_help_query(["/help", "welcome", "text"]) == "welcome text"
    assert _RICH_UI.parse_help_query(["start", "help"]) == ""
    assert _RICH_UI.parse_help_query(["/start@ManagerBot", "help"]) == ""
    assert _RICH_UI.parse_help_query(["help", "help"]) == "help"


def test_module_search_matches_names_and_stylized_help_with_multiple_terms():
    help_by_name = {
        "welcome": "𝖦𝗋𝖾𝖾𝗍 𝗇𝖾𝗐 𝗎𝗌𝖾𝗋𝗌 𝗐𝗂𝗍𝗁 𝗐𝖾𝗅𝖼𝗈𝗆𝖾 𝗍𝖾𝗑𝗍.",
        "anti_flood": "Slow down repeated messages.",
        "afk": "Away from keyboard status.",
    }

    assert _RICH_UI.filter_module_names(help_by_name, help_by_name, "welcome users") == ["welcome"]
    assert _RICH_UI.filter_module_names(help_by_name, help_by_name, "anti flood") == ["anti_flood"]
    assert _RICH_UI.filter_module_names(help_by_name, help_by_name, "not a module") == []


def test_module_pagination_has_colored_search_close_and_correct_global_indexes():
    names = [f"module_{index:02}" for index in range(20)]
    get_buttons = _load_pagination_function(names)

    first_page = get_buttons()
    last_page = get_buttons(page=2)

    assert first_page.inline_keyboard[0][0].callback_data == "help_0_1"
    assert first_page.inline_keyboard[0][0].style == ButtonStyle.SUCCESS
    assert all(len(row) <= 2 for row in first_page.inline_keyboard)
    assert first_page.inline_keyboard[-2][0].callback_data == "area_2"
    assert first_page.inline_keyboard[-2][0].style == ButtonStyle.PRIMARY
    assert first_page.inline_keyboard[-1][0].callback_data == "search_help"
    assert first_page.inline_keyboard[-1][0].style == ButtonStyle.PRIMARY
    assert first_page.inline_keyboard[-1][1].style == ButtonStyle.DANGER
    icon_ids = {
        button.icon_custom_emoji_id
        for row in first_page.inline_keyboard for button in row
    }
    assert len(icon_ids) >= 5
    assert all(icon_id for icon_id in icon_ids)
    fallback = _RICH_UI._keyboard_without_premium_icons(first_page)
    for decorated_row, fallback_row in zip(first_page.inline_keyboard, fallback.inline_keyboard):
        for decorated, plain in zip(decorated_row, fallback_row):
            glyph = _RICH_UI._PREMIUM_EMOJI_BY_ID[str(decorated.icon_custom_emoji_id)]
            assert plain.text.startswith(f"{glyph} ")
    assert last_page.inline_keyboard[0][0].callback_data == "help_15_2"
    assert last_page.inline_keyboard[-2][0].callback_data == "area_1"
    assert last_page.inline_keyboard[-2][0].style == ButtonStyle.DEFAULT


def test_single_page_module_list_has_no_dead_next_button():
    get_buttons = _load_pagination_function(["welcome"])
    markup = get_buttons()

    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "area_2" not in callbacks
    assert "search_help" in callbacks


def test_module_button_names_are_humanized_without_changing_callback_ids():
    markup = _load_pagination_function(["afk", "mics", "music", "social_media_downloader"])()
    buttons = [button for row in markup.inline_keyboard for button in row]
    assert [button.text for button in buttons[:4]] == [
        _RICH_UI.small_caps("AFK"),
        _RICH_UI.small_caps("Lyrics"),
        _RICH_UI.small_caps("Music Studio"),
        _RICH_UI.small_caps("Social Downloader"),
    ]
    assert [button.callback_data for button in buttons[:4]] == [
        "help_0_1", "help_1_1", "help_2_1", "help_3_1",
    ]


def test_rich_screen_has_rich_and_classic_quote_callouts():
    rich_html, fallback_html = _RICH_UI.rich_screen(
        "Manager · Help",
        '<img src="https://example.com/help.png" /><p>Choose a module.</p><ul><li>Moderation</li></ul>',
        note="Browse your tools.",
        quote="Need a hand?",
    )

    assert "<h1>Manager · Help</h1>" in rich_html
    default_title, _ = _RICH_UI.rich_screen(None, "")
    assert "<h1>Videl Manager</h1>" in default_title
    assert "Nobara" not in default_title
    branded, branded_fallback = _RICH_UI.rich_screen(
        "Nobara Help", "<p>Nobara is ready.</p>", note="Using Nobara", quote="Nobara tools"
    )
    assert "Nobara" not in branded + branded_fallback
    assert "Videl Manager" in branded
    escaped_rich, _ = _RICH_UI.rich_screen("Manager & Friends", "")
    assert "<h1>Manager &amp; Friends</h1>" in escaped_rich
    clone_screen, clone_fallback = _RICH_UI.rich_screen(
        "BEAST.GOHAN · Home", "Welcome.", footer="BEAST.GOHAN · /help"
    )
    assert "<h1>BEAST.GOHAN · Home</h1>" in clone_screen
    assert "BEAST.GOHAN · /help" in clone_screen + clone_fallback
    profile_named, profile_named_fallback = _RICH_UI.rich_screen(
        "Nobara · Home", "<p>Nobara internals stay hidden.</p>",
        footer="Nobara · /help", profile_name="Nobara",
    )
    assert "<h1>Nobara · Home</h1>" in profile_named
    assert "Nobara · /help" in profile_named + profile_named_fallback
    assert "Videl Manager internals stay hidden." in profile_named_fallback
    profile_mention, profile_mention_fallback = _RICH_UI.rich_screen(
        "Welcome to Nobara", '<p>I\'m <a href="tg://user?id=99">Nobara</a>.</p>',
        profile_name="Nobara", preserve_profile_name_in_body=True,
    )
    assert 'I\'m <a href="tg://user?id=99">Nobara</a>.' in profile_mention + profile_mention_fallback
    assert "✨" not in rich_html and "✨" not in fallback_html
    assert "<blockquote>Need a hand?</blockquote>" in rich_html
    assert "<blockquote>Browse your tools.</blockquote>" in rich_html
    assert "<aside>" not in rich_html
    assert "<blockquote>Browse your tools.</blockquote>" in fallback_html
    assert "Videl Manager · /help" in rich_html + fallback_html
    assert "<hr/>" in rich_html
    assert "• Moderation" in fallback_html
    assert '<a href="https://example.com/help.png">View image</a>' in fallback_html
    assert "<ul>" not in fallback_html


def test_premium_emoji_markup_keeps_unicode_fallback_and_skips_code():
    markup = _RICH_UI.premium_emoji_markup(
        "✨ Ready <code>🔎</code> <blockquote>🛡️ Protected</blockquote>"
    )

    assert '<tg-emoji emoji-id="5325547803936572038">✨</tg-emoji>' in markup
    assert "<code>🔎</code>" in markup
    assert '<tg-emoji emoji-id="5251203410396458957">🛡️</tg-emoji>' in markup


def test_clone_worker_uses_the_supplied_premium_emoji_catalog():
    assert _RICH_UI._PREMIUM_EMOJI_IDS["🍔"] == "5875271289605722323"
    assert _RICH_UI._PREMIUM_EMOJI_IDS["🔎"] == "5874960879434338403"
    assert _RICH_UI._PREMIUM_EMOJI_IDS["⬇"] == "5406745015365943482"


def test_premium_ui_falls_back_to_unicode_for_bots_that_reject_custom_emoji():
    class Message:
        _client = SimpleNamespace(me=SimpleNamespace(id=787878))

        def __init__(self):
            self.calls = []

        async def reply_text(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            if kwargs.get("rich_text") or (args and "<tg-emoji" in args[0]):
                raise RuntimeError("CUSTOM_EMOJI_INVALID")
            return "sent with unicode fallback"

    message = Message()
    rich_html, fallback_html = _RICH_UI.rich_screen(
        "Tools", "<p>Ready ✨</p>", quote="Choose a tool."
    )
    markup = InlineKeyboardMarkup([[
        _RICH_UI.colored_button("✨ Explore", callback_data="explore")
    ]])
    try:
        result = asyncio.run(_RICH_UI.reply_rich(
            message, rich_html, fallback_html, reply_markup=markup
        ))

        assert result == "sent with unicode fallback"
        assert len(message.calls) == 3
        assert "tg-emoji" not in message.calls[-1][0][0]
        assert message.calls[-1][1]["reply_markup"].inline_keyboard[0][0].text == "✨ ᴇxᴘʟᴏʀᴇ"
    finally:
        _RICH_UI._UNSUPPORTED_PREMIUM_BOTS.discard(787878)


def test_reply_rich_can_preserve_normal_case_for_readability():
    class Message:
        _client = SimpleNamespace(me=SimpleNamespace(id=787879))

        def __init__(self):
            self.calls = []

        async def reply_text(self, *args, **kwargs):
            self.calls.append((args, kwargs))
            if kwargs.get("rich_text"):
                raise RuntimeError("RICH_MESSAGE_INVALID")
            return args[0]

    message = Message()
    rich_html, fallback_html = _RICH_UI.rich_screen("Videl Manager · Home", "Welcome, Ari.<br>Ready.")
    result = asyncio.run(_RICH_UI.reply_rich(
        message, rich_html, fallback_html, small_caps=False
    ))

    assert result == fallback_html
    assert "Videl Manager · Home" in result
    assert "ᴠɪᴅᴇʟ ᴍᴀɴᴀɢᴇʀ" not in result
    assert "Welcome, Ari." in result


def test_small_caps_markup_styles_labels_and_leaves_prose_and_code_readable():
    rendered = _RICH_UI.small_caps_markup(
        "<h1>Manager &amp; Help</h1><p><b>Status:</b> Ready to go.</p>"
        "<blockquote>Use /help for a guide.</blockquote><code>/ban</code>"
        "<p>𝖣𝖾𝖼𝗈𝗋𝖺𝗍𝗂𝗏𝖾 𝖴𝗇𝗂𝖼𝗈𝖽𝖾</p>"
    )

    assert "<h1>ᴍᴀɴᴀɢᴇʀ &amp; ʜᴇʟᴘ</h1>" in rendered
    assert "<b>ꜱᴛᴀᴛᴜꜱ:</b> Ready to go." in rendered
    assert "<blockquote>Use /help for a guide.</blockquote>" in rendered
    assert "<code>/ban</code>" in rendered
    assert "<p>Decorative Unicode</p>" in rendered


def test_module_help_markdown_is_escaped_and_formatted():
    rendered = _RICH_UI.help_html("**Admin**: use `/<kick>`")

    assert "<b>Admin</b>" in rendered
    assert "<code>/&lt;kick&gt;</code>" in rendered


def test_plain_multiline_command_output_gets_rich_headings_tables_and_lists():
    table = _RICH_UI.rich_command_markup("System status\nUsers: 12\nGroups: 4")
    listing = _RICH_UI.rich_command_markup("Backup contents\n- users.json\n- settings.json")
    prose = _RICH_UI.rich_command_markup("Action complete\nYour settings are now active.")

    assert table == (
        "<h2>System status</h2>\n"
        '<table border="1"><tr><th>Field</th><th>Value</th></tr>'
        "<tr><td>Users</td><td>12</td></tr><tr><td>Groups</td><td>4</td></tr></table>"
    )
    assert listing == "<h2>Backup contents</h2>\n<ul><li>users.json</li><li>settings.json</li></ul>"
    assert prose == "<h2>Action complete</h2>\n<p>Your settings are now active.</p>"
    assert _RICH_UI.rich_command_markup("**already formatted**\nKeep Markdown") is None
    assert _RICH_UI.rich_command_markup("A < B\nKeep literal text") is None


def test_premium_text_entity_injection_uses_utf16_offsets_and_skips_code():
    from pyrogram import raw

    bot_id = 818181
    client = SimpleNamespace(me=SimpleNamespace(id=bot_id, is_bot=True))
    marker = _RICH_UI._ACTIVE_PREMIUM_BOT.set(None)
    try:
        output = _RICH_UI._augment_premium_entities(
            client,
            {"message": "A 😀 ✨ code 🔎", "entities": [raw.types.MessageEntityCode(offset=8, length=4)]},
            raw.types,
        )
        entities = output["entities"]
        emoji_entities = [entity for entity in entities if "CustomEmoji" in type(entity).__name__]
        assert [(entity.offset, entity.document_id) for entity in emoji_entities] == [
            (5, int(_RICH_UI._PREMIUM_EMOJI_IDS["✨"])),
        ]
        assert _RICH_UI._ACTIVE_PREMIUM_BOT.get() == bot_id
    finally:
        _RICH_UI._ACTIVE_PREMIUM_BOT.reset(marker)
