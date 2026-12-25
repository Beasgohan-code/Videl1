"""Mode selection persists onto new clone registrations and failure alerts reach owners."""
from tests.harness import FakeClient, FakeMsg, FakeQuery, no_botapi, reset_db, run
from filestore.main_bot.plugins import create_bot, my_bots


def setup(monkeypatch, *, reset=True):
    from core import rich

    async def edit_rich(message, doc, reply_markup=None):
        return await message.edit_text(doc.classic(), reply_markup=reply_markup)

    monkeypatch.setattr(rich, "edit", edit_rich)
    if reset:
        run(reset_db())
    else:
        run(create_bot.main_db.bots.delete_many({}))
    no_botapi()
    create_bot._creation_state.clear()


def test_filestore_mode_choice_is_saved_through_token_verification(monkeypatch):
    setup(monkeypatch)
    query = FakeQuery("create_bot", uid=123)
    run(create_bot.create_bot_callback(FakeClient(), query))
    state = create_bot._creation_state[123]
    mode = FakeQuery(f"clone_setup_{state['creation_control_nonce']}_filestore", uid=123,
                     message=query.message)
    run(create_bot.creation_control_callback(FakeClient(), mode))
    assert state["data"]["clone_profile"] == "filestore"
    assert state["creation_control_stage"] == "choice"

    async def verified(_token):
        return {"id": 123456, "username": "sample_file_bot", "first_name": "Sample"}

    monkeypatch.setattr(create_bot, "validate_bot_token", verified)
    status = FakeMsg("status")
    assert run(create_bot.accept_token(FakeClient(), 123, "synthetic-token", status,
                                       expected_state=state))
    assert state["data"]["clone_profile"] == "filestore"
    assert "File Store uses it" in status.text
    assert "Nobara uses it" not in status.text


def test_selected_manager_mode_is_not_silently_replaced_when_restoring_filestore_clone(monkeypatch):
    setup(monkeypatch, reset=False)
    bot_id = 123457
    saved = run(create_bot.main_db.add_bot(
        bot_id, 123, "old-encrypted-token", "saved_bot", -100,
        clone_profile="filestore",
    ))
    run(create_bot.main_db.bots.update_one(
        {"_id": bot_id}, {"$set": {"is_deleted": True, "is_active": False}},
    ))

    query = FakeQuery("create_bot", uid=123)
    run(create_bot.create_bot_callback(FakeClient(), query))
    state = create_bot._creation_state[123]
    mode = FakeQuery(f"clone_setup_{state['creation_control_nonce']}_nobara", uid=123,
                     message=query.message)
    run(create_bot.creation_control_callback(FakeClient(), mode))

    async def verified(_token):
        return {"id": bot_id, "username": "saved_bot", "first_name": "Saved"}

    monkeypatch.setattr(create_bot, "validate_bot_token", verified)
    status = FakeMsg("status")
    assert run(create_bot.accept_token(
        FakeClient(), 123, "new-token", status, expected_state=state,
    ))
    assert state["data"]["clone_profile"] == "nobara"
    assert state["data"]["restore_mode_changed"] is True
    assert "This clone will run as Manager" in status.text
    assert "previous runtime remains in its separate database" in status.text
    assert saved["clone_profile"] == "filestore"


def test_manager_start_completes_after_readiness_and_logs_username(monkeypatch, tmp_path):
    import asyncio
    import filestore.worker_bot.engine as engine_module
    from filestore.worker_bot.engine import WorkerEngine, _ManagerWorkerProcess

    bot_id = 123457
    engine = WorkerEngine()
    bot_doc = {"_id": bot_id, "owner_id": 123, "bot_username": "sample_manager_bot",
               "clone_profile": "nobara", "bot_token_encrypted": "encrypted"}
    monkeypatch.setenv("NOBARA_RUNTIME_ROOT", str(tmp_path))
    monkeypatch.setattr(engine_module, "decrypt_token", lambda _token: "synthetic-token")

    class Stdout:
        def __init__(self):
            self.lines = [f"NOBARA_READY:{bot_id}:sample_manager_bot\n".encode(), b""]

        async def readline(self):
            return self.lines.pop(0)

    class Process:
        pid = 12345
        returncode = None

        def __init__(self):
            self.stdout = Stdout()

        async def wait(self):
            await asyncio.Future()

    async def spawn_process(*_args, **_kwargs):
        return Process()

    monkeypatch.setattr(engine_module.asyncio, "create_subprocess_exec", spawn_process)
    result = run(engine._start_manager_worker_locked(bot_doc))
    worker = engine.get_worker(bot_id)

    assert result is None
    assert isinstance(worker, _ManagerWorkerProcess)
    assert worker.me.username == "sample_manager_bot"
    worker._monitor_task.cancel()

    async def finish_monitor():
        await asyncio.gather(worker._monitor_task, return_exceptions=True)

    run(finish_monitor())
    engine.workers.clear()


