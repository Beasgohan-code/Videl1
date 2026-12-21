"""Focused Nobara music checks that do not import the main bot's plugin tree."""
import ast
import importlib.util
import re
import sys
import types
from pathlib import Path

import pytest
from pyrogram.enums import ButtonStyle
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup


MUSIC_PATH = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "music.py"


@pytest.fixture

def music_module(monkeypatch):
    class FakeApp:
        def on_message(self, *_args, **_kwargs):
            return lambda function: function

        def on_callback_query(self, *_args, **_kwargs):
            return lambda function: function

    package = types.ModuleType("Nobara")
    package.__path__ = []
    package.app = FakeApp()
    helper_package = types.ModuleType("Nobara.helper")
    helper_package.__path__ = []
    rich_ui = types.ModuleType("Nobara.helper.rich_ui")
    style_map = {
        "default": ButtonStyle.DEFAULT,
        "primary": ButtonStyle.PRIMARY,
        "success": ButtonStyle.SUCCESS,
        "danger": ButtonStyle.DANGER,
    }

    def colored_button(text, *, callback_data=None, url=None, user_id=None, style="primary"):
        return InlineKeyboardButton(
            text=text, callback_data=callback_data, url=url, user_id=user_id,
            style=style_map[style],
        )

    rich_ui.colored_button = colored_button
    rich_ui.bot_display_name = lambda _app: "Test Music Bot"
    rich_ui.edit_rich = lambda *args, **kwargs: None
    rich_ui.reply_rich = lambda *args, **kwargs: None
    rich_ui.rich_image = lambda value: value
    rich_ui.rich_screen = lambda *args, **kwargs: ("<b>test</b>", "test")
    fake_config = types.ModuleType("config")
    fake_config.config = types.SimpleNamespace(COMMAND_PREFIXES=["/"])

    for name, module in {
        "Nobara": package,
        "Nobara.helper": helper_package,
        "Nobara.helper.rich_ui": rich_ui,
        "config": fake_config,
    }.items():
        monkeypatch.setitem(sys.modules, name, module)

    worker_root = str(MUSIC_PATH.parents[2])
    monkeypatch.syspath_prepend(worker_root)
    spec = importlib.util.spec_from_file_location("nobara_music_under_test", MUSIC_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_track_has_stable_callback_safe_identity_and_save_button(music_module):
    track = music_module._track("Song", "https://youtu.be/example", 125, "audio", "Tester")
    assert re.fullmatch(r"[a-f0-9]{10}", track["queue_id"])
    room = music_module._room(-100123)
    track["path"] = "/tmp/current.mp3"
    room["current"] = track
    queued = music_module._track("Next", "https://youtu.be/next", 95, "audio", "Tester")
    room["queue"].append(queued)
    buttons = [button for row in music_module._controls(room).inline_keyboard for button in row]
    assert any(button.callback_data == "nobara_music:save" for button in buttons)
    assert any(button.callback_data == "nobara_music:seekback" for button in buttons)
    assert any(button.callback_data == "nobara_music:seekfwd" for button in buttons)
    queue_markup = music_module._queue_keyboard(room, 0, 1)
    queue_callbacks = [button.callback_data for row in queue_markup.inline_keyboard for button in row]
    assert f"nobara_music:qplay:{queued['queue_id']}" in queue_callbacks
    assert f"nobara_music:qremove:{queued['queue_id']}" in queue_callbacks


def test_playlist_markup_exposes_browse_play_and_delete_actions(music_module):
    playlist_id = "0123456789abcdef"
    keyboard = music_module._playlist_markup([
        {"_id": playlist_id, "name": "favorites", "tracks": [{"title": "Song"}]},
    ])
    buttons = keyboard.inline_keyboard[0]
    assert [button.callback_data for button in buttons] == [
        f"nobara_music:plview:{playlist_id}",
        f"nobara_music:plplay:{playlist_id}",
        f"nobara_music:pldelete:{playlist_id}",
    ]


def test_playlist_add_is_owner_scoped_deduplicated_and_bounded(music_module, monkeypatch):
    import asyncio

    from mongomock_motor import AsyncMongoMockClient

    collection = AsyncMongoMockClient().music.playlists

    async def get_collection():
        return collection

    async def scenario():
        await collection.insert_one({"_id": "0123456789abcdef", "owner_id": 7, "tracks": []})
        monkeypatch.setattr(music_module, "_playlist_collection", get_collection)
        track = music_module._track("Song", "https://youtu.be/example", 125, "audio", "Tester")
        assert await music_module._playlist_add_track(7, "0123456789abcdef", track) == "added"
        assert await music_module._playlist_add_track(7, "0123456789abcdef", track) == "duplicate"
        assert await music_module._playlist_add_track(8, "0123456789abcdef", track) == "missing"
        await collection.update_one(
            {"_id": "0123456789abcdef"},
            {"$set": {"tracks": [
                {"url": f"https://youtu.be/{index}"} for index in range(music_module.MAX_PLAYLIST_TRACKS)
            ]}},
        )
        assert await music_module._playlist_add_track(7, "0123456789abcdef", track) == "full"

    asyncio.run(scenario())


def test_playlist_track_persistence_uses_an_allowlist(music_module):
    entry = music_module._playlist_entry({
        "title": "Song", "url": "https://youtu.be/example", "duration": 125,
        "kind": "audio", "thumbnail": "https://example.com/image.jpg",
        "channel": "Artist", "requester": "private user", "path": "/tmp/secret",
    })
    assert entry == {
        "title": "Song", "url": "https://youtu.be/example", "duration": 125,
        "kind": "audio", "thumbnail": "https://example.com/image.jpg", "channel": "Artist",
    }


def test_playlist_callback_patterns_are_valid_and_cover_actions():
    import ast

    tree = ast.parse(MUSIC_PATH.read_text(encoding="utf-8"))
    patterns = [
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "regex"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
        and "nobara_music" in node.args[0].value
    ]
    callback_pattern = next(pattern for pattern in patterns if "pladd" in pattern)
    compiled = re.compile(callback_pattern)
    assert compiled.fullmatch("nobara_music:plplay:0123456789abcdef")
    assert compiled.fullmatch("nobara_music:pladd:0123456789abcdef:0123456789")
    assert not compiled.fullmatch("nobara_music:pladd:not-an-id:0123456789")


def test_vote_skip_is_distinct_per_track_and_exposes_compact_controls(music_module):
    room = music_module._room(-100321)
    first = music_module._track("First", "https://youtu.be/first", 90, "audio", "A")
    second = music_module._track("Second", "https://youtu.be/second", 90, "audio", "B")

    assert music_module._cast_skip_vote(room, first, 10) == (1, music_module.VOTE_SKIP_LIMIT, False)
    assert music_module._cast_skip_vote(room, first, 10) == (1, music_module.VOTE_SKIP_LIMIT, True)
    assert music_module._cast_skip_vote(room, first, 11) == (2, music_module.VOTE_SKIP_LIMIT, False)
    assert music_module._cast_skip_vote(room, second, 10) == (1, music_module.VOTE_SKIP_LIMIT, False)

    room["current"] = second
    room["skip_votes"] = {10}
    buttons = [button for row in music_module._controls(room).inline_keyboard for button in row]
    assert any(button.callback_data == "nobara_music:vote" and "Vote 1/" in button.text for button in buttons)
    assert len(music_module._controls(room).inline_keyboard) <= 5


def test_vote_skip_callback_is_registered():
    tree = ast.parse(MUSIC_PATH.read_text(encoding="utf-8"))
    patterns = [
        node.args[0].value
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "regex"
        and node.args
        and isinstance(node.args[0], ast.Constant)
        and isinstance(node.args[0].value, str)
        and "nobara_music" in node.args[0].value
    ]
    assert any(re.compile(pattern).fullmatch("nobara_music:vote") for pattern in patterns)
    assert any(re.compile(pattern).fullmatch("nobara_music:autoplay") for pattern in patterns)
    assert any(re.compile(pattern).fullmatch("nobara_music:qplay:0123456789") for pattern in patterns)
    assert any(re.compile(pattern).fullmatch("nobara_music:qremove:0123456789") for pattern in patterns)
    assert any(re.compile(pattern).fullmatch("nobara_music:seekback") for pattern in patterns)
    assert any(re.compile(pattern).fullmatch("nobara_music:seekfwd") for pattern in patterns)


def test_vote_skip_callback_advances_only_after_threshold(music_module, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    answers = []
    skipped = []

    class Query:
        def __init__(self, user_id):
            self.message = SimpleNamespace(chat=SimpleNamespace(id=-100456))
            self.data = "nobara_music:vote"
            self.from_user = SimpleNamespace(id=user_id)

        async def answer(self, text, **_kwargs):
            answers.append(text)

    async def is_admin(_client, _chat_id, _user_id):
        return False

    async def skip(chat_id):
        skipped.append(chat_id)

    music_module._calls = object()
    monkeypatch.setattr(music_module, "_is_chat_admin", is_admin)
    monkeypatch.setattr(music_module, "_skip_current", skip)
    room = music_module._room(-100456)
    room["current"] = music_module._track("Song", "https://youtu.be/song", 90, "audio", "A")

    async def scenario():
        for voter in range(1, music_module.VOTE_SKIP_LIMIT):
            await music_module.music_button(None, Query(voter))
            assert not skipped
        await music_module.music_button(None, Query(music_module.VOTE_SKIP_LIMIT))
        assert skipped == [-100456]

    asyncio.run(scenario())
    assert "Vote passed" in answers[-1]


def test_queue_track_actions_move_next_remove_and_ignore_stale_ids(music_module):
    room = music_module._room(-100654)
    first = music_module._track("First", "https://youtu.be/first", 90, "audio", "A")
    second = music_module._track("Second", "https://youtu.be/second", 90, "audio", "B")
    third = music_module._track("Third", "https://youtu.be/third", 90, "audio", "C")
    room["queue"].extend([first, second, third])

    assert music_module._mutate_queued_track(room, third["queue_id"], "qplay") == "moved"
    assert [track["title"] for track in room["queue"]] == ["Third", "First", "Second"]
    assert music_module._mutate_queued_track(room, first["queue_id"], "qremove") == "removed"
    assert [track["title"] for track in room["queue"]] == ["Third", "Second"]
    assert music_module._mutate_queued_track(room, "deadbeef00", "qremove") == "missing"


def test_seek_helper_updates_stream_and_clamps_invalid_positions(music_module, monkeypatch):
    import asyncio
    import sys
    import types

    class MediaStream:
        def __init__(self, path, ffmpeg_parameters=None):
            self.path = path
            self.ffmpeg_parameters = ffmpeg_parameters

    pytgcalls = types.ModuleType("pytgcalls")
    pytgcalls.__path__ = []
    pytgcalls_types = types.ModuleType("pytgcalls.types")
    pytgcalls_types.MediaStream = MediaStream
    monkeypatch.setitem(sys.modules, "pytgcalls", pytgcalls)
    monkeypatch.setitem(sys.modules, "pytgcalls.types", pytgcalls_types)

    class Calls:
        def __init__(self):
            self.streams = []

        async def play(self, _chat_id, stream):
            self.streams.append(stream)

    async def render(_chat_id, _track):
        return None

    calls = Calls()
    room = music_module._room(-100765)
    room["current"] = {
        "path": "/tmp/seek-test.mp3", "duration": 90,
        "elapsed_before_pause": 15, "started_at": None,
    }
    room["paused"] = True
    monkeypatch.setattr(music_module, "_calls", calls)
    monkeypatch.setattr(music_module, "_render_panel", render)

    async def scenario():
        assert await music_module._seek_current(-100765, 25) == 25
        assert await music_module._seek_current(-100765, 90) is None

    asyncio.run(scenario())

    assert len(calls.streams) == 1
    assert calls.streams[0].path == "/tmp/seek-test.mp3"
    assert calls.streams[0].ffmpeg_parameters == "-ss 25"
    assert room["paused"] is False
    assert room["current"]["elapsed_before_pause"] == 25


def test_autoplay_setting_persists_per_chat(music_module, monkeypatch):
    import asyncio

    from mongomock_motor import AsyncMongoMockClient

    collection = AsyncMongoMockClient().music.settings

    async def get_collection():
        return collection

    monkeypatch.setattr(music_module, "_music_settings_collection", get_collection)
    room = music_module._room(-100789)

    async def scenario():
        assert not await music_module._load_autoplay(-100789, room)
        await music_module._set_autoplay(-100789, room, True)
        reloaded = {"autoplay": False, "autoplay_loaded": False}
        assert await music_module._load_autoplay(-100789, reloaded)
        saved = await collection.find_one({"chat_id": -100789})
        assert saved["autoplay_enabled"]
        assert room["autoplay_streak"] == 0

    asyncio.run(scenario())


def test_autoplay_uses_related_search_and_avoids_repeating_current(music_module, monkeypatch):
    import asyncio

    queries = []

    async def search(query, kind, requester):
        queries.append((query, kind, requester))
        if len(queries) == 1:
            return [music_module._track("Current Song", "https://youtu.be/current", 120, kind, requester)]
        return [music_module._track("Related Song", "https://youtu.be/related", 140, kind, requester)]

    monkeypatch.setattr(music_module, "_search_tracks", search)
    previous = music_module._track("Current Song", "https://youtu.be/current", 120, "audio", "Listener")

    suggestion = asyncio.run(music_module._autoplay_suggestion(previous))

    assert suggestion["title"] == "Related Song"
    assert suggestion["requester"] == "Autoplay"
    assert len(queries) == 2
    assert all(kind == "audio" and requester == "Autoplay" for _, kind, requester in queries)


def test_autoplay_advances_on_natural_end_with_bounded_suggestion(music_module, monkeypatch):
    import asyncio
    import sys
    import types

    class MediaStream:
        def __init__(self, path):
            self.path = path

    class Calls:
        def __init__(self):
            self.played = []

        async def play(self, _chat_id, stream):
            self.played.append(stream.path)

        async def leave_call(self, _chat_id):
            return None

    pytgcalls = types.ModuleType("pytgcalls")
    pytgcalls.__path__ = []
    pytgcalls_types = types.ModuleType("pytgcalls.types")
    pytgcalls_types.MediaStream = MediaStream
    monkeypatch.setitem(sys.modules, "pytgcalls", pytgcalls)
    monkeypatch.setitem(sys.modules, "pytgcalls.types", pytgcalls_types)

    calls = Calls()
    suggested = music_module._track("Related", "https://youtu.be/related", 100, "audio", "Autoplay")
    room = music_module._room(-100987)
    room["current"] = music_module._track("Finished", "https://youtu.be/finished", 90, "audio", "User")
    monkeypatch.setattr(music_module, "_calls", calls)

    async def enabled(_chat_id, _room):
        return True

    async def recommendation(_previous):
        return suggested

    async def ensure(_chat_id):
        return None

    async def render(_chat_id, _track, reply_to=None):
        return None

    monkeypatch.setattr(music_module, "_load_autoplay", enabled)
    monkeypatch.setattr(music_module, "_autoplay_suggestion", recommendation)
    monkeypatch.setattr(music_module, "_download_track", lambda url, kind: ("/tmp/music-test", "/tmp/music-test/audio.mp3", {"duration": 100}))
    monkeypatch.setattr(music_module, "_ensure_assistant_in_chat", ensure)
    monkeypatch.setattr(music_module, "_render_panel", render)

    asyncio.run(music_module._advance(-100987, ended=True))

    assert room["current"]["title"] == "Related"
    assert room["autoplay_streak"] == 1
    assert calls.played == ["/tmp/music-test/audio.mp3"]
    assert not room["queue"]
