"""Unit tests for the standalone clone Music worker (stage 1)."""
from tests.harness import run
from tests.test_group_worker_logic import _FakeCollection


def test_music_queue_flow_and_duration_format():
    from music_worker.logic import PlayQueue, format_duration

    assert format_duration(65) == "1:05"
    assert format_duration(3661) == "1:01:01"
    assert format_duration(0) == "live"

    queue = PlayQueue(max_tracks=3)
    assert queue.enqueue(-1, {"title": "A"}) == 0
    assert queue.enqueue(-1, {"title": "B"}) == 1
    assert queue.enqueue(-1, {"title": "C"}) == 2
    assert queue.now_playing(-1)["title"] == "A"
    assert [t["title"] for t in queue.upcoming(-1)] == ["B", "C"]
    assert queue.enqueue(-2, {"title": "Other chat"}) == 0

    assert queue.remove(-1, 1)["title"] == "B"  # first upcoming; current stays protected
    assert queue.skip(-1)["title"] == "C"
    assert queue.clear(-1) == 1
    assert queue.now_playing(-1) is None


def test_music_settings_normalization_rejects_malformed_values():
    from music_worker.logic import default_settings, normalize_settings

    assert normalize_settings({
        "dj_mode": "yes", "autoplay": False, "volume": True,
        "loop_mode": "forever", "speed": float("nan"), "linked_channel": "-1005",
    }) == {**default_settings(), "autoplay": False}
    assert normalize_settings({"volume": 999, "speed": 12.0})["volume"] == 200
    assert normalize_settings({"volume": 999, "speed": 12.0})["speed"] == 4.0


def test_music_worker_store_scoping_and_commands():
    from music_worker.handlers import MUSIC_WORKER_COMMANDS
    from music_worker.store import MusicWorkerStore

    names = [n for n, _ in MUSIC_WORKER_COMMANDS]
    for cmd in ("play", "panel", "queue", "skip", "stop", "remove", "move", "settings"):
        assert cmd in names

    async def scenario():
        bots = _FakeCollection()
        bots.docs[tuple(sorted({"_id": 1}.items()))] = {
            "_id": 1, "music_log_channel_id": -1007654321}
        store = MusicWorkerStore({"music_worker_settings": _FakeCollection(),
                                  "music_worker_queues": _FakeCollection(),
                                  "music_worker_playlists": _FakeCollection(),
                                  "registered_bots": bots})
        assert await store.get_log_channel(1) == -1007654321
        assert await store.get_log_channel(2) is None
        await store.update_settings(1, -5, {"dj_mode": True, "bogus": 1})
        mine = await store.get_settings(1, -5)
        other = await store.get_settings(2, -5)
        assert mine["dj_mode"] is True and "bogus" not in mine
        assert other["dj_mode"] is False

        await store.update_settings(1, 0, {"autoplay": True, "loop_mode": "all", "volume": 130})
        inherited = await store.get_settings(1, -5)
        assert inherited["autoplay"] is True and inherited["loop_mode"] == "all"
        assert inherited["volume"] == 130
        await store.update_settings(1, -5, {"autoplay": False})
        overridden = await store.get_settings(1, -5)
        still_inherited = await store.get_settings(1, -6)
        assert overridden["autoplay"] is False and overridden["loop_mode"] == "all"
        assert still_inherited["autoplay"] is True

    run(scenario())


def test_music_controller_roles_are_clone_scoped_owner_excluded_and_audited():
    from filestore.database.mongo import get_db
    from music_worker.store import MusicWorkerStore

    async def scenario():
        db = get_db()
        store = MusicWorkerStore(db)
        bots = db["registered_bots"]
        roles = db["music_worker_roles"]
        await roles.delete_many({"bot_id": {"$in": [410, 411]}})
        await bots.delete_many({"_id": {"$in": [410, 411]}})
        await bots.insert_one({"_id": 410, "owner_id": 55, "clone_profile": "music"})
        await bots.insert_one({"_id": 411, "owner_id": 56, "clone_profile": "music"})

        assert await store.change_music_controller(410, 55, 55, "add") == "owner_excluded"
        assert await store.change_music_controller(410, 56, 901, "add") == "not_owner"
        assert await store.change_music_controller(410, 55, 901, "add") == "added"
        assert await store.is_music_controller(410, 901) is True
        assert await store.is_music_controller(411, 901) is False
        assert await store.change_music_controller(410, 55, 901, "add") == "unchanged"
        users, more, audit = await store.list_music_controllers(410, limit=5)
        assert users == [901] and not more
        assert audit[0]["action"] == "add" and audit[0]["actor_id"] == 55
        assert audit[0]["target_id"] == 901
        assert await store.change_music_controller(410, 55, 901, "remove") == "removed"
        assert await store.is_music_controller(410, 901) is False
        _, _, audit = await store.list_music_controllers(410)
        assert [entry["action"] for entry in audit] == ["remove", "add"]

    run(scenario())


