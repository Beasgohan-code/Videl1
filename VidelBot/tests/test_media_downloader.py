"""Focused tests for metadata-first media downloader UX and safety helpers."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

from pyrogram import filters

# The downloader helper tests do not need MongoDB/plugin persistence. Avoid loading
# every bot module just to exercise these pure inspection and UI helpers.
_plugin_manager_stub = None
if "core.plugin_manager" not in sys.modules:
    _plugin_manager_stub = ModuleType("core.plugin_manager")
    _plugin_manager_stub.plugin_enabled = lambda _name: True
    _plugin_manager_stub.plugin_filter = lambda _name: filters.create(lambda *_args: True)
    sys.modules["core.plugin_manager"] = _plugin_manager_stub
try:
    from plugins.media_downloader import plugin as media
finally:
    if _plugin_manager_stub is not None:
        sys.modules.pop("core.plugin_manager", None)


def test_url_cleanup_and_nsfw_detection():
    assert media._clean_url("Please check https://example.com/movie.mp4).") == "https://example.com/movie.mp4"
    assert media._clean_url("magnet:?xt=urn:btih:" + "a" * 40 + "&tr=https://tracker.example/announce").startswith("magnet:")
    assert media._is_nsfw("https://www.xvideos.com/video/123")
    assert media._is_nsfw("https://reddit.com/r/example", {"tags": ["explicit"]})
    assert media._is_nsfw("https://video.example/watch", {"age_limit": 18})
    assert media._is_nsfw("https://video.example/watch", {"age_restricted": True})
    assert media._is_nsfw("https://video.example/watch", {"title": "Viewer discretion 18+"})
    assert not media._is_nsfw("https://example.com/video.mp4", {"title": "A nature documentary"})


def test_rich_transport_accepts_only_media_workflow_callbacks():
    from core import rich as rich_transport

    for callback in (
        "md:adult:a1b2c3d4e5", "md:premium:a1b2c3d4e5",
        "md:quality:a1b2c3d4e5:2", "md:size:a1b2c3d4e5:0.5",
        "md:download:a1b2c3d4e5", "md:torrent:a1b2c3d4e5",
        "md:file:a1b2c3d4e5:12", "md:page:a1b2c3d4e5:1",
    ):
        assert rich_transport.SAFE_CALLBACKS.match(callback), callback
    assert not rich_transport.SAFE_CALLBACKS.match("md:download:../../etc/passwd")


def test_magnet_parser_normalizes_infohash_and_drops_user_supplied_trackers():
    infohash = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
    parsed = media._parse_magnet(
        f"magnet:?xt=urn:btih:{infohash}&dn=Example%20torrent&tr=http%3A%2F%2F127.0.0.1%2Fannounce"
    )
    assert parsed["hash"] == infohash
    assert parsed["title"] == "Example torrent"
    assert "tr=" not in parsed["url"]
    assert media._parse_magnet("magnet:?xt=urn:btih:bad") is None


def test_private_telegram_link_parser_returns_channel_and_message_ids():
    assert media._parse_telegram_message_link("https://t.me/c/2194103865/121358") == (
        -1002194103865, 121358, True
    )
    assert media._parse_telegram_message_link("https://t.me/examplechannel/121358") == (
        "@examplechannel", 121358, False
    )
    assert media._parse_telegram_message_link("https://example.com/c/2194103865/121358") is None


def test_media_preview_recognizes_pyrogram_private_chat_enum():
    private_enum = SimpleNamespace(chat=SimpleNamespace(type=media.enums.ChatType.PRIVATE))
    private_value = SimpleNamespace(chat=SimpleNamespace(type=media.enums.ChatType.PRIVATE.value))
    group = SimpleNamespace(chat=SimpleNamespace(type=media.enums.ChatType.GROUP))

    assert media._is_private_chat(private_enum)
    assert media._is_private_chat(private_value)
    assert not media._is_private_chat(group)
    assert not media._is_private_chat(SimpleNamespace(chat=None))


def test_instagram_preview_errors_offer_public_link_guidance_without_access_bypass():
    copy = media._preview_failure_message("https://www.instagram.com/share/JX7as50qC")

    assert "direct link to a public post or Reel" in copy
    assert "Private, login-required, or removed content isn't supported" in copy
    assert "access restrictions aren't bypassed" in copy


def test_private_telegram_post_requires_membership_and_rejects_protected_media():
    async def run_case(protected=False, member_status="member"):
        source = SimpleNamespace(
            empty=False,
            has_protected_content=protected,
            chat=SimpleNamespace(id=-1002194103865, has_protected_content=False),
            document=SimpleNamespace(file_name="clip.mp4", file_size=1024, duration=0),
            caption="A public clip",
        )

        class Client:
            async def get_chat_member(self, chat_id, user_id):
                assert chat_id == -1002194103865 and user_id == 55
                return SimpleNamespace(status=member_status)

            async def get_messages(self, chat_id, message_id):
                assert chat_id == -1002194103865 and message_id == 121358
                return source

        return await media._inspect_telegram_message(
            Client(), "https://t.me/c/2194103865/121358", 55
        )

    metadata = asyncio.run(run_case())
    assert metadata["kind"] == "telegram"
    assert metadata["size"] == 1024
    assert metadata["telegram_message_id"] == 121358
    try:
        asyncio.run(run_case(protected=True))
    except LookupError as exc:
        assert "protected" in str(exc)
    else:
        raise AssertionError("protected Telegram media must not be downloaded")
    try:
        asyncio.run(run_case(member_status="left"))
    except LookupError as exc:
        assert "member" in str(exc)
    else:
        raise AssertionError("non-member must not retrieve a private Telegram post")


def test_preview_size_labels_and_plan_choices():
    assert media._display_bytes(0) == "Unknown"
    assert media._display_bytes(1536 * 1024) == "1.5 MB"
    assert media._display_bytes(3 * 1024**3) == "3.0 GB"
    assert media._size_choices(2.0) == [0.5, 1.0, 2.0]
    assert media._size_choices(8.0) == [0.5, 1.0, 2.0, 5.0, 8.0]
    assert media._size_choices(100.0) == [0.5, 1.0, 2.0, 5.0, 100.0]


def test_ytdlp_metadata_offers_best_public_formats_and_filters_drm(monkeypatch):
    class YoutubeDL:
        def __init__(self, options):
            assert options["noplaylist"] is True
            assert options["no_cache_dir"] is True

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

        def extract_info(self, url, download=False):
            assert url == "https://video.example/watch"
            assert download is False
            return {
                "title": "Public clip",
                "extractor_key": "Example",
                "duration": 91,
                "age_limit": 18,
                "formats": [
                    {"format_id": "720", "url": "https://cdn.example/720", "protocol": "https",
                     "height": 720, "vcodec": "avc1", "acodec": "none", "filesize_approx": 500},
                    {"format_id": "1080", "url": "https://cdn.example/1080", "protocol": "https",
                     "height": 1080, "vcodec": "avc1", "acodec": "aac", "filesize": 1000},
                    {"format_id": "drm", "url": "https://cdn.example/drm", "protocol": "https",
                     "height": 2160, "vcodec": "avc1", "acodec": "aac", "has_drm": True},
                ],
            }

    monkeypatch.setitem(sys.modules, "yt_dlp", SimpleNamespace(YoutubeDL=YoutubeDL))
    metadata = media._yt_dlp_probe_sync("https://video.example/watch")
    assert metadata["title"] == "Public clip"
    assert [item["label"] for item in metadata["formats"]] == ["1080p", "720p"]
    assert metadata["formats"][1]["selector"] == "720+bestaudio"
    assert metadata["age_limit"] == 18


def test_adult_terms_are_shown_and_approval_is_explicit_and_user_bound():
    session = {"nsfw": True, "kind": "direct", "qualities": ["original"]}
    copy = media._preview_doc(session, True).classic()
    assert "confirm you are 18+" in copy
    assert "accept responsibility" in copy
    assert "Videl does not verify ownership" in copy
    assert "Never download illegal, non-consensual, or exploitative content" in copy

    media._record_adult_consent(session, 123, now=456.0)
    assert session["adult_confirmed"] is True
    assert session["adult_confirmed_by"] == 123
    assert session["adult_confirmed_at"] == 456.0
    assert session["adult_terms_version"] == media.ADULT_TERMS_VERSION
    accepted = media._preview_doc(session, True).classic()
    assert "Terms accepted for this preview" in accepted


def test_download_command_alias_is_registered():
    source = Path(media.__file__).read_text(encoding="utf-8")
    assert 'filters.command(["media", "download"])' in source
    assert "`/download <link>`" in source


def test_torrent_preview_requires_legal_acknowledgement_before_metadata_fetch():
    session = {
        "kind": "torrent", "title": "Example torrent", "provider": "qBittorrent 5.1.4+",
        "category": "BitTorrent", "qualities": ["Choose torrent file"], "size": 0,
        "torrent_metadata_ready": False, "torrent_terms_accepted": False,
    }
    card = media._preview_doc(session, False).classic()
    assert "legally entitled to access and download it" in card
    assert "No torrent metadata is fetched until you approve these terms" in card
    button = media._preview_buttons("a1b2c3d4e5", session, False).inline_keyboard[0][0]
    assert button.callback_data == "md:torrent:a1b2c3d4e5"

    media._record_torrent_consent(session, 55, now=123.0)
    assert session["torrent_terms_accepted"] is True
    assert session["torrent_terms_by"] == 55
    assert session["torrent_terms_at"] == 123.0


def test_preview_controls_gate_nsfw_and_offer_quality():
    nsfw = {"nsfw": True, "kind": "direct", "qualities": ["original"]}
    original = getattr(media.config, "MAIN_BOT_USERNAME", "")
    try:
        media.config.MAIN_BOT_USERNAME = ""
        blocked = media._preview_buttons("a1b2c3d4e5", nsfw, False).inline_keyboard[0][0]
        assert blocked.callback_data == "md:premium:a1b2c3d4e5"
        assert blocked.text == "💎 Premium info"
        assert media._preview_buttons("a1b2c3d4e5", nsfw, True).inline_keyboard[0][0].callback_data == "md:adult:a1b2c3d4e5"
    finally:
        media.config.MAIN_BOT_USERNAME = original


def test_premium_button_uses_main_bot_deep_link_when_configured():
    original = getattr(media.config, "MAIN_BOT_USERNAME", "")
    try:
        media.config.MAIN_BOT_USERNAME = "videlmainbot"
        button = media._premium_button("a1b2c3d4e5")
        assert button.url == "https://t.me/videlmainbot?start=premium"
    finally:
        media.config.MAIN_BOT_USERNAME = original

    regular = {"nsfw": False, "kind": "stream", "qualities": ["best", "720p"]}
    buttons = media._preview_buttons("a1b2c3d4e5", regular, False)
    assert [button.text for row in buttons.inline_keyboard for button in row] == ["🎞 best", "🎞 720p"]
    assert [button.callback_data for row in buttons.inline_keyboard for button in row] == [
        "md:quality:a1b2c3d4e5:0", "md:quality:a1b2c3d4e5:1"
    ]
