"""Pure helper tests for the manager-clone public downloader."""
import ast
import asyncio
import ipaddress
import logging
import re
import socket
import sys
from pathlib import Path
from urllib.parse import urlsplit

from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


_SOURCE = (Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" /
           "modules" / "social_media_downloader.py")
_TREE = ast.parse(_SOURCE.read_text(encoding="utf-8"))
_NODES = [
    node for node in _TREE.body
    if (isinstance(node, ast.FunctionDef) and node.name in {
        "_clean_url", "_safe_public_url", "_is_adult", "_format_choices", "_download_command"
    }) or (isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and target.id in {"NSFW_RE", "ADULT_HOSTS", "URL_RE"}
        for target in node.targets
    ))
]
_HELPERS = {"asyncio": asyncio, "ipaddress": ipaddress, "re": re, "socket": socket,
            "sys": sys, "urlsplit": urlsplit}
exec(compile(ast.Module(body=_NODES, type_ignores=[]), str(_SOURCE), "exec"), _HELPERS)

_RICH_SOURCE = _SOURCE.parents[1] / "helper" / "rich_ui.py"
_RICH_TREE = ast.parse(_RICH_SOURCE.read_text(encoding="utf-8"))
_RICH_NODES = [node for node in _RICH_TREE.body if isinstance(node, ast.FunctionDef)
               and node.name in {"is_valid_button_url", "sanitize_button_urls",
                                 "_keyboard_without_url_buttons", "_button_url_rejected"}]
_RICH_HELPERS = {"InlineKeyboardMarkup": InlineKeyboardMarkup, "re": re,
                 "urlsplit": urlsplit, "_PREMIUM_BUTTON_LOG": logging.getLogger("test.rich")}
exec(compile(ast.Module(body=_RICH_NODES, type_ignores=[]), str(_RICH_SOURCE), "exec"), _RICH_HELPERS)


def test_outgoing_button_sanitizer_removes_invalid_urls_and_can_retry_without_links():
    valid = _RICH_HELPERS["is_valid_button_url"]
    assert valid("https://example.com/path?q=ok")
    assert not valid("https://example.com/%zz")
    markup = InlineKeyboardMarkup([
        [InlineKeyboardButton("Bad", url="https://"),
         InlineKeyboardButton("Good", url="https://example.com/path?q=ok")],
        [InlineKeyboardButton("Callback", callback_data="continue")],
    ])
    cleaned = _RICH_HELPERS["sanitize_button_urls"](markup)
    assert [[button.text for button in row] for row in cleaned.inline_keyboard] == [["Good"], ["Callback"]]
    fallback = _RICH_HELPERS["_keyboard_without_url_buttons"](markup)
    assert [[button.text for button in row] for row in fallback.inline_keyboard] == [["Callback"]]
    assert _RICH_HELPERS["_button_url_rejected"](RuntimeError("400 BUTTON_URL_INVALID"))


def test_downloader_rejects_invalid_and_private_initial_urls():
    valid = _HELPERS["_safe_public_url"]
    assert valid("https://video.example/watch") == "https://video.example/watch"
    assert valid("https://1.1.1.1/file.mp4") == "https://1.1.1.1/file.mp4"
    for value in ("javascript:alert(1)", "https://", "https://user:pass@example.com/a",
                  "http://127.0.0.1/file", "http://169.254.169.254/latest", "ftp://example.com/a"):
        try:
            valid(value)
        except ValueError:
            pass
        else:
            raise AssertionError(f"unsafe URL accepted: {value}")


def test_downloader_quality_picker_excludes_drm_and_caps_choices():
    choices = _HELPERS["_format_choices"]({"formats": [
        {"height": 360, "vcodec": "avc1"},
        {"height": 720, "vcodec": "avc1"},
        {"height": 2160, "vcodec": "avc1", "has_drm": True},
    ]})
    assert choices[0]["label"] == "Best · up to 720p"
    assert all("2160" not in choice["label"] for choice in choices)
    assert all("has_drm!=true" in choice["selector"] for choice in choices)
    assert len(choices) <= 7
    audio = _HELPERS["_format_choices"]({"formats": [{"acodec": "aac", "vcodec": "none"}]})
    assert audio == [{"label": "Best available", "selector": "bestaudio/best", "height": 0}]


def test_downloader_classifies_age_limited_content_and_cleans_shared_url_text():
    adult = _HELPERS["_is_adult"]
    assert adult({"age_limit": 18}, "https://video.example/watch")
    assert adult({"title": "Explicit clip"}, "https://video.example/watch")
    assert adult({}, "https://sub.xvideos.com/watch")
    assert not adult({"title": "Nature documentary"}, "https://video.example/watch")
    assert _HELPERS["_clean_url"]("download https://video.example/a.mp4).") == "https://video.example/a.mp4"


def test_public_downloader_commands_are_in_main_and_group_command_menus():
    command_file = _SOURCE.parents[3] / "core" / "commands.py"
    source = command_file.read_text(encoding="utf-8")
    assert '("download", "📥 Preview and download public media by link")' in source
    assert '("media", "📥 Alias for /download")' in source
    assert source.count('(\"download\", \"📥 Preview and download public media by link\")') == 2


def test_ytdlp_commands_disable_local_state_and_limit_playlist_and_size():
    selector = _HELPERS["_format_choices"]({"formats": [
        {"height": 720, "vcodec": "avc1"},
    ]})[0]["selector"]
    command = _HELPERS["_download_command"](
        "https://video.example/watch", selector, "/tmp/media.%(ext)s", 1024**3,
    )
    assert "--ignore-config" in command and "--no-cookies" in command
    assert "--no-cache-dir" in command and "--no-playlist" in command
    assert command[command.index("--max-filesize") + 1] == str(1024**3)
    assert command[-1] == "https://video.example/watch"