def test_music_role_panel_requires_owner_confirmation_and_audits_change():
    from tests.harness import FakeMsg, FakeQuery, run as _run
    from music_worker.handlers import _BotHandlers

    class Store:
        def __init__(self):
            self.roles = []
            self.audit = []
        async def change_music_controller(self, bot_id, owner_id, target_id, action):
            assert bot_id == 901 and owner_id == 55
            self.audit.append({"action": action, "actor_id": owner_id, "target_id": target_id})
            if action == "add" and target_id not in self.roles:
                self.roles.append(target_id)
                return "added"
            return "unchanged"
        async def list_music_controllers(self, bot_id, *, offset, limit):
            return list(self.roles[offset:offset + limit]), False, list(reversed(self.audit))

    class App:
        def __init__(self):
            self.callbacks, self.messages = [], []
        def on_message(self, *args, **kwargs):
            return lambda fn: self.messages.append(fn) or fn
        def on_callback_query(self, *args, **kwargs):
            return lambda fn: self.callbacks.append(fn) or fn

    async def scenario():
        async def owner_lookup(bot_id):
            return {"_id": bot_id, "owner_id": 55, "clone_profile": "music", "is_deleted": False}
        app, store = App(), Store()
        handlers = _BotHandlers(bot_id=901, owner_id=55, store=store, owner_lookup=owner_lookup)
        handlers.attach(app)
        by_name = {fn.__name__: fn for fn in app.callbacks + app.messages}
        await by_name["_owner_panel_action"](
            app, FakeQuery("mcp:901:role_add", uid=55, message=FakeMsg("panel", uid=55)))
        assert 55 in handlers._pending_role_input
        await by_name["_music_role_target_input"](app, FakeMsg("901", uid=55))
        nonce = next(iter(handlers._role_confirmations))
        assert store.roles == []  # input alone is not activation
        await by_name["_confirm_music_role"](
            app, FakeQuery(f"mcr:901:{nonce}", uid=55, message=FakeMsg("confirm", uid=55)))
        assert store.roles == [901]
        assert store.audit == [{"action": "add", "actor_id": 55, "target_id": 901}]
        replay = FakeQuery(f"mcr:901:{nonce}", uid=55, message=FakeMsg("confirm", uid=55))
        await by_name["_confirm_music_role"](app, replay)
        assert replay.answers[-1][1] is True
        assert len(store.audit) == 1

    _run(scenario())


def test_music_diagnostics_are_bounded_and_allowlisted():
    from filestore.database.mongo import get_db
    from music_worker.store import MusicWorkerStore

    async def scenario():
        store = MusicWorkerStore(get_db())
        events_collection = get_db()["music_worker_diagnostics"]
        await events_collection.delete_one({"bot_id": 730})
        for _ in range(35):
            await store.record_diagnostic(730, "playback_start_failed", "error")
        events = await store.recent_diagnostics(730, limit=20)
        assert len(events) == 10
        assert events[0]["code"] == "playback_start_failed"
        assert events[0]["state"] == "error"
        assert set(events[0]) == {"code", "state", "at"}
        try:
            await store.record_diagnostic(730, "token=secret", "error")
        except ValueError:
            pass
        else:
            raise AssertionError("unbounded diagnostic content must be rejected")

    run(scenario())


def test_music_clone_defaults_write_through_to_owner_checked_registry():
    from filestore.database.mongo import get_db
    from music_worker.store import MusicWorkerStore

    async def scenario():
        db = get_db()
        store = MusicWorkerStore(db)
        bots = db["registered_bots"]
        settings = db["music_worker_settings"]
        await bots.delete_one({"_id": 302})
        await settings.delete_many({"bot_id": 302})
        await bots.insert_one({"_id": 302, "owner_id": 52, "clone_profile": "music",
                               "is_deleted": False})
        resolved = await store.update_clone_defaults(302, 52, {"autoplay": True, "volume": 150})
        assert resolved["autoplay"] is True and resolved["volume"] == 150
        registry = await bots.find_one({"_id": 302})
        assert registry["music_settings_defaults"] == {"autoplay": True, "volume": 150}
        await store.update_settings(302, -100302, {"autoplay": False})
        assert (await store.get_settings(302, -100302))["autoplay"] is False
        try:
            await store.update_clone_defaults(302, 99, {"autoplay": False})
        except RuntimeError:
            pass
        else:
            raise AssertionError("defaults must reject a stale/wrong clone owner")

    run(scenario())


def test_music_store_paginates_group_overrides_per_clone():
    from filestore.database.mongo import get_db
    from music_worker.store import MusicWorkerStore

    async def scenario():
        store = MusicWorkerStore(get_db())
        collection = get_db()["music_worker_settings"]
        await collection.delete_many({"bot_id": {"$in": [300, 301]}})
        for chat_id in (-1006, -1005, -1004, -1003, -1002, -1001):
            await store.update_settings(300, chat_id, {"dj_mode": True})
        await store.update_settings(300, 0, {"autoplay": True})
        await store.update_settings(301, -2001, {"dj_mode": True})
        first, more = await store.list_configured_chats(300, offset=0, limit=2)
        second, more2 = await store.list_configured_chats(300, offset=2, limit=2)
        final, more3 = await store.list_configured_chats(300, offset=4, limit=2)
        assert first == [-1006, -1005] and more is True
        assert second == [-1004, -1003] and more2 is True
        assert final == [-1002, -1001] and more3 is False
        assert await store.clear_settings_override(300, -1004) is True
        assert await store.list_configured_chats(300, offset=0, limit=10) == (
            [-1006, -1005, -1003, -1002, -1001], False)
        assert await store.clear_settings_override(300, 0) is False

    run(scenario())


