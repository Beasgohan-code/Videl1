"""MongoDB accessors for per-chat Guardian settings, permits, and deletion timers."""
from datetime import datetime

from Nobara.database import (
    guardian_permits_collection,
    guardian_settings_collection,
    guardian_timers_collection,
)


DEFAULT_SETTINGS = {
    "enabled": False,
    "edit_delay_seconds": None,
    "media_delay_seconds": None,
}


async def get_settings(chat_id):
    document = await guardian_settings_collection.find_one({"chat_id": int(chat_id)}) or {}
    return {**DEFAULT_SETTINGS, **document, "chat_id": int(chat_id)}


async def update_settings(chat_id, fields):
    await guardian_settings_collection.update_one(
        {"chat_id": int(chat_id)},
        {"$set": {"chat_id": int(chat_id), **fields, "updated_at": datetime.utcnow()}},
        upsert=True,
    )


async def add_permit(chat_id, user_id, *, username=None, first_name=None, added_by=None):
    await guardian_permits_collection.update_one(
        {"chat_id": int(chat_id), "user_id": int(user_id)},
        {"$set": {
            "chat_id": int(chat_id),
            "user_id": int(user_id),
            "username": username,
            "username_key": username.casefold() if username else None,
            "first_name": first_name,
            "added_by": int(added_by) if added_by else None,
            "updated_at": datetime.utcnow(),
        }},
        upsert=True,
    )


async def remove_permit(chat_id, user_id):
    result = await guardian_permits_collection.delete_one(
        {"chat_id": int(chat_id), "user_id": int(user_id)}
    )
    return bool(result.deleted_count)


async def is_permitted(chat_id, user_id):
    return bool(await guardian_permits_collection.find_one({
        "chat_id": int(chat_id), "user_id": int(user_id)
    }))


async def find_permit_by_username(chat_id, username):
    key = str(username or "").lstrip("@").casefold()
    if not key:
        return None
    return await guardian_permits_collection.find_one({
        "chat_id": int(chat_id), "username_key": key
    })


async def list_permits(chat_id, *, limit=100):
    cursor = guardian_permits_collection.find({"chat_id": int(chat_id)}).sort("user_id", 1).limit(limit)
    return await cursor.to_list(length=limit)


async def schedule_deletion(chat_id, message_id, kind, due_at, *, sender_id=None):
    now = datetime.utcnow()
    await guardian_timers_collection.update_one(
        {"chat_id": int(chat_id), "message_id": int(message_id), "kind": kind},
        {"$set": {
            "chat_id": int(chat_id),
            "message_id": int(message_id),
            "kind": kind,
            "sender_id": int(sender_id) if sender_id else None,
            "due_at": due_at,
            "updated_at": now,
            "attempts": 0,
        }, "$setOnInsert": {"created_at": now}},
        upsert=True,
    )


async def clear_deletions(chat_id, kind=None):
    query = {"chat_id": int(chat_id)}
    if kind:
        query["kind"] = kind
    await guardian_timers_collection.delete_many(query)


async def clear_user_deletions(chat_id, user_id):
    await guardian_timers_collection.delete_many({
        "chat_id": int(chat_id), "sender_id": int(user_id)
    })


async def clear_message_deletions(chat_id, message_id):
    await guardian_timers_collection.delete_many({
        "chat_id": int(chat_id), "message_id": int(message_id)
    })


async def due_deletions(now, *, limit=100):
    cursor = guardian_timers_collection.find({"due_at": {"$lte": now}}).sort("due_at", 1).limit(limit)
    return await cursor.to_list(length=limit)


async def remove_deletion(task_id):
    await guardian_timers_collection.delete_one({"_id": task_id})


async def retry_deletion(task_id, attempts, due_at):
    await guardian_timers_collection.update_one(
        {"_id": task_id},
        {"$set": {"attempts": int(attempts), "due_at": due_at, "updated_at": datetime.utcnow()}},
    )
