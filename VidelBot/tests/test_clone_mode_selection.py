"""Mode selection persists onto new clone registrations and failure alerts reach owners."""
from tests.harness import FakeClient, FakeMsg, FakeQuery, no_botapi, reset_db, run
from filestore.main_bot.plugins import create_bot, my_bots


def setup(monkeypatch):
    from core import rich

    async def edit_rich(message, doc, reply_markup=None):
        return await message.edit_text(doc.classic(), reply_markup=reply_markup)

    monkeypatch.setattr(rich, "edit", edit_rich)
    run(reset_db())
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


def test_supervisor_start_failure_emits_sanitized_clonefailed_for_all_owners(monkeypatch):
    from core import botlog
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
    assert "never-include" not in captured[0][1]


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