def test_music_clone_panel_is_registry_owner_only_and_redacts_session():
    from tests.harness import FakeClient, FakeMsg, run as _run
    from music_worker.handlers import _BotHandlers

    class Store:
        async def get_log_channel(self, bot_id):
            assert bot_id == 901
            return -10070000000901

    async def scenario():
        async def owner_lookup(bot_id):
            assert bot_id == 901
            return {"_id": 901, "owner_id": 55, "clone_profile": "music",
                    "is_deleted": False, "music_session_encrypted": "enc:NEVER-SHOW-THIS",
                    "music_runtime_state": "running"}

        handlers = _BotHandlers(bot_id=901, owner_id=55, store=Store(),
                                owner_lookup=owner_lookup)
        owner_message = FakeMsg("/panel", uid=55)
        await handlers._owner_panel_view(FakeClient(), owner_message)
        rendered = "\\n".join(owner_message.replies)
        assert "Bot ID" in rendered and "901" in rendered
        assert "Assistant session:</b> encrypted session saved" in rendered
        assert "Voice chat joined:</b> not independently observed" in rendered
        assert "queue-only" in rendered
        assert "Local queue cache" in rendered
        assert "NEVER-SHOW-THIS" not in rendered

        class SettingsStore(Store):
            async def get_settings(self, bot_id, chat_id):
                assert bot_id == 901
                return {"dj_mode": True, "autoplay": False, "loop_mode": "all",
                        "speed": 1.25, "volume": 125}

            async def list_configured_chats(self, bot_id, *, offset, limit):
                assert bot_id == 901 and offset == 0 and limit == 5
                return [-10070000000901], False

        settings_handlers = _BotHandlers(bot_id=901, owner_id=55, store=SettingsStore(),
                                         owner_lookup=owner_lookup)
        settings_message = FakeMsg("/panel", uid=55)
        await settings_handlers._owner_panel_view(FakeClient(), settings_message, page="settings")
        settings_rendered = "\\n".join(settings_message.replies)
        assert "Clone Music defaults" in settings_rendered
        assert "admins only" in settings_rendered and "1.25" in settings_rendered
        groups_message = FakeMsg("/panel", uid=55)
        await settings_handlers._owner_panel_view(FakeClient(), groups_message,
                                                  page="groups:0")
        assert "-10070000000901" in groups_message.replies[-1]
        group_message = FakeMsg("/panel", uid=55)
        await settings_handlers._owner_panel_view(FakeClient(), group_message,
                                                  page="group:-10070000000901")
        assert "Music settings for <code>-10070000000901</code>" in group_message.replies[-1]
        buttons = settings_handlers._owner_panel_markup("settings", {
            "dj_mode": True, "autoplay": False, "loop_mode": "all", "speed": 1.25, "volume": 125
        })
        callback_data = [button.callback_data for row in buttons.inline_keyboard for button in row
                         if getattr(button, "callback_data", None)]
        assert "mcp:901:set:dj_mode" in callback_data
        assert "mcp:901:set:volume" in callback_data
        assert "mcp:901:close" in callback_data

        stranger_message = FakeMsg("/panel", uid=56)
        await handlers._owner_panel_view(FakeClient(), stranger_message)
        assert "only to the registered owner" in stranger_message.replies[-1]

    _run(scenario())


def test_music_owner_panel_controls_are_owner_checked_and_persist_clone_defaults():
    from tests.harness import FakeMsg, FakeQuery, run as _run
    from music_worker.handlers import _BotHandlers

    class Store:
        def __init__(self):
            self.defaults = {"dj_mode": False, "autoplay": False, "loop_mode": "off",
                            "speed": 1.0, "volume": 100}
            self.writes = []

        async def get_settings(self, bot_id, chat_id):
            assert (bot_id, chat_id) == (901, 0)
            return dict(self.defaults)

        async def update_settings(self, bot_id, chat_id, update):
            self.writes.append((bot_id, chat_id, dict(update)))
            self.defaults.update(update)
            return dict(self.defaults)

        async def update_clone_defaults(self, bot_id, owner_id, update):
            assert (bot_id, owner_id) == (901, 55)
            self.writes.append((bot_id, 0, dict(update)))
            self.defaults.update(update)
            return dict(self.defaults)

    class App:
        def __init__(self):
            self.callbacks = []
        def on_message(self, *args, **kwargs):
            return lambda fn: fn
        def on_callback_query(self, *args, **kwargs):
            return lambda fn: self.callbacks.append(fn) or fn

    async def scenario():
        store = Store()
        async def owner_lookup(bot_id):
            return {"_id": bot_id, "owner_id": 55, "clone_profile": "music",
                    "is_deleted": False}

        app = App()
        handlers = _BotHandlers(bot_id=901, owner_id=55, store=store,
                                owner_lookup=owner_lookup)
        handlers.attach(app)
        callback = next(fn for fn in app.callbacks if fn.__name__ == "_owner_panel_action")
        query = FakeQuery("mcp:901:set:dj_mode", uid=55,
                          message=FakeMsg("panel", uid=55))
        await callback(app, query)
        assert store.defaults["dj_mode"] is True
        assert store.writes == [(901, 0, {"dj_mode": True})]
        assert query.answers[-1] == (None, False)

        store.defaults["volume"] = 200
        volume_query = FakeQuery("mcp:901:set:volume", uid=55,
                                 message=FakeMsg("panel", uid=55))
        await callback(app, volume_query)
        assert store.defaults["volume"] == 10  # wrap uses the validated minimum, not invalid zero

        stranger = FakeQuery("mcp:901:set:autoplay", uid=56,
                             message=FakeMsg("panel", uid=56))
        await callback(app, stranger)
        assert store.defaults["autoplay"] is False
        assert len(store.writes) == 2
        assert stranger.answers[-1] == ("Owner verification failed.", True)

    _run(scenario())


