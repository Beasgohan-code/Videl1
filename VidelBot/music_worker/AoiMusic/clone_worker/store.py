"""Mongo-backed settings for the clone Music worker, scoped per clone+chat."""
from __future__ import annotations

from datetime import datetime, timezone

from .logic import default_settings, normalize_settings


_TRACK_FIELDS = ("title", "duration", "requested_by", "source")


class MusicWorkerStore:
    def __init__(self, db):
        self._settings = db["music_worker_settings"]
        self._queues = db["music_worker_queues"]
        try:
            self._bots = db["registered_bots"]
        except (KeyError, TypeError):
            self._bots = None
        self._playlists = db["music_worker_playlists"]
        try:
            self._roles = db["music_worker_roles"]
            self._diagnostics = db["music_worker_diagnostics"]
        except (KeyError, TypeError):
            self._roles = self._diagnostics = None

    # ── personal playlists (per clone + user) ───────────────────
    @staticmethod
    def _pkey(bot_id: int, user_id: int, name: str) -> dict:
        return {"bot_id": int(bot_id), "user_id": int(user_id),
                "name": str(name or "").strip().lower()[:40]}

    async def create_playlist(self, bot_id: int, user_id: int, name: str) -> dict:
        key = self._pkey(bot_id, user_id, name)
        await self._playlists.update_one(key, {"$setOnInsert": {"tracks": []}}, upsert=True)
        return await self.get_playlist(bot_id, user_id, name) or {**key, "tracks": []}

    async def get_playlist(self, bot_id: int, user_id: int, name: str) -> dict | None:
        doc = await self._playlists.find_one(self._pkey(bot_id, user_id, name))
        if not doc:
            return None
        return {"name": doc.get("name", ""),
                "tracks": [{k: t.get(k) for k in _TRACK_FIELDS}
                           for t in doc.get("tracks") or [] if isinstance(t, dict)]}

    async def list_playlists(self, bot_id: int, user_id: int) -> list[dict]:
        cursor = self._playlists.find({"bot_id": int(bot_id), "user_id": int(user_id)})
        out = []
        async for doc in cursor:
            out.append({"name": doc.get("name", ""), "tracks": doc.get("tracks") or []})
        return sorted(out, key=lambda d: d["name"])

    async def set_playlist_tracks(self, bot_id: int, user_id: int, name: str,
                                  tracks: list[dict]) -> dict:
        clean = [{k: t.get(k) for k in _TRACK_FIELDS} for t in (tracks or [])[:200]]
        await self._playlists.update_one(
            self._pkey(bot_id, user_id, name), {"$set": {"tracks": clean}}, upsert=True)
        return await self.get_playlist(bot_id, user_id, name) or {"name": name, "tracks": clean}

    async def delete_playlist(self, bot_id: int, user_id: int, name: str) -> bool:
        res = await self._playlists.delete_one(self._pkey(bot_id, user_id, name))
        return bool(getattr(res, "deleted_count", 1))

    @staticmethod
    def _key(bot_id: int, chat_id: int) -> dict:
        return {"bot_id": int(bot_id), "chat_id": int(chat_id)}

    async def get_log_channel(self, bot_id: int) -> int | None:
        """Return this clone's optional playback-log channel, never another bot's."""
        if self._bots is None:
            return None
        doc = await self._bots.find_one({"_id": int(bot_id)})
        channel_id = doc.get("music_log_channel_id") if isinstance(doc, dict) else None
        if type(channel_id) is int and -(2**63) < channel_id < 0:
            return channel_id
        return None

    async def list_music_controllers(self, bot_id: int, *, offset: int = 0,
                                     limit: int = 10) -> tuple[list[int], bool, list[dict]]:
        """Read a bounded page of clone-scoped music-controller roles and audit entries."""
        if self._roles is None:
            raise RuntimeError("role storage unavailable")
        doc = await self._roles.find_one({"bot_id": int(bot_id)}) or {}
        raw_controllers = doc.get("controllers", [])
        if not isinstance(raw_controllers, list):
            raw_controllers = []
        controller_ids = sorted({u for u in raw_controllers
                                 if type(u) is int and 0 < u < 2**63})
        raw_audit = doc.get("audit", [])
        if not isinstance(raw_audit, list):
            raw_audit = []
        offset = min(100, max(0, int(offset)))
        limit = min(20, max(1, int(limit)))
        return (controller_ids[offset:offset + limit],
                offset + limit < len(controller_ids),
                list(reversed(raw_audit[-10:])))

    async def is_music_controller(self, bot_id: int, user_id: int) -> bool:
        if self._roles is None or type(user_id) is not int or user_id <= 0:
            return False
        return await self._roles.find_one(
            {"bot_id": int(bot_id), "controllers": user_id}, {"_id": 1}) is not None

    async def change_music_controller(self, bot_id: int, owner_id: int,
                                      target_id: int, action: str) -> str:
        """Atomically change a per-clone Music-controller role and append audit metadata."""
        if (self._roles is None or self._bots is None or action not in ("add", "remove")
                or type(target_id) is not int or target_id <= 0 or target_id >= 2**63
                or type(owner_id) is not int or owner_id <= 0):
            return "invalid"
        bot = await self._bots.find_one({"_id": int(bot_id)})
        if (not isinstance(bot, dict) or bot.get("owner_id") != owner_id
                or bot.get("clone_profile") != "music" or bot.get("is_deleted") is True):
            return "not_owner"
        if target_id == owner_id:
            return "owner_excluded"
        # One document per clone lets the membership change and audit append be
        # atomic in MongoDB. This does not grant Telegram group-admin or owner rights.
        try:
            await self._roles.create_index([("bot_id", 1)], unique=True,
                                          name="music_worker_roles_bot_id_unique")
        except Exception:
            # Existing collections may not support index creation (test doubles);
            # the single-controller service still serializes its own mutations.
            pass
        existing = await self._roles.find_one({"bot_id": int(bot_id)})
        controllers = set((existing or {}).get("controllers", []))
        if action == "add" and target_id in controllers:
            return "unchanged"
        if action == "remove" and target_id not in controllers:
            return "unchanged"
        if action == "add" and len(controllers) >= 100:
            return "limit"
        audit = {"action": action, "actor_id": owner_id, "target_id": target_id,
                 "at": datetime.now(timezone.utc)}
        if existing is None:
            if action == "remove":
                return "unchanged"
            await self._roles.update_one(
                {"bot_id": int(bot_id)},
                {"$setOnInsert": {"controllers": [target_id], "audit": [audit]}},
                upsert=True)
        elif action == "add":
            await self._roles.update_one(
                {"bot_id": int(bot_id), "controllers": {"$ne": target_id}},
                {"$addToSet": {"controllers": target_id},
                 "$push": {"audit": {"$each": [audit], "$slice": -100}}})
        else:
            await self._roles.update_one(
                {"bot_id": int(bot_id), "controllers": target_id},
                {"$pull": {"controllers": target_id},
                 "$push": {"audit": {"$each": [audit], "$slice": -100}}})
        return "added" if action == "add" else "removed"

    async def record_diagnostic(self, bot_id: int, code: str, state: str = "info") -> None:
        """Persist a bounded, secret-free runtime event using fixed codes only."""
        allowed_codes = {
            "worker_starting", "worker_running", "worker_stopping", "worker_stopped",
            "worker_uncertain", "assistant_session_missing", "assistant_session_invalid",
            "assistant_login_failed", "voice_engine_unavailable", "voice_engine_start_failed",
            "voice_engine_ready", "playback_start_failed", "playback_log_delivery_failed",
            "volume_apply_failed",
        }
        if self._diagnostics is None or code not in allowed_codes or state not in ("info", "warning", "error"):
            raise ValueError("invalid diagnostic event")
        event = {"code": code, "state": state, "at": datetime.now(timezone.utc)}
        await self._diagnostics.update_one(
            {"bot_id": int(bot_id)},
            {"$push": {"events": {"$each": [event], "$slice": -30}}}, upsert=True)

    async def recent_diagnostics(self, bot_id: int, limit: int = 8) -> list[dict]:
        if self._diagnostics is None:
            raise RuntimeError("diagnostic storage unavailable")
        doc = await self._diagnostics.find_one({"bot_id": int(bot_id)}, {"events": 1}) or {}
        events = doc.get("events") if isinstance(doc.get("events"), list) else []
        return list(reversed(events[-min(10, max(1, int(limit))):]))

    async def get_settings(self, bot_id: int, chat_id: int) -> dict:
        bot_id, chat_id = int(bot_id), int(chat_id)
        legacy_defaults = await self._settings.find_one(self._key(bot_id, 0))
        clone_doc = (await self._bots.find_one({"_id": bot_id})
                     if self._bots is not None else None)
        chat_doc = (None if chat_id == 0 else
                    await self._settings.find_one(self._key(bot_id, chat_id)))
        values = {}
        for doc in (legacy_defaults,
                    clone_doc.get("music_settings_defaults") if isinstance(clone_doc, dict) else None,
                    chat_doc):
            if isinstance(doc, dict):
                values.update({k: v for k, v in doc.items() if k in default_settings()})
        return normalize_settings(values)

    async def update_clone_defaults(self, bot_id: int, owner_id: int, updates: dict) -> dict:
        """Atomically update owner-bound defaults on this clone's registry record."""
        if self._bots is None or type(owner_id) is not int or owner_id <= 0:
            raise RuntimeError("clone ownership could not be verified")
        allowed = {k: v for k, v in (updates or {}).items() if k in default_settings()}
        if not allowed:
            raise ValueError("no valid Music default fields")
        safe = normalize_settings(allowed)
        bot_id = int(bot_id)
        result = await self._bots.update_one(
            {"_id": bot_id, "owner_id": owner_id, "clone_profile": "music",
             "is_deleted": {"$ne": True}},
            {"$set": {f"music_settings_defaults.{key}": safe[key] for key in allowed}})
        if getattr(result, "matched_count", 0) != 1:
            raise RuntimeError("clone ownership or profile changed")
        return await self.get_settings(bot_id, 0)

    async def update_settings(self, bot_id: int, chat_id: int, updates: dict) -> dict:
        allowed = {k: v for k, v in (updates or {}).items() if k in default_settings()}
        if allowed:
            safe = normalize_settings(allowed)
            allowed = {key: safe[key] for key in allowed}
            await self._settings.update_one(
                self._key(bot_id, chat_id), {"$set": allowed}, upsert=True)
        return await self.get_settings(bot_id, chat_id)

    async def clear_settings_override(self, bot_id: int, chat_id: int) -> bool:
        """Remove only this clone/chat's overrides so its clone defaults apply."""
        if int(chat_id) >= 0:
            return False
        result = await self._settings.delete_one(self._key(bot_id, chat_id))
        return bool(getattr(result, "deleted_count", 0))

    async def list_configured_chats(self, bot_id: int, *, offset: int = 0,
                                    limit: int = 5) -> tuple[list[int], bool]:
        """Return a bounded, ordered page of group override records for this clone."""
        offset = min(10_000, max(0, int(offset)))
        limit = min(20, max(1, int(limit)))
        cursor = self._settings.find(
            {"bot_id": int(bot_id), "chat_id": {"$lt": 0}}, {"chat_id": 1, "_id": 0})
        cursor = cursor.sort("chat_id", 1).skip(offset).limit(limit + 1)
        chats = []
        async for doc in cursor:
            chat_id = doc.get("chat_id") if isinstance(doc, dict) else None
            if type(chat_id) is int and chat_id < 0:
                chats.append(chat_id)
        return chats[:limit], len(chats) > limit

    # ── persisted queues (survive worker restarts) ──────────────
    async def save_queue(self, bot_id: int, chat_id: int, tracks: list[dict]) -> None:
        clean = [{k: t.get(k) for k in _TRACK_FIELDS} for t in (tracks or [])[:100]]
        if clean:
            await self._queues.update_one(
                self._key(bot_id, chat_id), {"$set": {"tracks": clean}}, upsert=True)
        else:
            await self._queues.delete_one(self._key(bot_id, chat_id))

    async def load_queue(self, bot_id: int, chat_id: int) -> list[dict]:
        doc = await self._queues.find_one(self._key(bot_id, chat_id))
        if not doc:
            return []
        return [{k: t.get(k) for k in _TRACK_FIELDS}
                for t in doc.get("tracks") or [] if isinstance(t, dict)]
