import ast
import importlib.util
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
    namespace = {
        "LOADED_MODULES": {name: "" for name in module_names},
        "HELP_CATEGORIES": _RICH_UI.HELP_CATEGORIES,
        "filter_modules_by_category": _RICH_UI.filter_modules_by_category,
        "InlineKeyboardMarkup": InlineKeyboardMarkup,
        "colored_button": _RICH_UI.colored_button,
    }
    isolated = ast.Module(body=[function], type_ignores=[])
    exec(compile(isolated, "Manager pagination test", "exec"), namespace)
    return namespace["get_paginated_buttons"]


def test_help_categories_resolve_stylized_module_names_and_cover_other_modules():
    labels = [
        "𝖠𝖽𝗆𝗂𝗇",
        "𝖠𝗇𝗂𝗆𝖾 𝖲𝖼𝗁𝖾𝖽𝗎𝗅𝖾",
        "𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝖾𝗋",
        "𝖠𝗅𝗂𝗏𝖾",
        "𝖥𝗂𝗅𝗍𝖾𝗋𝗌",
        "𝖦𝗋𝖾𝖾𝗍𝗂𝗇𝗀𝗌",
        "𝖩𝗈𝗂𝗇 𝖱𝖾𝗊𝗎𝖾𝗌𝗍",
        "𝖱𝖾𝗏𝖾𝗋𝗌𝖾 𝖲𝖾𝖺𝗋𝖼𝗁",
        "𝖲𝗍𝗂𝖼𝗄𝖾𝗋𝗌",
        "𝖳𝖺𝗀 𝖠𝗅𝗅",
        "𝖶𝗋𝗂𝗍𝖾",
        "𝖲𝗎𝗋𝗉𝗋𝗂𝗌𝖾 𝖬𝗈𝖽𝗎𝗅𝖾",
    ]

    assert _RICH_UI.filter_modules_by_category(labels, "moderation") == sorted(
        [labels[0], labels[4], labels[5], labels[6]]
    )
    assert _RICH_UI.filter_modules_by_category(labels, "entertainment") == [labels[1]]
    assert _RICH_UI.filter_modules_by_category(labels, "media") == sorted(
        [labels[2], labels[7], labels[8], labels[10]]
    )
    assert _RICH_UI.filter_modules_by_category(labels, "utilities") == [labels[3]]
    assert _RICH_UI.filter_modules_by_category(labels, "group") == [labels[9]]
    assert _RICH_UI.filter_modules_by_category(labels, "other") == [labels[11]]
    assert _RICH_UI.filter_modules_by_category(labels, "all") == sorted(labels)


def test_bot_display_name_prefers_clone_identity_and_has_fallbacks():
    assert _RICH_UI.bot_display_name(SimpleNamespace(
        me=SimpleNamespace(first_name="Summon Character", username="summonbot")
    )) == "Summon Character"
    assert _RICH_UI.bot_display_name(SimpleNamespace(
        me=SimpleNamespace(first_name="", username="summonbot")
    )) == "summonbot"
    assert _RICH_UI.bot_display_name(SimpleNamespace(me=None), fallback="My Bot") == "My Bot"


def _load_main_menu_buttons():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "get_main_menu_buttons"
    )
    namespace = {
        "InlineKeyboardMarkup": InlineKeyboardMarkup,
        "colored_button": _RICH_UI.colored_button,
        "config": SimpleNamespace(SUPPORT_CHAT_LINK="https://example.com", OWNER_ID=123),
        "app": SimpleNamespace(me=SimpleNamespace(username="example_bot")),
    }
    exec(compile(ast.Module(body=[function], type_ignores=[]), "Manager main menu test", "exec"), namespace)
    return namespace["get_main_menu_buttons"]


def test_help_and_main_menu_button_labels_are_all_small_caps():
    pages = _load_pagination_function([f"module_{index}" for index in range(18)])
    main_menu = _load_main_menu_buttons()
    keyboards = (pages(), pages(page=2), main_menu())

    for keyboard in keyboards:
        for row in keyboard.inline_keyboard:
            for button in row:
                assert button.text == _RICH_UI.small_caps(button.text)


def test_clone_worker_buttons_use_small_caps_and_explicit_colors():
    button = _RICH_UI.colored_button("Continue", callback_data="continue", style="success")

    assert button.callback_data == "continue"
    assert button.text == "ᴄᴏɴᴛɪɴᴜᴇ"
    assert button.style == ButtonStyle.SUCCESS
    assert _RICH_UI.colored_button("Help", callback_data="help").style == ButtonStyle.PRIMARY


def test_start_handler_does_not_send_a_cross_bot_cached_media_id():
    source = (_WORKER_ROOT / "__main__.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    start_handler = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "start_cmd"
    )
    media_calls = [
        node for node in ast.walk(start_handler)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "reply_cached_media"
    ]

    assert media_calls == []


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
    assert first_page.inline_keyboard[-2][0].callback_data == "area_2"
    assert first_page.inline_keyboard[-1][0].callback_data == "search_help"
    assert first_page.inline_keyboard[-1][0].style == ButtonStyle.PRIMARY
    assert first_page.inline_keyboard[-1][1].style == ButtonStyle.DANGER
    assert last_page.inline_keyboard[0][0].callback_data == "help_15_2"
    assert last_page.inline_keyboard[-2][0].callback_data == "area_1"


def test_single_page_module_list_has_no_dead_next_button():
    get_buttons = _load_pagination_function(["welcome"])
    markup = get_buttons()

    callbacks = [button.callback_data for row in markup.inline_keyboard for button in row]
    assert "area_2" not in callbacks
    assert "search_help" in callbacks


def test_rich_screen_has_rich_and_classic_quote_callouts():
    rich_html, fallback_html = _RICH_UI.rich_screen(
        "Manager · Help",
        '<img src="https://example.com/help.png" /><p>Choose a module.</p><ul><li>Moderation</li></ul>',
        note="Browse your tools.",
        quote="Need a hand?",
    )

    assert "<h1>Manager · Help</h1>" in rich_html
    escaped_rich, _ = _RICH_UI.rich_screen("Manager & Friends", "")
    assert "<h1>Manager &amp; Friends</h1>" in escaped_rich
    assert "<aside>Need a hand?</aside>" in rich_html
    assert "<blockquote>Browse your tools.</blockquote>" in fallback_html
    assert "• Moderation" in fallback_html
    assert '<a href="https://example.com/help.png">View image</a>' in fallback_html
    assert "<ul>" not in fallback_html


def test_small_caps_markup_keeps_entities_and_code_readable():
    rendered = _RICH_UI.small_caps_markup("<p>Manager &amp; Help</p><code>/ban</code>")

    assert "ᴍᴀɴᴀɢᴇʀ &amp; ʜᴇʟᴘ" in rendered
    assert "<code>/ban</code>" in rendered


def test_module_help_markdown_is_escaped_and_formatted():
    rendered = _RICH_UI.help_html("**Admin**: use `/<kick>`")

    assert "<b>Admin</b>" in rendered
    assert "<code>/&lt;kick&gt;</code>" in rendered