def test_music_track_start_applies_saved_speed_and_volume():
    from music_worker.handlers import _BotHandlers

    class Store:
        async def get_settings(self, bot_id, chat_id):
            assert (bot_id, chat_id) == (77, -700)
            return {"speed": 1.5, "volume": 175}

    class Player:
        ready = True
        def __init__(self):
            self.events = []
        async def play(self, chat_id, source, ffmpeg_parameters=None):
            self.events.append(("play", chat_id, source, ffmpeg_parameters))
        async def set_volume(self, chat_id, volume):
            self.events.append(("volume", chat_id, volume))

    async def scenario():
        player = Player()
        handlers = _BotHandlers(bot_id=77, owner_id=1, store=Store(), player=player)
        ok = await handlers._play_track(-700, {"title": "track", "source": "/tmp/track.ogg"})
        assert ok is True
        assert player.events == [
            ("play", -700, "/tmp/track.ogg", "-filter:a atempo=1.5"),
            ("volume", -700, 175),
        ]

    run(scenario())


def test_music_playback_logger_uses_clone_scoped_destination_and_escapes_text():
    from music_worker.handlers import _BotHandlers

    class Store:
        async def get_log_channel(self, bot_id):
            return -1007000000001 if bot_id == 11 else None

    class App:
        def __init__(self):
            self.sent = []

        async def send_message(self, *args, **kwargs):
            self.sent.append((args, kwargs))

    async def scenario():
        app = App()
        handlers = _BotHandlers(bot_id=11, owner_id=5, store=Store())
        handlers.app = app
        await handlers._log_playback(-1002, {
            "title": "Song <unsafe>", "requested_by": "User & me", "source": "private"})
        assert app.sent[0][0][0] == -1007000000001
        assert "Song &lt;unsafe&gt;" in app.sent[0][0][1]
        assert "User &amp; me" in app.sent[0][0][1]
        assert "private" not in app.sent[0][0][1]
        assert app.sent[0][1]["parse_mode"]

    run(scenario())


def test_music_voice_engine_requires_assistant_account():
    from music_worker.engine import _build_player_for_assistant

    calls = []
    builder = lambda client: calls.append(client) or "player"
    assert _build_player_for_assistant(None, builder) is None
    assert calls == []
    assistant = object()
    assert _build_player_for_assistant(assistant, builder) == "player"
    assert calls == [assistant]


def test_music_worker_engine_stop_all_stops_every_clone():
    from tests.harness import run as _run
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False

        def __init__(self):
            self.stopped = False

        async def stop(self, block=True):
            self.stopped = True

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        apps = {7: FakeApp(), 8: FakeApp()}
        engine.workers.update(apps)
        assert await engine.stop_all() == 2
        assert engine.active_count == 0
        assert all(a.stopped for a in apps.values())

    _run(scenario())


def test_music_player_compat_shim_and_controls():
    from tests.harness import run as _run
    from music_worker.player import VoicePlayer, ensure_compat

    assert ensure_compat() is True
    import pyrogram.errors as errors
    assert errors.GroupcallForbidden is errors.GroupCallInvalid
    assert errors.GroupcallInvalid is errors.GroupCallInvalid
    assert ensure_compat() is True  # idempotent

    calls_made = []

    class FakeCalls:
        async def start(self):
            calls_made.append(("start",))

        async def stop(self):
            calls_made.append(("shutdown",))

        async def play(self, chat_id, stream):
            calls_made.append(("play", chat_id, stream))

        async def pause(self, chat_id):
            calls_made.append(("pause", chat_id))
            return True

        async def resume(self, chat_id):
            calls_made.append(("resume", chat_id))
            return False

        async def leave_call(self, chat_id):
            calls_made.append(("leave", chat_id))

        async def change_volume_call(self, chat_id, volume):
            calls_made.append(("volume", chat_id, volume))

    async def scenario():
        player = VoicePlayer(FakeCalls(), stream_factory=lambda s: ("stream", s))
        assert await player.start() is True and player.ready is True
        await player.play(-100, "/tmp/a.ogg")
        assert await player.pause(-100) is True
        assert await player.resume(-100) is False
        await player.set_volume(-100, 150)
        await player.stop(-100)
        assert calls_made == [
            ("start",), ("play", -100, ("stream", "/tmp/a.ogg")), ("pause", -100),
            ("resume", -100), ("volume", -100, 150), ("leave", -100)]
        assert await player.shutdown() is True and not player.ready
        assert calls_made[-1] == ("shutdown",)
        assert await player.shutdown() is True  # idempotent after confirmed shutdown
        assert calls_made.count(("shutdown",)) == 1

        class DeadCalls(FakeCalls):
            async def start(self):
                raise RuntimeError("no calls")

        dead = VoicePlayer(DeadCalls(), stream_factory=lambda s: s)
        assert await dead.start() is False and dead.ready is False

    _run(scenario())


def test_music_handlers_report_ready_player_and_pause_commands():
    from music_worker.handlers import MUSIC_WORKER_COMMANDS, _BotHandlers

    names = [n for n, _ in MUSIC_WORKER_COMMANDS]
    assert "pause" in names and "resume" in names
    handlers = _BotHandlers(bot_id=42, owner_id=1, store=None, player=object())
    assert handlers._player_ready() is True
    assert "ready" in handlers._settings_text({"dj_mode": False, "volume": 100})
    idle = _BotHandlers(bot_id=42, owner_id=1, store=None, player=None)
    assert idle._player_ready() is False
    assert "not set up yet" in idle._settings_text({"dj_mode": False, "volume": 100})


