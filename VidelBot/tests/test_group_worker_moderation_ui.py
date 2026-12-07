"""End-to-end offline coverage for Group Management moderation replies."""
from pyrogram import enums

from tests.harness import FakeClient, FakeMsg, run
from group_worker.handlers import _BotHandlers
from group_worker.logic import default_settings


class Store:
    def __init__(self, settings=None):
        self.settings = {**default_settings(), **(settings or {})}
        self.actions = []
        self.warns = {}

    async def get_settings(self, bot_id, chat_id):
        return dict(self.settings)

    async def log_action(self, bot_id, chat_id, action, target_id, actor_id, reason=""):
        self.actions.append((bot_id, chat_id, action, target_id, actor_id, reason))

    async def add_warn(self, bot_id, chat_id, user_id, limit):
        key = (bot_id, chat_id, user_id)
        count = self.warns.get(key, 0) + 1
        if count >= int(limit):
            self.warns.pop(key, None)
            return count, True
        self.warns[key] = count
        return count, False

    async def reset_warns(self, bot_id, chat_id, user_id):
        self.warns.pop((bot_id, chat_id, user_id), None)


def _worker_and_message(text, *, settings=None):
    chat_id = -100123
    client = FakeClient()
    client.members[(chat_id, 5)] = enums.ChatMemberStatus.ADMINISTRATOR
    client.members[(chat_id, 99)] = enums.ChatMemberStatus.MEMBER
    store = Store(settings)
    worker = _BotHandlers(bot_id=42, owner_id=777, store=store)
    message = FakeMsg(text, uid=5, chat_type=enums.ChatType.SUPERGROUP,
                      chat_id=chat_id, client=client)
    return worker, client, store, message


def test_group_moderation_uses_group_chat_and_rich_success_card():
    worker, client, store, message = _worker_and_message("/ban 99 repeated spam")

    run(worker._act(client, message, "ban"))

    assert client.called("ban_chat_member")
    assert client.called("ban_chat_member")[0][1] == (-100123, 99)
    assert store.actions == [(42, -100123, "ban", 99, 5, "repeated spam")]
    assert message.replies and "⚖️" in message.replies[0]
    assert "repeated spam" in message.replies[0] and "99" in message.replies[0]


def test_warning_feedback_tracks_threshold_without_escalating_early():
    worker, client, store, message = _worker_and_message("/warn 99 repeated spam")

    run(worker._act(client, message, "warn"))

    assert store.actions == [(42, -100123, "warn", 99, 5, "repeated spam")]
    assert store.warns[(42, -100123, 99)] == 1
    assert not client.called("restrict_chat_member")
    assert "Warning 1 of 3 issued" in message.replies[0]


def test_timed_moderation_requires_and_applies_a_duration():
    worker, client, store, missing = _worker_and_message("/tmute 99")
    run(worker._act(client, missing, "tmute"))
    assert not client.called("restrict_chat_member")
    assert "duration is required" in missing.replies[0]

    worker, client, store, message = _worker_and_message("/tmute 99 30m spam")
    run(worker._act(client, message, "tmute"))
    call = client.called("restrict_chat_member")[0]
    assert call[1][0:2] == (-100123, 99)
    assert call[2]["until_date"] is not None
    assert store.actions[0][2:] == ("tmute", 99, 5, "spam")
    assert "30m" in message.replies[0]


def test_failed_moderation_returns_actionable_safe_reply():
    worker, client, store, message = _worker_and_message("/ban 99")
    client.fail.add("ban_chat_member")

    run(worker._act(client, message, "ban"))

    assert message.replies and "No action completed" in message.replies[0]
    assert "Check my permissions" in message.replies[0]
    assert not store.actions


def test_moderation_fails_closed_without_a_verifiable_actor():
    worker, client, store, message = _worker_and_message("/ban 99")
    message.from_user = None

    run(worker._act(client, message, "ban"))

    assert "couldn't verify" in message.replies[0]
    assert not client.called("ban_chat_member")
