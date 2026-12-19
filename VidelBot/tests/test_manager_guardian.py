import ast
import asyncio
import importlib.util
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from mongomock_motor import AsyncMongoMockClient
from pyrogram.enums import ChatMemberStatus, ChatType, MessageMediaType
from pyrogram.types import ChatMember, ChatPrivileges


_WORKER_ROOT = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara"
_HELPER_PATH = _WORKER_ROOT / "helper" / "guardian.py"
_SPEC = importlib.util.spec_from_file_location("manager_guardian_helpers", _HELPER_PATH)
_GUARDIAN = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_GUARDIAN)


def test_guardian_timer_parser_accepts_compound_values_and_off():
    assert _GUARDIAN.parse_delay("10s") == 10
    assert _GUARDIAN.parse_delay("1m30s") == 90
    assert _GUARDIAN.parse_delay("2h") == 7200
    assert _GUARDIAN.parse_delay("6h") == 21600
    assert _GUARDIAN.parse_delay("OFF") is None
    assert _GUARDIAN.format_delay(5410) == "1h30m10s"


@pytest.mark.parametrize("value", ["", "0s", "1", "30", "1m30", "30s1m", "6h1s", "7h", "1d"])
def test_guardian_timer_parser_rejects_invalid_or_out_of_range_values(value):
    with pytest.raises(ValueError):
        _GUARDIAN.parse_delay(value)


def test_guardian_admin_check_requires_both_relevant_rights():
    owner = ChatMember(status=ChatMemberStatus.OWNER)
    full_admin = ChatMember(
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=ChatPrivileges(can_restrict_members=True, can_promote_members=True),
    )
    ban_only = ChatMember(
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=ChatPrivileges(can_restrict_members=True, can_promote_members=False),
    )
    member = ChatMember(status=ChatMemberStatus.MEMBER)

    assert _GUARDIAN.has_guardian_admin_rights(owner)
    assert _GUARDIAN.has_guardian_admin_rights(full_admin)
    assert not _GUARDIAN.has_guardian_admin_rights(ban_only)
    assert not _GUARDIAN.has_guardian_admin_rights(member)
    assert _GUARDIAN.has_guardian_delete_permission(owner)
    assert _GUARDIAN.has_guardian_delete_permission(ChatMember(
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=ChatPrivileges(can_delete_messages=True),
    ))
    assert not _GUARDIAN.has_guardian_delete_permission(member)


def test_guardian_media_coverage_and_anonymous_sender_verification():
    chat = SimpleNamespace(id=-1001, type=ChatType.SUPERGROUP)
    for media in (
        MessageMediaType.PHOTO,
        MessageMediaType.VIDEO,
        MessageMediaType.VOICE,
        MessageMediaType.AUDIO,
        MessageMediaType.DOCUMENT,
        MessageMediaType.ANIMATION,
        MessageMediaType.STICKER,
        MessageMediaType.VIDEO_NOTE,
    ):
        assert _GUARDIAN.is_guardian_media(SimpleNamespace(media=media))
    assert not _GUARDIAN.is_guardian_media(SimpleNamespace(media=MessageMediaType.WEB_PAGE))

    verified = SimpleNamespace(chat=chat, sender_chat=SimpleNamespace(id=chat.id), from_user=None)
    linked_channel = SimpleNamespace(chat=chat, sender_chat=SimpleNamespace(id=-1002), from_user=None)
    visible_user = SimpleNamespace(chat=chat, sender_chat=SimpleNamespace(id=chat.id), from_user=object())
    assert _GUARDIAN.is_verified_anonymous_admin_message(verified)
    assert not _GUARDIAN.is_verified_anonymous_admin_message(linked_channel)
    assert not _GUARDIAN.is_verified_anonymous_admin_message(visible_user)


def _load_guardian_db_functions(collections):
    source = (_WORKER_ROOT / "database" / "guardian_db.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    body = [node for node in tree.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
    namespace = {"datetime": datetime, **collections}
    exec(compile(ast.Module(body=body, type_ignores=[]), "Guardian database accessors", "exec"), namespace)
    return namespace


def test_guardian_settings_permits_and_timer_records_are_durable_and_scoped():
    async def exercise():
        db = AsyncMongoMockClient().guardian_test
        funcs = _load_guardian_db_functions({
            "guardian_settings_collection": db.settings,
            "guardian_permits_collection": db.permits,
            "guardian_timers_collection": db.timers,
        })

        defaults = await funcs["get_settings"](-1001)
        assert defaults["enabled"] is False
        assert defaults["edit_delay_seconds"] is None
        await funcs["update_settings"](-1001, {"enabled": True, "edit_delay_seconds": 30})
        await funcs["update_settings"](-1002, {"enabled": True, "media_delay_seconds": 60})
        assert (await funcs["get_settings"](-1001))["edit_delay_seconds"] == 30
        assert (await funcs["get_settings"](-1001))["media_delay_seconds"] is None

        await funcs["add_permit"](-1001, 501, username="trusted", first_name="Trusted", added_by=12)
        assert await funcs["is_permitted"](-1001, 501)
        assert not await funcs["is_permitted"](-1002, 501)
        assert (await funcs["list_permits"](-1001))[0]["username"] == "trusted"
        assert (await funcs["find_permit_by_username"](-1001, "@TRUSTED"))["user_id"] == 501

        due_at = datetime.utcnow() + timedelta(seconds=10)
        await funcs["schedule_deletion"](-1001, 901, "media", due_at, sender_id=501)
        assert await funcs["due_deletions"](datetime.utcnow()) == []
        assert len(await funcs["due_deletions"](due_at + timedelta(seconds=1))) == 1
        await funcs["clear_user_deletions"](-1001, 501)
        assert await funcs["due_deletions"](due_at + timedelta(seconds=1)) == []

        await funcs["remove_permit"](-1001, 501)
        assert not await funcs["is_permitted"](-1001, 501)

    loop = asyncio.new_event_loop()
    try:
        loop.run_until_complete(exercise())
    finally:
        loop.close()
        # Keep the synchronous test suite's default event loop usable afterward.
        asyncio.set_event_loop(asyncio.new_event_loop())
