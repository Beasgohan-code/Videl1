"""Nobara is the default new clone mode; saved File Store stays File Store."""
from tests.harness import load_all, run

load_all()


def test_clone_registration_saves_nobara_profile():
    from mongomock_motor import AsyncMongoMockClient
    from filestore.database.main_db import MainDB

    db = MainDB.__new__(MainDB)
    db.bots = AsyncMongoMockClient().registry.bots
    saved = run(db.add_bot(53001, 7, "encrypted-token", "nobara_bot", -100,
                           clone_profile="nobara"))
    assert saved["clone_profile"] == "nobara"
    active = run(db.get_all_active_bots())
    assert len(active) == 1
    assert active[0]["_id"] == saved["_id"]
    assert active[0]["clone_profile"] == "nobara"


def test_restore_keeps_existing_filestore_profile_when_filestore_is_selected():
    from mongomock_motor import AsyncMongoMockClient
    from filestore.database.main_db import MainDB

    db = MainDB.__new__(MainDB)
    db.bots = AsyncMongoMockClient().registry.bots
    original = run(db.add_bot(53002, 8, "old-token", "filestore_bot", -100,
                              clone_profile="filestore"))
    run(db.bots.update_one({"_id": 53002}, {"$set": {"is_deleted": True, "is_active": False}}))
    restored = run(db.add_bot(53002, 8, "new-token", "filestore_bot", -101,
                              restore_deleted=True, expected_old_token="old-token",
                              clone_profile="filestore"))
    assert restored["clone_profile"] == "filestore"
    assert restored["settings"] == original["settings"]


def test_restore_applies_selected_manager_mode_without_deleting_saved_settings():
    from mongomock_motor import AsyncMongoMockClient
    from filestore.database.main_db import MainDB

    db = MainDB.__new__(MainDB)
    db.bots = AsyncMongoMockClient().registry.bots
    run(db.add_bot(53003, 8, "old-token", "saved_bot", -100,
                   clone_profile="filestore"))
    original = run(db.get_bot(53003))
    run(db.bots.update_one(
        {"_id": 53003},
        {"$set": {"is_deleted": True, "is_active": False,
                   "settings.start_message": "Keep my welcome", "legacy_data": {"keep": True}}},
    ))
    restored = run(db.add_bot(53003, 8, "new-token", "saved_bot", -101,
                              restore_deleted=True, expected_old_token="old-token",
                              clone_profile="nobara"))
    assert restored["clone_profile"] == "nobara"
    assert restored["settings"]["start_message"] == "Keep my welcome"
    assert restored["legacy_data"] == {"keep": True}
    assert restored["created_at"] == original["created_at"]


def test_nobara_profile_is_supported_by_clone_status_and_old_profiles_remain_unsupported():
    from filestore.main_bot.plugins.clone_lifecycle import status_of

    assert status_of({"clone_profile": "nobara"}, True) == ("🟢", "ʀᴜɴɴɪɴɢ")
    assert status_of({"clone_profile": "retired-mode"}, True) == ("❔", "unsupported legacy mode")


def test_manager_runtime_regex_patterns_compile_under_current_python():
    import ast
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara"
    failures = []
    for source in root.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            function = node.func
            name = function.attr if isinstance(function, ast.Attribute) else ""
            if name not in {"regex", "compile"} or not node.args:
                continue
            pattern = node.args[0]
            if isinstance(pattern, ast.Constant) and isinstance(pattern.value, str):
                try:
                    re.compile(pattern.value)
                except re.error as exc:
                    failures.append(f"{source}:{node.lineno}: {exc}: {pattern.value!r}")
    assert not failures, "Invalid Manager regex patterns:\n" + "\n".join(failures)


def test_manager_pyrogram_root_imports_exist_in_installed_runtime():
    import ast
    from pathlib import Path
    import pyrogram

    root = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara"
    missing = []
    for source in root.rglob("*.py"):
        tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == "pyrogram":
                missing.extend(
                    f"{source}:{node.lineno}: pyrogram.{alias.name}"
                    for alias in node.names
                    if alias.name != "*" and not hasattr(pyrogram, alias.name)
                )
    assert not missing, "Unavailable Pyrogram root imports:\n" + "\n".join(missing)


