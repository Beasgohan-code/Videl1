"""Regression tests for per-clone Manager dashboard configuration."""
from __future__ import annotations

import ast
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOT_SETTINGS = ROOT / "filestore" / "main_bot" / "plugins" / "bot_settings.py"
DASHBOARD = ROOT / "filestore" / "main_bot" / "plugins" / "my_bots.py"
ENGINE = ROOT / "filestore" / "worker_bot" / "engine.py"


def _load_validators():
    tree = ast.parse(BOT_SETTINGS.read_text(encoding="utf-8"))
    names = {"validate_nobara_support_link", "valid_nobara_session_string"}
    nodes = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {node.name for node in nodes} == names
    namespace = {"re": re}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(BOT_SETTINGS), "exec"), namespace)
    return namespace


def test_manager_support_link_accepts_https_and_clear_but_rejects_unsafe_forms():
    validate = _load_validators()["validate_nobara_support_link"]
    assert validate("https://t.me/example_support") == "https://t.me/example_support"
    assert validate(" 0 ") == ""
    for value in (
        "http://example.com/support", "https://user:pass@example.com", "https://",
        "https://localhost/support", "https://127.0.0.1/support", "https://example.com/path with spaces",
        "https://example.com/" + "a" * 600,
    ):
        try:
            validate(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe support link accepted: {value!r}")


def test_session_string_is_bounded_and_rejects_whitespace_or_markup():
    valid = _load_validators()["valid_nobara_session_string"]
    assert valid("A" * 350)
    assert not valid("A" * 39)
    assert not valid("A" * 4097)
    assert not valid("A" * 100 + "\n" + "B" * 100)
    assert not valid("<code>" + "A" * 350 + "</code>")


def test_dashboard_exposes_manager_settings_without_rendering_session_secret():
    dashboard = DASHBOARD.read_text(encoding="utf-8")
    for callback in ("nobara_music_session_", "nobara_support_link_"):
        assert callback in dashboard
    assert '"Session stored · encrypted"' in dashboard
    assert '"nobara_music_session_encrypted") else "Not configured"' in dashboard
    assert '"Manager control room"' in dashboard
    assert '.details("Technical & security details", technical)' in dashboard
    assert 'styled_button("↗ Open clone"' in dashboard
    assert 'styled_button("📋 Copy @username"' in dashboard

    settings = BOT_SETTINGS.read_text(encoding="utf-8")
    assert "is_encryption_enabled()" in settings
    assert "encrypted = encrypt_token(value)" in settings
    assert "await message.delete()" in settings
    assert 'update_setting(bot_id, "nobara_support_link", value)' in settings


def test_dashboard_uses_safe_rich_callbacks_for_native_message_edits():
    rich_source = (ROOT / "core" / "rich.py").read_text(encoding="utf-8")
    tree = ast.parse(rich_source)
    assignment = next(
        node for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "SAFE_CALLBACKS" for target in node.targets)
    )
    callbacks = re.compile(ast.literal_eval(assignment.value.args[0]))
    for callback in (
        "nobara_music_session_123", "nobara_support_link_123", "restart_nobara_123",
        "startcfg_123", "xown_123", "toggle_bot_123",
    ):
        assert callbacks.match(callback), callback


def test_manager_dashboard_quotes_user_facing_cards_and_keeps_worker_controls():
    dashboard = DASHBOARD.read_text(encoding="utf-8")
    assert '.quote(rich.esc("Choose a control below.' in dashboard
    assert '.details("Technical & security details"' in dashboard
    assert 'callback_data=f"nobara_music_session_{bot_id}"' in dashboard
    assert 'callback_data=f"nobara_support_link_{bot_id}"' in dashboard
    assert 'callback_data=f"restart_nobara_{bot_id}"' in dashboard
    assert 'callback_data=f"toggle_bot_{bot_id}"' in dashboard
    manager = dashboard[dashboard.index("async def _manager_dashboard"):dashboard.index("@Client.on_callback_query", dashboard.index("async def _manager_dashboard"))]
    assert re.search(r'\[styled_button\("🔴 Stop worker".*?styled_button\("♻ Restart & apply"', manager, re.S)
    assert re.search(r'\[styled_button\("🗑 Delete clone".*?styled_button\("↩ My bots"', manager, re.S)


def test_worker_decrypts_only_the_clone_session_and_passes_support_link():
    engine = ENGINE.read_text(encoding="utf-8")
    assert 'worker_settings.get("nobara_music_session_encrypted")' in engine
    assert 'decrypt_token(encrypted_music_session)' in engine
    assert 'environment["NOBARA_MUSIC_SESSION"] = music_session' in engine
    assert 'environment["NOBARA_SUPPORT_CHAT_LINK"] = support_link' in engine
    assert "redacted_values.append(music_session)" in engine
    assert "redacted_values.append(support_link)" in engine
