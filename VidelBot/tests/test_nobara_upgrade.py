"""Coverage for Nobara runtime diagnostics and safe owner-controlled restarts."""
from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "filestore" / "worker_bot" / "engine.py"
MUSIC = ROOT / "nobara_worker" / "Nobara" / "modules" / "music.py"
ALIVE = ROOT / "nobara_worker" / "Nobara" / "modules" / "alive.py"
DASHBOARD = ROOT / "filestore" / "main_bot" / "plugins" / "my_bots.py"


def _ast_method(path: Path, class_name: str, method_name: str):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    return next(node for node in cls.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == method_name)


class _AsyncLock:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


def _restart_harness(registry_records, *, stop_ok=True):
    method = _ast_method(ENGINE, "WorkerEngine", "restart_worker")
    namespace = {"main_db": None}
    exec(compile(ast.Module(body=[method], type_ignores=[]), str(ENGINE), "exec"), namespace)
    calls = {"start": [], "report": [], "stop": 0}

    class Registry:
        async def get_bot(self, _bot_id):
            return registry_records.pop(0)

    class Harness:
        restart_worker = namespace["restart_worker"]

        def _operation_lock(self, _bot_id):
            return _AsyncLock()

        def get_worker(self, _bot_id):
            return object()

        async def _stop_worker_locked(self, _bot_id):
            calls["stop"] += 1
            return stop_ok

        async def _start_worker_locked(self, bot):
            calls["start"].append(bot)

        async def _report_start_failure(self, bot, exc):
            calls["report"].append((bot, exc))

    namespace["main_db"] = Registry()
    return Harness(), calls


def test_controlled_restart_uses_latest_saved_clone_settings_atomically():
    first = {"_id": 901, "clone_profile": "nobara", "settings": {"label": "before"}}
    latest = {"_id": 901, "clone_profile": "nobara", "settings": {"label": "latest"}}
    worker, calls = _restart_harness([first, latest])

    asyncio.run(worker.restart_worker(901))

    assert calls["stop"] == 1
    assert calls["start"] == [latest]
    assert calls["report"] == []


def test_controlled_restart_refuses_uncertain_stop_and_does_not_start_again():
    bot = {"_id": 902, "clone_profile": "nobara", "settings": {}}
    worker, calls = _restart_harness([bot], stop_ok=False)

    try:
        asyncio.run(worker.restart_worker(902))
    except RuntimeError as exc:
        assert str(exc) == "Previous clone stop could not be confirmed"
    else:
        raise AssertionError("restart continued after an uncertain stop")

    assert calls["start"] == []
    assert calls["report"]


def test_restart_does_not_apply_a_clone_profile_changed_mid_operation():
    old = {"_id": 903, "clone_profile": "nobara", "settings": {}}
    changed = {"_id": 903, "clone_profile": "filestore", "settings": {}}
    worker, calls = _restart_harness([old, changed])

    try:
        asyncio.run(worker.restart_worker(903))
    except RuntimeError as exc:
        assert str(exc) == "Clone record changed during restart"
    else:
        raise AssertionError("restart crossed a profile change")

    assert calls["start"] == []


def test_music_health_exposes_only_readiness_state_not_the_session_value():
    tree = ast.parse(MUSIC.read_text(encoding="utf-8"))
    fn = next(node for node in tree.body
              if isinstance(node, ast.FunctionDef) and node.name == "get_voice_status")
    namespace = {
        "config": SimpleNamespace(MUSIC_SESSION="super-secret-session"),
        "_assistant": object(), "_calls": object(), "_voice_error": None,
    }
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(MUSIC), "exec"), namespace)
    status = namespace["get_voice_status"]()

    assert status == {"session_configured": True, "assistant_ready": True, "error": None}
    assert "super-secret-session" not in repr(status)
    namespace["_assistant"] = None
    namespace["_calls"] = None
    namespace["_voice_error"] = "RuntimeError"
    assert namespace["get_voice_status"]()["error"] == "RuntimeError"


def test_alive_reports_music_health_and_dashboard_offers_owner_restart():
    alive = ALIVE.read_text(encoding="utf-8")
    dashboard = DASHBOARD.read_text(encoding="utf-8")
    assert "get_voice_status" in alive
    assert '"Music assistant", voice_status' in alive
    assert "UPSTREAM_COMMIT" in alive
    tree = ast.parse(dashboard)
    callback = next(node for node in tree.body
                    if isinstance(node, ast.AsyncFunctionDef)
                    and node.name == "restart_nobara_callback")
    calls = {node.func.id for node in ast.walk(callback)
             if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)}
    constants = {node.value for node in ast.walk(callback) if isinstance(node, ast.Constant)}
    attributes = {node.attr for node in ast.walk(callback) if isinstance(node, ast.Attribute)}
    assert "_dashboard_identity" in calls
    assert {"owner_id", "clone_profile"}.issubset(constants)
    assert "restart_worker" in attributes