def test_music_resolver_search_and_direct_link():
    from tests.harness import run as _run
    from music_worker.resolver import resolve_title

    seen = {}

    class FakeYDL:
        def __init__(self, opts):
            seen["opts"] = opts

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, target, download=False):
            seen["target"] = target
            if target.startswith("ytsearch1:"):
                return {"entries": [{"title": "Found Song", "duration": 187,
                                     "url": "https://stream.example/audio"}]}
            return {"title": "Direct", "duration": 60, "formats": [
                {"url": "https://stream.example/low", "vcodec": "none"},
                {"url": "https://stream.example/high", "vcodec": "none"}]}

    async def scenario():
        hit = await resolve_title("some song", extractor_factory=FakeYDL)
        assert hit == {"title": "Found Song", "duration": 187,
                       "source": "https://stream.example/audio"}
        assert seen["target"] == "ytsearch1:some song"
        direct = await resolve_title("https://youtu.be/xyz", extractor_factory=FakeYDL)
        assert direct["source"] == "https://stream.example/high"  # best audio-only
        assert await resolve_title("   ", extractor_factory=FakeYDL) is None
        last_target = seen["target"]
        for unsafe in ("file:///etc/passwd", "ftp://example.org/track",
                       "http://127.0.0.1:8080/private", "http://0177.0.0.1/private",
                       "http://0x7f.0x0.0x0.0x1/private", "https://localhost/audio",
                       "https://user:secret@youtube.com/watch?v=xyz"):
            assert await resolve_title(unsafe, extractor_factory=FakeYDL) is None
        assert seen["target"] == last_target  # invalid URLs never reach yt-dlp
        assert await resolve_title("x" * 513, extractor_factory=FakeYDL) is None

        class DeadYDL(FakeYDL):
            def extract_info(self, target, download=False):
                raise RuntimeError("network down")

        assert await resolve_title("anything", extractor_factory=DeadYDL) is None

    _run(scenario())


def test_music_auto_advance_and_manual_suppression():
    from tests.harness import run as _run
    from music_worker.handlers import _BotHandlers

    played = []

    class FakePlayer:
        ready = True

        async def play(self, chat_id, source, ffmpeg_parameters=None):
            played.append((chat_id, source))

        async def stop(self, chat_id):
            played.append((chat_id, "STOP"))

    async def scenario():
        handlers = _BotHandlers(bot_id=42, owner_id=1, store=None, player=FakePlayer())
        handlers.queue.enqueue(-5, {"title": "A", "source": "a"})
        handlers.queue.enqueue(-5, {"title": "B", "source": "b"})
        handlers.queue.enqueue(-5, {"title": "C", "source": "c"})

        await handlers._advance(-5)  # A ended naturally → B plays
        assert played == [(-5, "b")]
        assert handlers.queue.now_playing(-5)["title"] == "B"

        handlers._note_manual(-5)    # user pressed /skip; stale end event…
        await handlers._advance(-5)  # …must not advance a second time
        assert handlers.queue.now_playing(-5)["title"] == "B"
        assert played == [(-5, "b")]

        handlers._suppress_until.clear()
        await handlers._advance(-5)  # B ended → C plays
        assert handlers.queue.now_playing(-5)["title"] == "C"
        await handlers._advance(-5)  # C ended → queue empty, player stops
        assert played[-1] == (-5, "STOP")
        assert handlers.queue.now_playing(-5) is None

    _run(scenario())


def test_music_player_binds_stream_end_events():
    from tests.harness import run as _run
    from music_worker.player import VoicePlayer

    registered = {}

    class FakeCalls:
        def on_update(self, filters=None):
            def deco(fn):
                registered["handler"] = fn
                return fn
            return deco

        async def start(self):
            pass

    async def scenario():
        seen = []

        async def on_end(chat_id):
            seen.append(chat_id)

        player = VoicePlayer(FakeCalls(), stream_factory=lambda s: s)
        player.bind_auto_advance(on_end)
        assert await player.start() is True
        assert "handler" in registered

        class Update:
            chat_id = -777

        await registered["handler"](None, Update())
        assert seen == [-777]

    _run(scenario())


def test_music_queue_persistence_roundtrip():
    from tests.harness import run as _run
    from music_worker.logic import PlayQueue
    from music_worker.store import MusicWorkerStore
    from tests.test_group_worker_logic import _FakeCollection

    queue = PlayQueue(max_tracks=2)
    queue.enqueue(-1, {"title": "A"})
    queue.enqueue(-1, {"title": "B"})
    queue.enqueue(-1, {"title": "C"})
    snap = queue.snapshot(-1)
    assert [t["title"] for t in snap] == ["A", "C"]  # cap keeps current + newest
    fresh = PlayQueue()
    fresh.restore(-1, snap)
    assert [t["title"] for t in fresh.snapshot(-1)] == ["A", "C"]
    fresh.restore(-1, [])
    assert fresh.snapshot(-1) == []

    async def scenario():
        store = MusicWorkerStore({
            "music_worker_settings": _FakeCollection(),
            "music_worker_queues": _FakeCollection(),
            "music_worker_playlists": _FakeCollection(),
        })
        await store.save_queue(9, -3, [
            {"title": "Song", "duration": 200, "requested_by": "Ana",
             "source": "https://x/y", "junk": 1}])
        loaded = await store.load_queue(9, -3)
        assert loaded == [{"title": "Song", "duration": 200,
                           "requested_by": "Ana", "source": "https://x/y"}]
        assert await store.load_queue(9, -4) == []     # other chat
        assert await store.load_queue(8, -3) == []     # other clone
        await store.save_queue(9, -3, [])
        assert await store.load_queue(9, -3) == []     # cleared deletes the doc

    _run(scenario())