def test_manager_chatbot_ignores_non_reply_messages_without_error():
    import ast
    from pathlib import Path
    from types import SimpleNamespace
    from tests.harness import run

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "chatbot.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    handler = next(node for node in tree.body
                   if isinstance(node, ast.AsyncFunctionDef) and node.name == "handle_chatbot")
    decorator = handler.decorator_list[0]
    message_filter = decorator.args[0]
    expected_filter = ast.parse("filters.group & filters.reply & filters.text", mode="eval").body
    assert ast.dump(message_filter) == ast.dump(expected_filter)

    handler.decorator_list = []
    calls = []

    async def chatbot_enabled(_chat_id):
        calls.append(_chat_id)
        return True

    namespace = {
        "Client": object,
        "Message": object,
        "config": SimpleNamespace(BOT_ID=777, BRAINSHOP_API_KEY=""),
        "is_chatbot_enabled": chatbot_enabled,
    }
    exec(compile(ast.Module(body=[handler], type_ignores=[]), str(source), "exec"), namespace)

    class ClientStub:
        async def send_chat_action(self, *_args, **_kwargs):
            raise AssertionError("non-reply message must not trigger chatbot work")

    class MessageStub:
        from_user = SimpleNamespace(id=123)
        chat = SimpleNamespace(id=-100)
        reply_to_message = None
        replies = []

        async def reply_text(self, text):
            self.replies.append(text)

    run(namespace["handle_chatbot"](ClientStub(), MessageStub()))
    MessageStub.reply_to_message = SimpleNamespace(from_user=None)
    run(namespace["handle_chatbot"](ClientStub(), MessageStub()))
    MessageStub.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=456))
    run(namespace["handle_chatbot"](ClientStub(), MessageStub()))
    assert calls == []

    MessageStub.reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=777))
    run(namespace["handle_chatbot"](ClientStub(), MessageStub()))
    assert calls == [-100]
    assert "API key is not configured" in MessageStub.replies[-1]


def test_nobara_dm_commands_and_bot_replies_show_typing_safely():
    import ast
    import re
    from pathlib import Path
    from types import SimpleNamespace
    from tests.harness import run

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "dm_activity.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    handler = next(node for node in tree.body
                   if isinstance(node, ast.AsyncFunctionDef) and node.name == "dm_activity")
    assert ast.dump(handler.decorator_list[0].args[0]) == ast.dump(
        ast.parse("filters.private & filters.text", mode="eval").body)
    handler.decorator_list = []
    helper = next(node for node in tree.body
                  if isinstance(node, ast.FunctionDef) and node.name == "_needs_typing")
    pattern = next(node for node in tree.body
                   if isinstance(node, ast.Assign) and any(
                       isinstance(target, ast.Name) and target.id == "_COMMAND_PATTERN"
                       for target in node.targets))
    actions = []

    async def show_typing(_client, chat_id):
        actions.append((chat_id, "typing"))

    namespace = {
        "re": re,
        "Client": object,
        "Message": object,
        "config": SimpleNamespace(BOT_ID=777, CMD_STARTERS="/!."),
        "show_typing": show_typing,
        "app": object(),
        "filters": SimpleNamespace(private=object(), text=object()),
    }
    exec(compile(ast.Module(body=[pattern, helper, handler], type_ignores=[]), str(source), "exec"), namespace)

    class ClientStub:
        async def send_chat_action(self, chat_id, action):
            actions.append((chat_id, action))

    def message(text=None, reply_user=None):
        reply = SimpleNamespace(from_user=SimpleNamespace(id=reply_user)) if reply_user else None
        return SimpleNamespace(text=text, reply_to_message=reply, chat=SimpleNamespace(id=123))

    run(namespace["dm_activity"](ClientStub(), message("/help")))
    run(namespace["dm_activity"](ClientStub(), message("hi", reply_user=777)))
    run(namespace["dm_activity"](ClientStub(), message("just chatting")))
    run(namespace["dm_activity"](ClientStub(), message("hi", reply_user=456)))
    assert actions == [(123, "typing"), (123, "typing")]


def test_manager_chatbot_upstream_failure_is_temporary_and_secret_free():
    import ast
    from pathlib import Path
    from types import SimpleNamespace
    from tests.harness import run

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "chatbot.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    handler = next(node for node in tree.body
                   if isinstance(node, ast.AsyncFunctionDef) and node.name == "handle_chatbot")
    handler.decorator_list = []
    captured, warnings, disabled = {}, [], []

    class APIClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def get(self, url, params):
            captured.update(url=url, params=params)
            raise OSError("upstream detail includes a secret")

    class ClientStub:
        async def send_chat_action(self, *_args, **_kwargs):
            return None

    class MessageStub:
        from_user = SimpleNamespace(id=123)
        chat = SimpleNamespace(id=-100)
        reply_to_message = SimpleNamespace(from_user=SimpleNamespace(id=777))
        text = "hello"

        def __init__(self):
            self.replies = []

        async def reply_text(self, text):
            self.replies.append(text)

    namespace = {
        "Client": object,
        "Message": object,
        "ChatAction": SimpleNamespace(TYPING="typing"),
        "config": SimpleNamespace(BOT_ID=777, BRAINSHOP_API_KEY="synthetic-secret"),
        "is_chatbot_enabled": lambda _chat_id: _enabled(),
        "disable_chatbot": lambda chat_id: disabled.append(chat_id),
        "httpx": SimpleNamespace(AsyncClient=lambda **_kwargs: APIClient(),
                                  Timeout=lambda *_args, **_kwargs: None),
        "log": SimpleNamespace(warning=lambda *args: warnings.append(args)),
    }

    async def _enabled():
        return True

    exec(compile(ast.Module(body=[handler], type_ignores=[]), str(source), "exec"), namespace)
    message = MessageStub()
    run(namespace["handle_chatbot"](ClientStub(), message))

    assert captured.get("url", "").startswith("https://"), (captured, warnings, message.replies)
    assert captured["params"]["key"] == "synthetic-secret"
    assert message.replies and "temporarily unavailable" in message.replies[-1]
    assert disabled == []
    assert warnings and "OSError" in warnings[0][1]
    assert "synthetic-secret" not in repr(warnings)


