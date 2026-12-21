"""Manager admin utility regressions using extracted, side-effect-free helpers."""
import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlencode, urlsplit

from pyrogram.enums import ChatMemberStatus


WORKER_ROOT = Path(__file__).resolve().parents[1] / "nobara_worker" / "Nobara"
ADMIN_PATH = WORKER_ROOT / "modules" / "admin.py"
CHATADMIN_PATH = WORKER_ROOT / "decorator" / "chatadmin.py"


def _load_helpers():
    admin_tree = ast.parse(ADMIN_PATH.read_text(encoding="utf-8"))
    chatadmin_tree = ast.parse(CHATADMIN_PATH.read_text(encoding="utf-8"))
    wanted = {"_bot_can_invite", "_invite_share_url"}
    functions = [node for node in admin_tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in wanted]
    chatadmin_helpers = {
        "_replace_chat_admin_cache", "_member_has_privilege", "_cache_member_privileges",
    }
    functions.extend(
        node for node in chatadmin_tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name in chatadmin_helpers
    )
    namespace = {"ChatMemberStatus": ChatMemberStatus, "urlencode": urlencode}
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(ADMIN_PATH), "exec"), namespace)
    return namespace


def test_admin_cache_reload_replaces_only_the_target_chat():
    helpers = _load_helpers()
    cache = {
        (-1001, 10): {"is_admin": True},
        (-1001, 11): {"is_admin": True},
        (-1002, 20): {"is_admin": True},
    }
    owner = SimpleNamespace(user=SimpleNamespace(id=10), status=ChatMemberStatus.OWNER, privileges=None)
    promoted = SimpleNamespace(
        user=SimpleNamespace(id=12), status=ChatMemberStatus.ADMINISTRATOR,
        privileges=SimpleNamespace(can_delete_messages=True),
    )

    assert helpers["_replace_chat_admin_cache"](cache, -1001, [owner, promoted]) == 2
    assert set(cache) == {(-1001, 10), (-1001, 12), (-1002, 20)}
    assert cache[(-1001, 10)]["is_owner"] is True
    assert cache[(-1001, 12)]["privileges"].can_delete_messages is True


def test_live_member_rights_replace_stale_cache_and_owner_keeps_full_privileges():
    helpers = _load_helpers()
    cache = {(-1001, 10): {"is_admin": True, "privileges": SimpleNamespace(can_delete_messages=True)}}
    member = SimpleNamespace(
        user=SimpleNamespace(id=10),
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=SimpleNamespace(can_delete_messages=False),
    )

    helpers["_cache_member_privileges"](cache, -1001, member)
    assert not helpers["_member_has_privilege"](member, "can_delete_messages")
    assert not cache[(-1001, 10)]["privileges"].can_delete_messages

    owner = SimpleNamespace(status=ChatMemberStatus.OWNER, privileges=None)
    assert helpers["_member_has_privilege"](owner, "can_delete_messages")


def test_bot_invite_permission_checks_the_bot_member_not_default_chat_rights():
    helpers = _load_helpers()

    class Client:
        me = SimpleNamespace(id=99)

        def __init__(self, member):
            self.member = member

        async def get_chat_member(self, chat_id, user_id):
            assert (chat_id, user_id) == (-1001, 99)
            return self.member

        async def get_me(self):
            raise AssertionError("cached bot identity should be used")

    owner = SimpleNamespace(status=ChatMemberStatus.OWNER, privileges=None)
    admin_allowed = SimpleNamespace(
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=SimpleNamespace(can_invite_users=True),
    )
    admin_denied = SimpleNamespace(
        status=ChatMemberStatus.ADMINISTRATOR,
        privileges=SimpleNamespace(can_invite_users=False),
    )
    member = SimpleNamespace(status=ChatMemberStatus.MEMBER, privileges=None)

    async def scenario():
        assert await helpers["_bot_can_invite"](Client(owner), -1001)
        assert await helpers["_bot_can_invite"](Client(admin_allowed), -1001)
        assert not await helpers["_bot_can_invite"](Client(admin_denied), -1001)
        assert not await helpers["_bot_can_invite"](Client(member), -1001)

    asyncio.run(scenario())


def test_invite_share_url_encodes_telegram_invite_query_value():
    helpers = _load_helpers()
    invite = "https://t.me/+a+b/c?x=1&y=2"

    result = urlsplit(helpers["_invite_share_url"](invite))

    assert result.scheme == "https"
    assert result.netloc == "t.me"
    assert result.path == "/share/url"
    assert parse_qs(result.query) == {"url": [invite]}