def test_music_stage5_queue_ops_and_ffmpeg_params():
    from music_worker.logic import PlayQueue, ffmpeg_params

    q = PlayQueue()
    q.enqueue(-1, {"title": "A"})
    q.enqueue(-1, {"title": "B"})
    q.play_now(-1, {"title": "FORCE"})
    assert [t["title"] for t in q.snapshot(-1)] == ["FORCE", "A", "B"]
    assert q.clear_upcoming(-1) == 2
    assert [t["title"] for t in q.snapshot(-1)] == ["FORCE"]

    assert ffmpeg_params() is None
    assert ffmpeg_params(seek=65) == "-ss 65"
    assert ffmpeg_params(speed=1.5) == "-filter:a atempo=1.5"
    assert ffmpeg_params(seek=10, speed=0.5) == "-ss 10 -filter:a atempo=0.5"


def test_music_stage5_resolver_many_and_video():
    from tests.harness import run as _run
    from music_worker.resolver import resolve_many, resolve_title

    captured = {}

    class FakeYDL:
        def __init__(self, opts):
            captured["format"] = opts.get("format")

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def extract_info(self, target, download=False):
            captured["target"] = target
            return {"entries": [{"title": "One", "duration": 11},
                                {"title": "Two", "duration": 22}, None]}

    async def scenario():
        hits = await resolve_many("lofi beats", 3, extractor_factory=FakeYDL)
        assert captured["target"] == "ytsearch3:lofi beats"
        assert [h["title"] for h in hits] == ["One", "Two"]
        assert all(h["source"] is None for h in hits)  # resolved lazily at play
        await resolve_many("lofi beats", 999, extractor_factory=FakeYDL)
        assert captured["target"] == "ytsearch10:lofi beats"
        assert await resolve_many("lofi beats", -5, extractor_factory=FakeYDL)
        assert captured["target"] == "ytsearch1:lofi beats"
        assert await resolve_many("x" * 513, 3, extractor_factory=FakeYDL) == []
        await resolve_title("x", extractor_factory=FakeYDL, video=True)
        assert captured["format"] == "best"  # video mode keeps video formats

    _run(scenario())


def test_music_stage5_playlists_and_commands():
    from tests.harness import run as _run
    from music_worker.handlers import MUSIC_WORKER_COMMANDS, _BotHandlers
    from music_worker.store import MusicWorkerStore
    from tests.test_group_worker_logic import _FakeCollection

    names = [n for n, _ in MUSIC_WORKER_COMMANDS]
    for cmd in ("vplay", "playforce", "seek", "speed", "autoplay", "clear", "loop", "shuffle",
                "pcreate", "padd", "premove", "pview", "pplay", "pdelete",
                "addchannel", "delchannel", "cplay", "cskip", "cstop"):
        assert cmd in names

    handlers = _BotHandlers(bot_id=42, owner_id=1, store=None, player=None)
    settings = {"dj_mode": False, "volume": 100, "autoplay": True,
                "loop_mode": "one", "speed": 1.5, "linked_channel": -100}
    text = handlers._settings_text(settings)
    assert "Autoplay" in text and "Repeat" in text and "one" in text
    assert "1.5×" in text and "Channel" in text
    markup = handlers._settings_markup(settings)
    loop_button = next(button for row in markup.inline_keyboard for button in row
                       if button.callback_data == "mw:42:loop")
    assert "one" in loop_button.text

    class Cursor:
        def __init__(self, docs):
            self._docs = docs

        def __aiter__(self):
            async def gen():
                for d in self._docs:
                    yield d
            return gen()

    class PlaylistCollection(_FakeCollection):
        def find(self, query):
            docs = [dict(d) for d in self.docs.values()
                    if all(d.get(k) == v for k, v in query.items())]
            return Cursor(docs)

    async def scenario():
        store = MusicWorkerStore({
            "music_worker_settings": _FakeCollection(),
            "music_worker_queues": _FakeCollection(),
            "music_worker_playlists": PlaylistCollection(),
        })
        await store.create_playlist(5, 77, "Chill")
        await store.set_playlist_tracks(5, 77, "chill", [{"title": "A"}, {"title": "B"}])
        mine = await store.get_playlist(5, 77, "CHILL")
        assert [t["title"] for t in mine["tracks"]] == ["A", "B"]
        listing = await store.list_playlists(5, 77)
        assert [p["name"] for p in listing] == ["chill"]
        assert await store.list_playlists(5, 78) == []     # other user
        assert await store.delete_playlist(5, 77, "chill") is True
        assert await store.get_playlist(5, 77, "chill") is None

    _run(scenario())


def test_music_player_panel_markup_and_text():
    from music_worker.handlers import _BotHandlers

    handlers = _BotHandlers(bot_id=42, owner_id=1, store=None, player=object())
    assert "Nothing playing" in handlers._panel_text(-5)

    handlers.queue.enqueue(-5, {"title": "First Song", "duration": 200,
                                "requested_by": "Ana", "source": "x"})
    handlers.queue.enqueue(-5, {"title": "Second", "duration": 90,
                                "requested_by": "Ben", "source": "y"})
    handlers._pos_set(-5, handlers.queue.now_playing(-5), playing=False)  # paused
    text = handlers._panel_text(-5)
    assert "NOW PLAYING" in text and "First Song" in text and "Second" in text
    assert "<pre>" in text

    markup = handlers._panel_markup(-5)
    datas = [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]
    assert "mw:42:ctl:-5:resume" in datas      # paused → resume toggle
    assert "mw:42:ctl:-5:skip" in datas
    assert "mw:42:ctl:-5:stop" in datas
    assert "mw:42:ctl:-5:queue" in datas
    assert "mw:42:ctl:-5:loop" in datas
    assert "mw:42:ctl:-5:shuffle" in datas

    handlers._pos_set(-5, handlers.queue.now_playing(-5), playing=True)
    datas = [b.callback_data for row in handlers._panel_markup(-5).inline_keyboard
             for b in row if b.callback_data]
    assert "mw:42:ctl:-5:pause" in datas       # playing → pause toggle


