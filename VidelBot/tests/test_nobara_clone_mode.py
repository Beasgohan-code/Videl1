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


def test_restore_keeps_existing_filestore_profile():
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


def test_nobara_process_runtime_is_clone_scoped_and_disables_unsafe_admin_modules():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "nobara_worker"
    config = (root / "config.py").read_text()
    loader = (root / "Nobara" / "__main__.py").read_text()
    runtime = (root / "run_clone.py").read_text()
    assert "NOBARA_DATABASE_NAME" in config
    assert "NOBARA_RUNTIME_ID" in runtime or "NOBARA_BOT_ID" in runtime
    assert '"eval.py", "git.py"' in loader
    assert 'filename == "music.py"' in loader
    assert "NOBARA_READY:" in runtime