def test_manager_start_replaces_a_stale_filestore_runtime(monkeypatch):
    from filestore.worker_bot.engine import WorkerEngine

    bot_id = 123458
    engine = WorkerEngine()
    starts = []

    class StaleFileStoreWorker:
        is_connected = True
        is_initialized = True

        async def stop(self, block=True):
            self.is_connected = False
            self.is_initialized = False

    stale = StaleFileStoreWorker()
    engine.workers[bot_id] = stale

    async def start_manager(bot_doc):
        starts.append(bot_doc["clone_profile"])
        return "manager-started"

    monkeypatch.setattr(engine, "_start_manager_worker_locked", start_manager)
    result = run(engine._start_worker_locked({"_id": bot_id, "clone_profile": "nobara"}))

    assert result == "manager-started"
    assert starts == ["nobara"]
    assert stale.is_connected is False
    assert bot_id not in engine.workers
    assert engine.get_worker_profile(bot_id) is None


def test_manager_start_waits_for_dead_worker_monitor_before_restarting(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from filestore.worker_bot.engine import WorkerEngine, _ManagerWorkerProcess

    bot_id = 123460
    engine = WorkerEngine()
    starts = []
    bot_doc = {"_id": bot_id, "clone_profile": "nobara"}
    dead = _ManagerWorkerProcess(bot_id, SimpleNamespace(returncode=1), None, None, bot_doc)
    engine.workers[bot_id] = dead

    async def start_manager(_bot_doc):
        starts.append(True)
        return "restarted"

    async def monitor_exit():
        await asyncio.sleep(0)
        if engine.workers.get(bot_id) is dead:
            engine.workers.pop(bot_id)

    async def exercise():
        dead._monitor_task = asyncio.create_task(monitor_exit())
        monkeypatch.setattr(engine, "_start_manager_worker_locked", start_manager)
        return await engine._start_worker_locked(bot_doc)

    result = run(exercise())
    assert result == "restarted"
    assert starts == [True]
    assert bot_id not in engine.workers


def test_mode_mismatch_does_not_start_replacement_when_old_worker_stop_is_uncertain(monkeypatch):
    import pytest
    from filestore.worker_bot.engine import WorkerEngine

    bot_id = 123459
    engine = WorkerEngine()
    starts = []

    class UncertainFileStoreWorker:
        is_connected = True
        is_initialized = True

        async def stop(self, block=True):
            # Keep the runtime marked live so the replacement is correctly blocked.
            return None

    stale = UncertainFileStoreWorker()
    engine.workers[bot_id] = stale

    async def start_manager(_bot_doc):
        starts.append(True)

    monkeypatch.setattr(engine, "_start_manager_worker_locked", start_manager)
    with pytest.raises(RuntimeError, match="Previous clone stop could not be confirmed"):
        run(engine._start_worker_locked({"_id": bot_id, "clone_profile": "nobara"}))

    assert starts == []
    assert engine._uncertain_stops[bot_id] is stale


def test_supervisor_start_failure_emits_sanitized_clonefailed_for_all_owners(monkeypatch):
    from core import botlog
    import config
    monkeypatch.setattr(config, "BATBIN_LOGS_ENABLED", False)
    from filestore.worker_bot.engine import WorkerEngine

    captured = []

    async def event(tag, body, **kwargs):
        captured.append((tag, body, kwargs))

    monkeypatch.setattr(botlog, "event", event)
    run(WorkerEngine()._report_start_failure(
        {"_id": 123456, "owner_id": 123, "bot_username": "sample_file_bot",
         "clone_profile": "nobara", "bot_token_encrypted": "never-include"},
        RuntimeError("never-include"),
    ))

    assert captured[0][0] == "CloneFailed"
    assert captured[0][2]["dm"] is True
    assert "sample_file_bot" in captured[0][1]
    assert "<b>Mode:</b> Manager" in captured[0][1]
    assert "Recent error logs" in captured[0][1]
    assert "never-include" not in captured[0][1]


def test_clone_failed_owner_alert_includes_manager_mode_and_batbin_link(monkeypatch):
    from core import botlog, batbin
    from filestore.worker_bot.engine import WorkerEngine
    import config

    captured = []

    async def event(tag, body, **kwargs):
        captured.append((tag, body, kwargs))

    async def publish(_text):
        return "https://batbin.me/test-log"

    monkeypatch.setattr(botlog, "event", event)
    monkeypatch.setattr(botlog, "_client", FakeClient())
    monkeypatch.setattr(batbin, "publish", publish)
    monkeypatch.setattr(config, "BATBIN_LOGS_ENABLED", True)
    run(WorkerEngine()._report_start_failure(
            {"_id": 987654, "owner_id": 123, "bot_username": "sample_manager_bot",
             "clone_profile": "nobara", "bot_token_encrypted": "never-post-this"},
            RuntimeError("Manager clone exited before startup completed"),
        ))

    tag, body, kwargs = captured[0]
    assert tag == "CloneFailed" and kwargs["dm"] is True
    assert "<b>Mode:</b> Manager" in body
    assert "https://batbin.me/test-log" in body
    assert "Nobara" not in body and "never-post-this" not in body


def test_unexpected_manager_process_exit_is_reported_with_local_logs(monkeypatch):
    import config
    from core import botlog
    from filestore.worker_bot.engine import WorkerEngine, _ManagerWorkerProcess

    monkeypatch.setattr(config, "BATBIN_LOGS_ENABLED", False)
    captured = []

    async def event(tag, body, **kwargs):
        captured.append((tag, body, kwargs))

    monkeypatch.setattr(botlog, "event", event)

    class Process:
        returncode = 17

        async def wait(self):
            return self.returncode

    engine = WorkerEngine()
    bot = {"_id": 123456, "owner_id": 123, "bot_username": "manager_test_bot",
           "clone_profile": "nobara", "bot_token_encrypted": "not-a-real-secret"}
    worker = _ManagerWorkerProcess(123456, Process(), object(), None, bot)
    engine.workers[123456] = worker
    run(engine._monitor_manager_exit(worker))

    assert 123456 not in engine.workers
    assert captured[0][0] == "CloneFailed" and captured[0][2]["dm"] is True
    assert "Manager worker exited unexpectedly (code 17)" in captured[0][1]
    assert "<b>Mode:</b> Manager" in captured[0][1]


def test_failure_excerpt_hides_owner_ids_and_rebrands_runtime_name():
    from filestore.worker_bot.engine import WorkerEngine

    text = WorkerEngine()._sanitized_failure_logs(
        {"_id": 123456, "owner_id": 6265999542, "clone_profile": "nobara"},
        "Manager clone exited before startup completed",
    )
    assert "Manager" in text
    assert "Nobara" not in text
    assert "6265999542" not in text


def test_failure_excerpt_redacts_short_owner_and_log_channel_ids():
    from filestore.worker_bot.engine import WorkerEngine

    text = WorkerEngine()._sanitized_failure_logs(
        {"_id": 987654, "owner_id": 123, "log_channel_id": -100456,
         "clone_profile": "nobara"},
        "Runtime reported IDs 123 and -100456; adjacent values 9123 and -1004567 stay intact.",
    )
    assert "[redacted owner id]" in text
    assert "[redacted log channel id]" in text
    assert "9123" in text and "-1004567" in text


def test_clone_failed_log_is_always_sent_to_owner_dms(monkeypatch):

    captured = []

    async def event(tag, body, **kwargs):
        captured.append((tag, body, kwargs))

    from core import botlog
    monkeypatch.setattr(botlog, "event", event)
    user = type("User", (), {"id": 123, "first_name": "Owner", "username": "owner", "language_code": "en"})()
    bot = {"_id": 123456, "bot_username": "sample_file_bot"}
    run(my_bots._clone_log(FakeClient(), "CloneFailed", user, bot,
                           "<b>❌ Start could not be confirmed.</b>"))

    assert len(captured) == 1
    assert captured[0][0] == "CloneFailed"
    assert captured[0][2]["dm"] is True