def test_music_queue_repeat_and_shuffle_never_mutate_current(monkeypatch):
    from music_worker import logic
    from music_worker.logic import PlayQueue

    queue = PlayQueue()
    queue.enqueue(-90, {"title": "current"})
    queue.enqueue(-90, {"title": "next-a"})
    queue.enqueue(-90, {"title": "next-b"})

    monkeypatch.setattr(logic.random, "shuffle", lambda items: items.reverse())
    assert queue.shuffle_upcoming(-90) == 2
    assert [t["title"] for t in queue.snapshot(-90)] == ["current", "next-b", "next-a"]

    assert queue.advance(-90, "one")["title"] == "current"
    assert [t["title"] for t in queue.snapshot(-90)] == ["current", "next-b", "next-a"]
    assert queue.advance(-90, "all")["title"] == "next-b"
    assert [t["title"] for t in queue.snapshot(-90)] == ["next-b", "next-a", "current"]
    assert queue.advance(-90, "off")["title"] == "next-a"
    assert [t["title"] for t in queue.snapshot(-90)] == ["next-a", "current"]


def test_music_natural_advance_obeys_repeat_mode_and_persists_queue():
    from music_worker.handlers import _BotHandlers

    class Store:
        def __init__(self, mode):
            self.mode = mode
            self.saved = []

        async def get_settings(self, bot_id, chat_id):
            return {"loop_mode": self.mode}

        async def save_queue(self, bot_id, chat_id, tracks):
            self.saved.append([dict(track) for track in tracks])

    class Player:
        ready = True

        def __init__(self):
            self.played = []
            self.stopped = []

        async def play(self, chat_id, source, ffmpeg_parameters=None):
            self.played.append((chat_id, source))

        async def stop(self, chat_id):
            self.stopped.append(chat_id)

    async def scenario():
        for mode, expected_queue, expected_source in (
            ("one", ["A", "B"], "a"),
            ("all", ["B", "A"], "b"),
            ("off", ["B"], "b"),
        ):
            store, player = Store(mode), Player()
            handlers = _BotHandlers(bot_id=42, owner_id=1, store=store, player=player)
            handlers.queue.enqueue(-91, {"title": "A", "source": "a"})
            handlers.queue.enqueue(-91, {"title": "B", "source": "b"})
            await handlers._advance(-91)
            assert [track["title"] for track in handlers.queue.snapshot(-91)] == expected_queue
            assert player.played == [(-91, expected_source)]
            assert store.saved[-1] == handlers.queue.snapshot(-91)

    run(scenario())


def test_music_queue_edits_protect_current_track():
    from music_worker.logic import PlayQueue

    queue = PlayQueue()
    for title in ("current", "one", "two", "three"):
        queue.enqueue(-92, {"title": title})

    assert queue.remove(-92, 0) is None
    assert queue.remove(-92, 1)["title"] == "one"
    assert queue.move_upcoming(-92, 2, 1) is True
    assert [track["title"] for track in queue.snapshot(-92)] == ["current", "three", "two"]
    assert queue.move_upcoming(-92, 0, 1) is False
    assert queue.move_upcoming(-92, 1, 9) is False
    assert queue.move_upcoming(-92, 1, 1) is True
    assert queue.now_playing(-92)["title"] == "current"


def test_music_engine_reconciles_desired_state_and_publishes_status(monkeypatch):
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False

        def __init__(self):
            self.stopped = False

        async def stop(self, block=True):
            self.stopped = True

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        old = FakeApp()
        engine.workers[7] = old
        desired = {"_id": 8, "owner_id": 5, "clone_profile": "music", "is_active": True}
        states = []

        async def active(profile):
            assert profile == "music"
            return [desired]

        async def get_bot(bot_id):
            assert bot_id == 8
            return desired

        async def set_state(bot_id, state):
            states.append((bot_id, state))
            return True

        async def fake_start(doc):
            engine.workers[doc["_id"]] = FakeApp()

        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)
        result = await engine.reconcile()
        assert result == {"started": [8], "stopped": [7], "failed": []}
        assert old.stopped is True and set(engine.workers) == {8}
        assert (8, "running") in states and (7, "stopped") in states

    run(scenario())


def test_music_reconcile_reloads_changed_credentials_only_after_confirmed_stop(monkeypatch):
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False
        def __init__(self):
            self.stopped = False
        async def stop(self, block=True):
            self.stopped = True

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        loaded = {"_id": 91, "owner_id": 5, "clone_profile": "music", "is_active": True,
                  "bot_token_encrypted": "enc:bot", "music_session_encrypted": "enc:old-assistant"}
        desired = {**loaded, "music_session_encrypted": "enc:new-assistant"}
        old = FakeApp()
        engine.workers[91] = old
        engine._loaded_configs[91] = engine._config_fingerprint(loaded)
        assert engine._config_fingerprint({**loaded, "owner_id": 6}) != engine._loaded_configs[91]
        assert engine._config_fingerprint({**loaded, "bot_token_encrypted": "enc:rotated"}) != engine._loaded_configs[91]
        states = []

        async def active(profile):
            assert profile == "music"
            return [desired]
        async def get_bot(bot_id):
            assert bot_id == 91
            return desired
        async def set_state(bot_id, state):
            states.append((bot_id, state))
            return True
        async def fake_start(doc):
            assert doc is desired
            engine.workers[91] = FakeApp()

        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)
        result = await engine.reconcile()
        assert result == {"started": [91], "stopped": [91], "failed": []}
        assert old.stopped and engine.workers[91] is not old
        assert engine._loaded_configs[91] == engine._config_fingerprint(desired)
        assert (91, "stopped") in states and (91, "running") in states

    run(scenario())


