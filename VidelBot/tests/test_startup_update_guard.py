"""A main-bot restart must not execute messages that arrived while it was offline."""
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace


ROOT = Path(__file__).resolve().parents[1]
MIDDLEWARE = ROOT / "core" / "middleware.py"
RUN = ROOT / "run.py"


def _load_prestart_predicate():
    tree = ast.parse(MIDDLEWARE.read_text(encoding="utf-8"))
    function = next(
        node for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "_is_prestart_message"
    )
    namespace = {}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(MIDDLEWARE), "exec"), namespace)
    return namespace["_is_prestart_message"]


def test_startup_guard_discards_offline_backlog_but_allows_fresh_messages():
    before_start = _load_prestart_predicate()
    ready_at = datetime.now(timezone.utc).timestamp()
    old_message = SimpleNamespace(date=datetime.fromtimestamp(ready_at - 20, timezone.utc))
    same_second_message = SimpleNamespace(date=datetime.fromtimestamp(int(ready_at), timezone.utc))
    fresh_message = SimpleNamespace(date=datetime.fromtimestamp(ready_at + 2, timezone.utc))
    unknown_date = SimpleNamespace(date=None)

    assert before_start(old_message, None)
    assert before_start(old_message, ready_at)
    assert before_start(same_second_message, ready_at)
    assert not before_start(fresh_message, ready_at)
    assert not before_start(unknown_date, ready_at)


def test_startup_guard_is_armed_before_login_and_released_only_after_start():
    tree = ast.parse(RUN.read_text(encoding="utf-8"))
    main = next(
        node for node in tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "main"
    )
    calls = [
        node.func.id
        for node in sorted(ast.walk(main), key=lambda item: getattr(item, "lineno", 0))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    assert calls.index("begin_update_startup") < calls.index("start_with_retry")
    assert calls.index("start_with_retry") < calls.index("mark_update_startup_complete")

    middleware_tree = ast.parse(MIDDLEWARE.read_text(encoding="utf-8"))
    stale_gate = next(
        node for node in middleware_tree.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "drop_replayed_messages"
    )
    assert any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_is_prestart_message"
        for node in ast.walk(stale_gate)
    )
