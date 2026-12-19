import asyncio
import importlib.util
from pathlib import Path
from types import SimpleNamespace


_HELPER_PATH = (
    Path(__file__).resolve().parents[1]
    / "nobara_worker"
    / "Nobara"
    / "helper"
    / "owner_inbox.py"
)
_SPEC = importlib.util.spec_from_file_location("nobara_owner_inbox", _HELPER_PATH)
_OWNER_INBOX = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_OWNER_INBOX)


class Inbox:
    def __init__(self):
        self.records = {}

    async def update_one(self, key, update, upsert=False):
        self.records[(key["owner_chat_id"], key["owner_message_id"])] = update["$set"]

    async def find_one(self, key):
        return self.records.get((key["owner_chat_id"], key["owner_message_id"]))


class OwnerReply:
    def __init__(self, user_id, reply_to):
        self.from_user = SimpleNamespace(id=900)
        self.chat = SimpleNamespace(id=900)
        self.reply_to_message = reply_to
        self.copies = []
        self.acks = []
        self.copy_error = None

    async def copy(self, user_id, **kwargs):
        self.copies.append((user_id, kwargs))
        if self.copy_error:
            error, self.copy_error = self.copy_error, None
            raise error

    async def reply_text(self, text, **kwargs):
        self.acks.append((text, kwargs))


def test_owner_reply_is_copied_to_original_user_as_a_reply():
    async def scenario():
        inbox = Inbox()
        original = SimpleNamespace(from_user=SimpleNamespace(id=42), id=71)
        forwarded = SimpleNamespace(id=812)
        assert await _OWNER_INBOX.remember_forward(inbox, forwarded, original, 900)

        owner_reply = OwnerReply(42, forwarded)
        handled = await _OWNER_INBOX.relay_owner_reply(
            SimpleNamespace(), owner_reply, inbox, 900
        )

        assert handled is True
        assert owner_reply.copies == [(42, {"reply_to_message_id": 71})]
        assert owner_reply.acks[0][0] == "<blockquote>Reply sent.</blockquote>"

    asyncio.run(scenario())


def test_owner_reply_retries_without_reply_link_when_source_is_deleted():
    async def scenario():
        inbox = Inbox()
        original = SimpleNamespace(from_user=SimpleNamespace(id=44), id=72)
        forwarded = SimpleNamespace(id=814)
        await _OWNER_INBOX.remember_forward(inbox, forwarded, original, 900)

        owner_reply = OwnerReply(44, forwarded)
        owner_reply.copy_error = RuntimeError("MESSAGE_ID_INVALID")
        handled = await _OWNER_INBOX.relay_owner_reply(
            SimpleNamespace(), owner_reply, inbox, 900
        )

        assert handled is True
        assert owner_reply.copies == [
            (44, {"reply_to_message_id": 72}),
            (44, {}),
        ]

    asyncio.run(scenario())


def test_owner_reply_can_route_existing_forward_using_telegram_origin():
    async def scenario():
        forwarded = SimpleNamespace(
            id=813,
            forward_from=None,
            forward_origin=SimpleNamespace(sender_user=SimpleNamespace(id=43)),
        )
        owner_reply = OwnerReply(43, forwarded)

        handled = await _OWNER_INBOX.relay_owner_reply(
            SimpleNamespace(), owner_reply, Inbox(), 900
        )

        assert handled is True
        assert owner_reply.copies == [(43, {})]

    asyncio.run(scenario())


def test_non_owner_or_non_reply_message_is_not_relayed():
    async def scenario():
        inbox = Inbox()
        not_owner = OwnerReply(42, SimpleNamespace(id=813))
        not_owner.from_user.id = 901
        not_owner.chat.id = 901
        handled = await _OWNER_INBOX.relay_owner_reply(
            SimpleNamespace(), not_owner, inbox, 900
        )
        assert handled is False
        assert not_owner.copies == []

        no_reply = OwnerReply(42, None)
        handled = await _OWNER_INBOX.relay_owner_reply(
            SimpleNamespace(), no_reply, inbox, 900
        )
        assert handled is False
        assert no_reply.copies == []

    asyncio.run(scenario())