def test_music_reconcile_retries_uncertain_old_client_before_credential_refresh(monkeypatch):
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FlakyApp:
        is_connected = True
        is_initialized = True
        def __init__(self):
            self.stop_calls = 0
            self.allow_stop = False
        async def stop(self, block=True):
            self.stop_calls += 1
            if self.allow_stop:
                self.is_connected = False
                self.is_initialized = False

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        old_config = {"_id": 92, "owner_id": 5, "clone_profile": "music", "is_active": True,
                      "bot_token_encrypted": "enc:bot", "music_session_encrypted": "enc:old"}
        desired = {**old_config, "music_session_encrypted": "enc:new"}
        old = FlakyApp()
        engine.workers[92] = old
        engine._loaded_configs[92] = engine._config_fingerprint(old_config)
        starts = []
        async def active(_profile): return [desired]
        async def get_bot(_bot_id): return desired
        async def set_state(_bot_id, _state): return True
        async def fake_start(doc):
            starts.append(doc)
            engine.workers[92] = type("NewApp", (), {"is_connected": False, "is_initialized": False})()
        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)

        first = await engine.reconcile()
        assert first == {"started": [], "stopped": [], "failed": [92]}
        assert starts == [] and 92 in engine._uncertain_stops
        old.allow_stop = True
        second = await engine.reconcile()
        assert second == {"started": [92], "stopped": [92], "failed": []}
        assert len(starts) == 1 and 92 not in engine._uncertain_stops

    run(scenario())


def test_concurrent_music_reconciliation_passes_are_serialized(monkeypatch):
    import asyncio
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False
        async def stop(self, block=True):
            pass

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        desired = {"_id": 93, "owner_id": 5, "clone_profile": "music", "is_active": True,
                   "bot_token_encrypted": "enc:bot", "music_session_encrypted": "enc:assistant"}
        first_read = asyncio.Event()
        continue_read = asyncio.Event()
        active_calls = []
        starts = []
        async def active(_profile):
            active_calls.append(1)
            if len(active_calls) == 1:
                first_read.set()
                await continue_read.wait()
            return [desired]
        async def get_bot(_bot_id): return desired
        async def set_state(_bot_id, _state): return True
        async def fake_start(doc):
            starts.append(doc)
            engine.workers[93] = FakeApp()
        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)
        task1 = asyncio.create_task(engine.reconcile())
        await first_read.wait()
        task2 = asyncio.create_task(engine.reconcile())
        await asyncio.sleep(0)
        continue_read.set()
        results = await asyncio.gather(task1, task2)
        assert len(starts) == 1 and len(active_calls) == 2
        assert results[0]["started"] == [93] and results[1]["started"] == []

    run(scenario())


def test_music_reconcile_cleans_orphaned_assistant_before_start(monkeypatch):
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False
        def __init__(self): self.stopped = False
        async def stop(self, block=True): self.stopped = True

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        desired = {"_id": 94, "owner_id": 5, "clone_profile": "music", "is_active": True,
                   "bot_token_encrypted": "enc:bot", "music_session_encrypted": "enc:session"}
        orphan = FakeApp()
        engine._assistants[94] = orphan
        async def active(_profile): return [desired]
        async def get_bot(_bot_id): return desired
        async def set_state(_bot_id, _state): return True
        async def fake_start(doc): engine.workers[94] = FakeApp()
        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)
        result = await engine.reconcile()
        assert result == {"started": [94], "stopped": [94], "failed": []}
        assert orphan.stopped and 94 not in engine._assistants
    run(scenario())


def test_music_desired_stop_clears_failure_backoff_for_next_owner_restart(monkeypatch):
    import music_worker.engine as module
    from music_worker.engine import MusicWorkerEngine

    class FakeApp:
        is_connected = False
        is_initialized = False
        async def stop(self, block=True): pass

    async def scenario():
        engine = MusicWorkerEngine(store=object())
        desired = {"_id": 95, "owner_id": 5, "clone_profile": "music", "is_active": True,
                   "bot_token_encrypted": "enc:bot", "music_session_encrypted": "enc:session"}
        registry = [desired]
        calls = []
        async def active(_profile): return list(registry)
        async def get_bot(_bot_id): return desired
        async def set_state(_bot_id, _state): return True
        async def fake_start(doc):
            calls.append(doc)
            if len(calls) == 1:
                raise RuntimeError("startup failed")
            engine.workers[95] = FakeApp()
        monkeypatch.setattr(module.main_db, "get_active_bots_for_profile", active)
        monkeypatch.setattr(module.main_db, "get_bot", get_bot)
        monkeypatch.setattr(module.main_db, "set_music_runtime_state", set_state)
        monkeypatch.setattr(engine, "_start_locked", fake_start)

        failed = await engine.reconcile()
        assert failed["failed"] == [95] and 95 in engine._start_failures
        registry.clear()
        assert await engine.reconcile() == {"started": [], "stopped": [], "failed": []}
        assert 95 not in engine._start_failures
        registry.append(desired)
        restarted = await engine.reconcile()
        assert restarted["started"] == [95] and len(calls) == 2
    run(scenario())