def test_manager_sticker_emoji_matcher_does_not_depend_on_pyrogram_emoji_module():
    import ast
    import re
    from pathlib import Path

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "sticker.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    function = next(node for node in tree.body
                    if isinstance(node, ast.FunctionDef) and node.name == "get_emoji_regex")
    namespace = {"re": re}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(source), "exec"), namespace)
    matches = namespace["get_emoji_regex"]().findall("👀 👨🏽‍💻 🇮🇳 1️⃣")
    assert matches == ["👀", "👨🏽‍💻", "🇮🇳", "1️⃣"]


def test_manager_lyricsgenius_constructor_is_compatible_and_optional(caplog):
    import ast
    import logging
    from pathlib import Path
    from types import SimpleNamespace

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "modules" / "mics.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    calls = [node for node in ast.walk(tree)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
             and node.func.attr == "Genius"]
    assert len(calls) == 1
    assert {keyword.arg for keyword in calls[0].keywords} == {"remove_section_headers"}
    assert calls[0].keywords[0].value.value is True

    initializer = next(node for node in tree.body
                       if isinstance(node, ast.FunctionDef) and node.name == "_create_genius_client")
    namespace = {
        "lyricsgenius": SimpleNamespace(Genius=lambda *_args, **_kwargs: object()),
        "logger": logging.getLogger("test.manager.lyricsgenius"),
    }
    exec(compile(ast.Module(body=[initializer], type_ignores=[]), str(source), "exec"), namespace)
    create_client = namespace["_create_genius_client"]
    assert create_client("") is None

    def invalid_token(*_args, **_kwargs):
        raise TypeError("Invalid token")

    namespace["lyricsgenius"].Genius = invalid_token
    with caplog.at_level(logging.WARNING, logger="test.manager.lyricsgenius"):
        assert create_client("bad-token") is None
    assert "Invalid token" not in caplog.text and "bad-token" not in caplog.text


def test_manager_chat_permission_constants_use_supported_pyrogram_fields():
    import ast
    import inspect
    from pathlib import Path
    from pyrogram.types import ChatPermissions

    source = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara" / "helper" / "user.py"
    tree = ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    accepted = set(inspect.signature(ChatPermissions).parameters)
    instances = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name):
            continue
        if node.func.id != "ChatPermissions":
            continue
        invalid = {kw.arg for kw in node.keywords if kw.arg not in accepted}
        assert not invalid, f"Unsupported ChatPermissions arguments at {node.lineno}: {sorted(invalid)}"
        values = {kw.arg: ast.literal_eval(kw.value) for kw in node.keywords}
        # Construct each declaration using the runtime's actual Pyrogram type.
        ChatPermissions(**values)
        for parent in ast.walk(tree):
            if (isinstance(parent, ast.Assign) and parent.value is node
                    and len(parent.targets) == 1 and isinstance(parent.targets[0], ast.Name)):
                instances[parent.targets[0].id] = values
    assert "all_perms" not in instances.get("MUTE", {})
    assert instances["MUTE"]["can_send_messages"] is False
    assert instances["UNMUTE"]["can_send_messages"] is True


def test_nobara_process_runtime_is_clone_scoped_and_skips_unsafe_admin_modules():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "nobara_worker"
    config = (root / "config.py").read_text()
    loader = (root / "Nobara" / "__main__.py").read_text()
    runtime = (root / "run_clone.py").read_text()
    assert "NOBARA_DATABASE_NAME" in config
    assert "NOBARA_RUNTIME_ID" in runtime or "NOBARA_BOT_ID" in runtime
    assert '"eval.py", "git.py"' in loader
    assert 'filename == "music.py"' not in loader
    assert "NOBARA_READY:" in runtime


def test_nobara_music_surface_and_assistant_session_are_clone_scoped():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    music = (root / "nobara_worker" / "Nobara" / "modules" / "music.py").read_text()
    engine = (root / "filestore" / "worker_bot" / "engine.py").read_text()
    dockerfile = (root.parent / "Dockerfile").read_text()
    for command in ("play", "vplay", "playforce", "vplayforce", "queue", "pause", "resume",
                    "skip", "stop", "shuffle", "loop", "seek", "volume", "authusers", "song", "video"):
        assert f'"{command}"' in music
    assert 'f"NOBARA_MUSIC_SESSION_{bot_id}"' in engine
    assert 'redacted_values.append(music_session)' in engine
    assert "pip install --no-deps -r /app/nobara_worker/requirements-voice.txt" in dockerfile
    assert "rich_screen" in music and "rich_image" in music and "colored_button" in music
    assert "_progress_bar" in music and "_refresh_panel" in music
    assert "_queue_card" in music and "qnext" in music and "qprev" in music
    assert "edit_rich" in music and "reply_rich" in music
