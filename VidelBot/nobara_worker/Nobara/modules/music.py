"""Videl's Aoi-inspired music player, adapted for the isolated clone worker.

The player is clone-scoped and uses one explicitly provisioned assistant
session. It does not bundle Aoi's bot, services, or database wholesale.
"""
import asyncio
import html
import logging
import os
import random
import shutil
import tempfile
import time
import uuid
from collections import deque
from pathlib import Path
from urllib.parse import urlsplit

import yt_dlp
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from youtubesearchpython.__future__ import VideosSearch

from Nobara import app
from Nobara.helper.rich_ui import (
    bot_display_name, colored_button, edit_rich, reply_rich, rich_image,
    rich_screen as _rich_screen,
)
from config import config

log = logging.getLogger(__name__)


def _music_screen(title, body, **kwargs):
    clone_name = bot_display_name(app)
    kwargs.setdefault("footer", f"{clone_name} · /help")
    kwargs.setdefault("profile_name", clone_name)
    return _rich_screen(title, body, **kwargs)


MAX_QUEUE = 25
MAX_PLAYLIST = 10
MAX_TRACK_SECONDS = 60 * 60
MAX_TRACK_BYTES = 80 * 1024 * 1024
MAX_CHAT_MEDIA_BYTES = 45 * 1024 * 1024
MAX_USER_PLAYLISTS = 10
MAX_PLAYLIST_TRACKS = 30
MAX_AUTOPLAY_STREAK = 5

# PyTgCalls is imported only when a clone has a configured assistant session.
# Chat search/download commands remain available without voice-chat setup.
_calls = None
_assistant = None
_voice_error = None
_assistant_id = None
_rooms = {}
_DOWNLOAD_SEMAPHORE = asyncio.Semaphore(2)

__module__ = "Music"
__help__ = """**Music Studio** — search, queue, and control voice-chat music.

**Playback**
• `/play query or link` — queue audio
• `/vplay query or link` — queue video
• `/playforce query` / `/vplayforce query` — replace the current track
• `/queue` — show now playing and upcoming tracks
• `/song query` / `/video query` — send media in chat
• `/playlist`, `/playlist create name`, `/playlist add name query`, `/playlist play name`, `/playlist delete name`

**Admin controls**
• `/pause`, `/resume`, `/skip`, `/stop`
• `/shuffle`, `/loop 0-10`, `/seek seconds`, `/volume 1-200`
• `/auth`, `/unauth`, `/authusers`

Voice playback needs a group voice chat and a clone-specific assistant session configured by the clone owner in the main-bot dashboard. Chat `/song` and `/video` do not need voice-chat setup. Track and playlist downloads are bounded; playlists add at most 10 tracks."""


def _room(chat_id):
    return _rooms.setdefault(chat_id, {
        "queue": deque(), "current": None, "paused": False, "loop": 0,
        "volume": 100, "muted": False, "authorized": set(), "authorized_loaded": False,
        "lock": asyncio.Lock(), "panel_lock": asyncio.Lock(),
        "panel": None, "panel_task": None,
        "ignore_end_until": 0.0, "skip_vote_track": None, "skip_votes": set(),
        "autoplay": False, "autoplay_loaded": False, "autoplay_streak": 0,
    })


try:
    VOTE_SKIP_LIMIT = max(2, min(10, int(os.environ.get("NOBARA_MUSIC_VOTE_SKIP_LIMIT", "3"))))
except ValueError:
    VOTE_SKIP_LIMIT = 3


async def _music_settings_collection():
    from Nobara.database import db
    return db.MusicSettings


async def _load_autoplay(chat_id, room):
    if not room.get("autoplay_loaded"):
        try:
            collection = await _music_settings_collection()
            settings = await collection.find_one({"chat_id": chat_id}, {"autoplay_enabled": 1})
            room["autoplay"] = bool((settings or {}).get("autoplay_enabled", False))
        except Exception:
            log.warning("Could not load autoplay settings for chat %s", chat_id, exc_info=True)
        room["autoplay_loaded"] = True
    return room["autoplay"]


async def _set_autoplay(chat_id, room, enabled):
    collection = await _music_settings_collection()
    await collection.update_one(
        {"chat_id": chat_id},
        {"$set": {"autoplay_enabled": bool(enabled), "updated_at": time.time()}},
        upsert=True,
    )
    room["autoplay"] = bool(enabled)
    room["autoplay_loaded"] = True
    room["autoplay_streak"] = 0


async def _autoplay_suggestion(previous):
    """Pick one related search result, avoiding a direct repeat of the last track."""
    title = str((previous or {}).get("title", "")).strip()
    if not title:
        return None
    kind = (previous or {}).get("kind", "audio")
    for query in (f"{title} similar songs", f"songs like {title}"):
        try:
            candidates = await _search_tracks(query, kind, "Autoplay")
        except Exception:
            log.warning("Autoplay search failed", exc_info=True)
            continue
        for candidate in candidates[:1]:
            if (candidate.get("url") == previous.get("url")
                    or str(candidate.get("title", "")).strip().casefold() == title.casefold()):
                continue
            candidate["requester"] = "Autoplay"
            return candidate
    return None


def _cast_skip_vote(room, track, user_id, limit=VOTE_SKIP_LIMIT):
    """Record one vote for the active track; return (votes, required, duplicate)."""
    track_id = track.get("queue_id")
    if room.get("skip_vote_track") != track_id:
        room["skip_vote_track"] = track_id
        room["skip_votes"] = set()
    votes = room["skip_votes"]
    if user_id in votes:
        return len(votes), limit, True
    votes.add(user_id)
    return len(votes), limit, False


def _controls(room=None):
    room = room or {}
    paused = bool(room.get("paused"))
    looping = int(room.get("loop", 0))
    votes = len(room.get("skip_votes", ()))
    current = room.get("current")
    rows = [
        [colored_button("▶ Resume" if paused else "⏸ Pause", callback_data="nobara_music:toggle",
                        style="success" if paused else "primary"),
         colored_button("⏭ Skip", callback_data="nobara_music:skip", style="primary"),
         colored_button("⏹ Stop", callback_data="nobara_music:stop", style="danger")],
        [colored_button("☷ Queue", callback_data="nobara_music:queue", style="default"),
         colored_button(f"🗳 Vote {votes}/{VOTE_SKIP_LIMIT}", callback_data="nobara_music:vote", style="primary"),
         colored_button("🔄 Auto on" if room.get("autoplay") else "🔄 Auto off",
                        callback_data="nobara_music:autoplay", style="success" if room.get("autoplay") else "default"),
         colored_button(f"🔁 ×{looping}", callback_data="nobara_music:loop", style="success" if looping else "default")],
        [colored_button("🔉 −10", callback_data="nobara_music:voldown", style="default"),
         colored_button("🔇 Mute" if not room.get("muted") else "🔊 Unmute",
                        callback_data="nobara_music:mute", style="default"),
         colored_button("🔊 +10", callback_data="nobara_music:volup", style="default")],
    ]
    if current and current.get("path"):
        rows.insert(1, [
            colored_button("⏪ 10s", callback_data="nobara_music:seekback", style="default"),
            colored_button("⏩ 10s", callback_data="nobara_music:seekfwd", style="default"),
        ])
    if current:
        rows.append([colored_button("💾 Save", callback_data="nobara_music:save", style="success")])
    if current and current.get("url", "").startswith("https://"):
        rows.append([colored_button("↗ Open source", url=current["url"], style="default")])
    return InlineKeyboardMarkup(rows)


def _menu_controls():
    return InlineKeyboardMarkup([
        [colored_button("🎧 Play audio", callback_data="nobara_music:guide_play", style="success"),
         colored_button("🎬 Play video", callback_data="nobara_music:guide_vplay", style="primary")],
        [colored_button("📥 Send song", callback_data="nobara_music:guide_song", style="default"),
         colored_button("📹 Send video", callback_data="nobara_music:guide_video", style="default")],
        [colored_button("📃 Queue", callback_data="nobara_music:queue", style="default"),
         colored_button("📚 Playlists", callback_data="nobara_music:pllist", style="primary")],
    ])


def _duration_seconds(value):
    if value is None:
        return 0
    try:
        if isinstance(value, (int, float)):
            return int(value)
        parts = [int(x) for x in str(value).split(":")]
        seconds = 0
        for part in parts:
            seconds = seconds * 60 + part
        return seconds
    except (TypeError, ValueError):
        return 0


def _fmt_duration(seconds):
    if not seconds:
        return "Live / unknown"
    minutes, seconds = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes}:{seconds:02}"


def _elapsed_seconds(room, track):
    elapsed = float(track.get("elapsed_before_pause", 0))
    started = track.get("started_at")
    if started is not None and not room.get("paused"):
        elapsed += max(0.0, asyncio.get_running_loop().time() - started)
    return min(int(elapsed), track.get("duration") or int(elapsed))


async def _seek_current(chat_id, target_seconds):
    room = _room(chat_id)
    current = room.get("current")
    if not current or not current.get("path"):
        return None
    target = int(target_seconds)
    duration = int(current.get("duration") or 0)
    if target < 0 or (duration and target >= duration):
        return None
    from pytgcalls.types import MediaStream
    now = asyncio.get_running_loop().time()
    room["ignore_end_until"] = now + 1.0
    await _calls.play(
        chat_id, MediaStream(current["path"], ffmpeg_parameters=f"-ss {target}")
    )
    current["elapsed_before_pause"] = target
    current["started_at"] = now - target
    room["paused"] = False
    await _render_panel(chat_id, current)
    return target


def _progress_bar(elapsed, duration, width=16):
    if not duration:
        return "LIVE"
    pct = max(0.0, min(1.0, elapsed / duration))
    marker = min(width - 1, int(pct * width))
    return "━" * marker + "●" + "─" * (width - marker - 1)


def _track_card(track, room):
    title = html.escape(track["title"])
    requester = html.escape(str(track.get("requester") or "a member"))
    elapsed = _elapsed_seconds(room, track)
    duration = track.get("duration", 0)
    thumb = rich_image(track.get("thumbnail")) if track.get("thumbnail") else ""
    body = (
        f"{thumb}<p><b>{title}</b></p>"
        f"<p>🎙 {html.escape(str(track.get('channel') or 'YouTube'))}"
        f" · {'🎬 Video' if track.get('kind') == 'video' else '🎧 Audio'}</p>"
        f"<p><code>{_fmt_duration(elapsed)} {_progress_bar(elapsed, duration)} "
        f"{_fmt_duration(duration)}</code></p>"
        f"<p>Requested by <b>{requester}</b> · {'🔇 Muted' if room.get('muted') else '🔊 ' + str(room.get('volume', 100)) + '%'}"
        f" · 🔁 {track.get('repeat', 0)} repeat(s) · {'🔄 Auto' if room.get('autoplay') else '🔄 Manual'}</p>"
    )
    return _music_screen("Now Playing", body, note="Music Studio")


def _track(title, url, duration, kind, requester, thumbnail=None):
    return {
        "title": str(title or "Untitled")[:180], "url": str(url),
        "duration": _duration_seconds(duration), "kind": kind,
        "requester": requester, "thumbnail": thumbnail,
        "queue_id": uuid.uuid4().hex[:10],
    }


def _playlist_tracks(url, kind, requester):
    options = {"quiet": True, "no_warnings": True, "extract_flat": "in_playlist",
               "playlistend": MAX_PLAYLIST, "noplaylist": False, "skip_download": True}
    with yt_dlp.YoutubeDL(options) as downloader:
        result = downloader.extract_info(url, download=False)
    entries = list(result.get("entries") or [])
    if not entries and result:
        media_url = result.get("webpage_url") or result.get("original_url") or url
        if media_url:
            return [_track(result.get("title"), media_url, result.get("duration"), kind, requester,
                           thumbnail=result.get("thumbnail"))]
    tracks = []
    for entry in entries[:MAX_PLAYLIST]:
        source = entry.get("url") or entry.get("webpage_url") or entry.get("id")
        if source and not str(source).startswith("http"):
            source = f"https://www.youtube.com/watch?v={source}"
        if source:
            tracks.append(_track(entry.get("title"), source, entry.get("duration"), kind, requester,
                                 thumbnail=entry.get("thumbnail")))
    return tracks


_MEDIA_HOSTS = (
    "youtube.com", "youtu.be", "soundcloud.com", "bandcamp.com", "vimeo.com",
    "mixcloud.com", "twitch.tv",
)


def _validate_media_url(value):
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    if parsed.scheme != "https" or not host or parsed.username or parsed.password:
        raise ValueError("Use an HTTPS link from a supported music/video service.")
    if parsed.port not in (None, 443):
        raise ValueError("Custom ports are not supported for media links.")
    if not any(host == domain or host.endswith("." + domain) for domain in _MEDIA_HOSTS):
        raise ValueError("This media service is not supported. Search by title instead.")
    return value


async def _search_tracks(query, kind, requester):
    query = str(query or "").strip()
    if len(query) > 300:
        raise ValueError("Search text must be 300 characters or fewer.")
    if query.lower().startswith(("https://", "http://")):
        safe_url = _validate_media_url(query)
        return await asyncio.to_thread(_playlist_tracks, safe_url, kind, requester)
    results = await VideosSearch(query, limit=1).next()
    tracks = []
    for result in results.get("result", [])[:1]:
        link = result.get("link")
        if link:
            channel = (result.get("channel") or {}).get("name") or "YouTube"
            thumbnails = result.get("thumbnails") or []
            thumbnail = next((item.get("url") for item in reversed(thumbnails) if item.get("url")), None)
            tracks.append(_track(result.get("title"), link, result.get("duration"), kind,
                                 requester, thumbnail=thumbnail))
            tracks[-1]["channel"] = channel
    return tracks


def _duration_filter(info, *, incomplete=False):
    try:
        duration = float(info.get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0
    if duration > MAX_TRACK_SECONDS:
        return "Tracks are limited to 60 minutes."
    return None


def _download_track(url, kind, max_bytes=MAX_TRACK_BYTES):
    """Download one bounded stream source into a private per-track directory."""
    folder = tempfile.mkdtemp(prefix="nobara-music-")
    max_megabytes = max(1, max_bytes // (1024 * 1024) - 1)
    size_selector = f"filesize<{max_megabytes}M"
    options = {
        "outtmpl": os.path.join(folder, "%(id)s.%(ext)s"),
        "quiet": True, "no_warnings": True, "noplaylist": True,
        "max_filesize": max_bytes, "match_filter": _duration_filter,
        "restrictfilenames": True,
    }
    if kind == "video":
        options.update({
            "format": f"best[height<=480][{size_selector}]/best[{size_selector}]/best",
            "merge_output_format": "mp4",
        })
    else:
        options.update({
            "format": f"bestaudio[{size_selector}]/bestaudio",
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}],
        })
    try:
        with yt_dlp.YoutubeDL(options) as downloader:
            info = downloader.extract_info(url, download=True)
        if info.get("duration") and int(info["duration"]) > MAX_TRACK_SECONDS:
            raise ValueError("Tracks are limited to 60 minutes.")
        paths = [p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() not in {".jpg", ".webp", ".png", ".json", ".part"}]
        if not paths:
            raise RuntimeError("No media file was downloaded")
        path = max(paths, key=lambda item: item.stat().st_size)
        if path.stat().st_size > max_bytes:
            raise ValueError(f"This media is too large ({max_bytes // (1024 * 1024)} MB limit).")
        return folder, str(path), info
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise


def _download_chat_media(url, kind):
    folder, path, info = _download_track(url, kind, max_bytes=MAX_CHAT_MEDIA_BYTES)
    if Path(path).stat().st_size > MAX_CHAT_MEDIA_BYTES:
        shutil.rmtree(folder, ignore_errors=True)
        raise ValueError("Chat uploads are limited to 45 MB. Try another result.")
    return folder, path, info


def get_voice_status():
    """Return safe, non-secret health details for the /alive status card."""
    return {
        "session_configured": bool(config.MUSIC_SESSION),
        "assistant_ready": _assistant is not None and _calls is not None,
        "error": _voice_error,
    }


async def start_music_services():
    """Start the per-clone MTProto assistant and PyTgCalls when configured."""
    global _assistant, _calls, _voice_error, _assistant_id
    session = config.MUSIC_SESSION
    if not session:
        log.info("Voice-chat music disabled: this clone has no assistant session configured")
        return False
    try:
        from pytgcalls import PyTgCalls, filters as call_filters
        from pytgcalls.types import StreamEnded

        _assistant = Client(
            name="nobara_music_assistant",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            session_string=session,
            in_memory=True,
            no_updates=True,
            workers=2,
        )
        await _assistant.start()
        identity = await _assistant.get_me()
        _assistant_id = identity.id
        _calls = PyTgCalls(_assistant)
        await _calls.start()

        @_calls.on_update(call_filters.stream_end())
        async def _on_stream_end(_, update: StreamEnded):
            room = _room(update.chat_id)
            if asyncio.get_running_loop().time() < room["ignore_end_until"]:
                return
            await _advance(update.chat_id, ended=True)

        log.info("Voice-chat music assistant is ready for this clone")
        _voice_error = None
        return True
    except Exception as exc:
        log.exception("Could not start the music assistant")
        _voice_error = type(exc).__name__
        if _assistant:
            try:
                await _assistant.stop()
            except Exception:
                pass
        _assistant = None
        _calls = None
        _assistant_id = None
        return False


async def stop_music_services():
    global _assistant, _calls, _assistant_id
    for chat_id, room in list(_rooms.items()):
        panel_task = room.get("panel_task")
        if panel_task and not panel_task.done():
            panel_task.cancel()
        current = room.get("current")
        if current and current.get("folder"):
            shutil.rmtree(current["folder"], ignore_errors=True)
        if _calls:
            try:
                await _calls.leave_call(chat_id)
            except Exception:
                pass
    if _assistant:
        try:
            await _assistant.stop()
        except Exception:
            log.exception("Could not stop the music assistant cleanly")
    _assistant = None
    _calls = None
    _assistant_id = None


async def _load_authorized(chat_id, room):
    if room["authorized_loaded"]:
        return
    room["authorized_loaded"] = True
    try:
        from Nobara.database import db
        saved = await db.MusicAuthorized.find_one({"chat_id": chat_id}, {"user_ids": 1})
        room["authorized"] = set((saved or {}).get("user_ids", []))
    except Exception:
        log.debug("Could not load authorized music users for %s", chat_id, exc_info=True)


async def _is_chat_admin(client, chat_id, user_id):
    if not user_id:
        return False
    if user_id == config.OWNER_ID:
        return True
    try:
        member = await client.get_chat_member(chat_id, user_id)
        return member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR)
    except Exception:
        return False


async def _admin_or_auth(client, chat_id, user_id):
    if await _is_chat_admin(client, chat_id, user_id):
        return True
    room = _room(chat_id)
    await _load_authorized(chat_id, room)
    return bool(user_id and user_id in room["authorized"])


async def _ensure_voice(message):
    if _calls is not None:
        return True
    if _voice_error:
        text = "The voice player failed to start. Check the clone's music-session and PyTgCalls setup, then restart it."
    else:
        text = "Voice playback is not configured. Ask the host operator to add this clone's assistant-session secret and restart the bot."
    await message.reply_text(text)
    return False


async def _ensure_assistant_in_chat(chat_id):
    if not _assistant or not _assistant_id:
        raise RuntimeError("Music assistant is not connected")
    try:
        member = await app.get_chat_member(chat_id, _assistant_id)
        if member.status in (ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR, ChatMemberStatus.MEMBER):
            return
        if member.status in (ChatMemberStatus.LEFT, ChatMemberStatus.RESTRICTED):
            pass
        elif member.status == ChatMemberStatus.BANNED:
            raise RuntimeError("The music assistant is banned from this group")
    except RuntimeError:
        raise
    except Exception:
        # Bot API member lookup can be restricted when Nobara isn't an admin;
        # resolving the chat and joining with a public name/invite is the fallback.
        pass
    chat = await app.get_chat(chat_id)
    invite = chat.username or await app.export_chat_invite_link(chat_id)
    try:
        await _assistant.join_chat(invite)
    except Exception as exc:
        if type(exc).__name__ not in {"UserAlreadyParticipant", "AlreadyParticipant"}:
            raise


async def _refresh_panel(chat_id, track):
    try:
        while _room(chat_id).get("current") is track:
            await asyncio.sleep(15)
            if _room(chat_id).get("current") is track:
                await _render_panel(chat_id, track)
    except asyncio.CancelledError:
        return


async def _render_panel(chat_id, track, reply_to=None):
    room = _room(chat_id)
    async with room["panel_lock"]:
        if room.get("current") is not track:
            return
        rich_html, fallback_html = _track_card(track, room)
        markup = _controls(room)
        if room.get("panel"):
            try:
                await edit_rich(room["panel"], rich_html, fallback_html, reply_markup=markup)
            except Exception:
                log.debug("Could not update now-playing card in %s", chat_id, exc_info=True)
                room["panel"] = None
        if room.get("current") is not track:
            return
        if not room.get("panel"):
            try:
                if reply_to:
                    room["panel"] = await reply_rich(
                        reply_to, rich_html, fallback_html, reply_markup=markup
                    )
                else:
                    room["panel"] = await app.send_message(
                        chat_id, fallback_html, parse_mode=ParseMode.HTML, reply_markup=markup
                    )
            except Exception:
                log.debug("Could not send now-playing card in %s", chat_id, exc_info=True)
        if room.get("current") is track and room.get("panel_track") is not track:
            previous_task = room.get("panel_task")
            if previous_task and not previous_task.done():
                previous_task.cancel()
            room["panel_track"] = track
            room["panel_task"] = asyncio.create_task(_refresh_panel(chat_id, track))


async def _finish_panel(chat_id, title, text):
    room = _room(chat_id)
    task = room.get("panel_task")
    if task and not task.done():
        task.cancel()
    room["panel_track"] = None
    panel = room.get("panel")
    if not panel:
        return False
    rich_html, fallback_html = _music_screen(title, f"<p>{html.escape(text)}</p>")
    try:
        async with room["panel_lock"]:
            await edit_rich(panel, rich_html, fallback_html, reply_markup=_menu_controls())
        return True
    except Exception:
        room["panel"] = None
        return False


async def _advance(chat_id, ended=False, reply_to=None):
    if _calls is None:
        return
    room = _room(chat_id)
    async with room["lock"]:
        previous = room.get("current")
        if ended and previous and previous.get("repeat", 0) > 0:
            again = dict(previous)
            again.pop("folder", None)
            again["repeat"] -= 1
            room["queue"].appendleft(again)
        if ended and previous and not room["queue"] and await _load_autoplay(chat_id, room):
            if room["autoplay_streak"] < MAX_AUTOPLAY_STREAK:
                suggested = await _autoplay_suggestion(previous)
                if suggested:
                    room["queue"].append(suggested)
                    room["autoplay_streak"] += 1
        room["current"] = None
        while room["queue"]:
            track = room["queue"].popleft()
            folder = None
            try:
                async with _DOWNLOAD_SEMAPHORE:
                    folder, path, info = await asyncio.to_thread(_download_track, track["url"], track["kind"])
                await _ensure_assistant_in_chat(chat_id)
                from pytgcalls.types import MediaStream
                await _calls.play(chat_id, MediaStream(path))
                track["folder"] = folder
                track["path"] = path
                track["duration"] = _duration_seconds(info.get("duration")) or track["duration"]
                track["thumbnail"] = info.get("thumbnail") or track.get("thumbnail")
                track["repeat"] = room["loop"]
                room["skip_vote_track"] = track["queue_id"]
                room["skip_votes"].clear()
                track["started_at"] = asyncio.get_running_loop().time()
                track["elapsed_before_pause"] = 0
                room["current"] = track
                room["paused"] = False
                if previous and previous.get("folder"):
                    shutil.rmtree(previous["folder"], ignore_errors=True)
                await _render_panel(chat_id, track, reply_to=reply_to)
                return
            except Exception as exc:
                if folder:
                    shutil.rmtree(folder, ignore_errors=True)
                log.exception("Could not start queued track in chat %s", chat_id)
                try:
                    await app.send_message(chat_id, f"⚠️ Could not play that item ({type(exc).__name__}). Trying the next one.")
                except Exception:
                    pass
        if previous and previous.get("folder"):
            shutil.rmtree(previous["folder"], ignore_errors=True)
        try:
            await _calls.leave_call(chat_id)
        except Exception:
            pass
        if previous and not await _finish_panel(chat_id, "Queue Complete", "No tracks remain. Add another song whenever you like."):
            try:
                await app.send_message(chat_id, "✅ Queue finished.")
            except Exception:
                pass


async def _skip_current(chat_id):
    room = _room(chat_id)
    room["ignore_end_until"] = asyncio.get_running_loop().time() + 1.0
    await _advance(chat_id, ended=False)


async def _stop_current(chat_id):
    room = _room(chat_id)
    async with room["lock"]:
        room["ignore_end_until"] = asyncio.get_running_loop().time() + 1.0
        room["queue"].clear()
        current = room.get("current")
        room["current"] = None
        room["paused"] = False
        if current and current.get("folder"):
            shutil.rmtree(current["folder"], ignore_errors=True)
        if _calls:
            try:
                await _calls.leave_call(chat_id)
            except Exception:
                pass
        if not await _finish_panel(chat_id, "Playback Stopped", "Use /play to start another track."):
            room["panel_track"] = None


async def _force_play(chat_id, track, reply_to=None):
    room = _room(chat_id)
    async with room["lock"]:
        room["queue"].clear()
        previous = room.get("current")
        folder = None
        try:
            async with _DOWNLOAD_SEMAPHORE:
                folder, path, info = await asyncio.to_thread(_download_track, track["url"], track["kind"])
            await _ensure_assistant_in_chat(chat_id)
            from pytgcalls.types import MediaStream
            room["ignore_end_until"] = asyncio.get_running_loop().time() + 1.0
            await _calls.play(chat_id, MediaStream(path))
            track.update({"folder": folder, "path": path,
                          "duration": _duration_seconds(info.get("duration")) or track["duration"],
                          "thumbnail": info.get("thumbnail") or track.get("thumbnail"),
                          "started_at": asyncio.get_running_loop().time(),
                          "elapsed_before_pause": 0, "repeat": room["loop"]})
            room["current"] = track
            room["paused"] = False
            if previous and previous.get("folder"):
                shutil.rmtree(previous["folder"], ignore_errors=True)
            await _render_panel(chat_id, track, reply_to=reply_to)
        except Exception:
            if folder:
                shutil.rmtree(folder, ignore_errors=True)
            raise


async def _request_play(message, kind, force=False):
    if not message.chat or message.chat.type == "private":
        return await message.reply_text("Use /song or /video in a private chat; voice playback works in groups.")
    if not await _ensure_voice(message):
        return
    if not message.from_user:
        return await message.reply_text("I couldn't identify who requested this track.")
    query = " ".join(message.command[1:]).strip()
    if not query:
        return await message.reply_text(f"Usage: /{'vplay' if kind == 'video' else 'play'} song title or link")
    status = await message.reply_text("🔎 Finding your track…")
    try:
        tracks = await _search_tracks(query, kind, message.from_user.first_name or str(message.from_user.id))
        if not tracks:
            return await status.edit_text("No matching tracks found.")
        if len(tracks) > MAX_PLAYLIST:
            tracks = tracks[:MAX_PLAYLIST]
        room = _room(message.chat.id)
        if force:
            await _force_play(message.chat.id, tracks[0], reply_to=status)
            room["autoplay_streak"] = 0
            for track in tracks[1:]:
                _room(message.chat.id)["queue"].append(track)
            await status.delete()
        else:
            accepted = 0
            for track in tracks:
                if len(room["queue"]) >= MAX_QUEUE:
                    break
                room["queue"].append(track)
                accepted += 1
            if not accepted:
                return await status.edit_text(f"The queue is full ({MAX_QUEUE} tracks).")
            room["autoplay_streak"] = 0
            if room["current"] is None:
                await _advance(message.chat.id, reply_to=status)
                await status.delete()
            else:
                place = len(room["queue"])
                await status.edit_text(f"✅ Added <b>{html.escape(tracks[0]['title'])}</b> to the queue at position {place}.", parse_mode=ParseMode.HTML)
    except ValueError as exc:
        await status.edit_text(str(exc))
    except Exception as exc:
        log.exception("Music request failed")
        await status.edit_text(f"Could not queue that track ({type(exc).__name__}). Check that a group voice chat is active and the assistant has joined the group.")


def _playlist_markup(playlists):
    rows = []
    for playlist in playlists:
        key = playlist["_id"]
        name = playlist["name"]
        count = len(playlist.get("tracks", []))
        rows.append([
            colored_button(f"📁 {name} · {count}", callback_data=f"nobara_music:plview:{key}", style="primary"),
            colored_button("▶ Play", callback_data=f"nobara_music:plplay:{key}", style="success"),
            colored_button("🗑", callback_data=f"nobara_music:pldelete:{key}", style="danger"),
        ])
    return InlineKeyboardMarkup(rows) if rows else None


def _playlist_detail_markup(playlist):
    key = playlist["_id"]
    return InlineKeyboardMarkup([
        [colored_button("▶ Play playlist", callback_data=f"nobara_music:plplay:{key}", style="success"),
         colored_button("🗑 Delete", callback_data=f"nobara_music:pldelete:{key}", style="danger")],
        [colored_button("↩ All playlists", callback_data="nobara_music:pllist", style="default")],
    ])


async def _playlist_collection():
    from Nobara.database import db
    return db.MusicPlaylists


async def _playlist_list(owner_id):
    collection = await _playlist_collection()
    return await collection.find({"owner_id": owner_id}).sort("name_key", 1).to_list(length=MAX_USER_PLAYLISTS)


async def _playlist_find(owner_id, name_or_id):
    collection = await _playlist_collection()
    return await collection.find_one({
        "owner_id": owner_id,
        "$or": [{"_id": name_or_id}, {"name_key": str(name_or_id).casefold()}],
    })


def _playlist_entry(track):
    return {key: track.get(key) for key in ("title", "url", "duration", "kind", "thumbnail", "channel")}


async def _playlist_add_track(owner_id, playlist_id, track):
    collection = await _playlist_collection()
    playlist = await collection.find_one({"_id": playlist_id, "owner_id": owner_id})
    if not playlist:
        return "missing"
    result = await collection.update_one(
        {
            "_id": playlist_id,
            "owner_id": owner_id,
            "tracks.url": {"$ne": track.get("url")},
            "$expr": {"$lt": [{"$size": {"$ifNull": ["$tracks", []]}}, MAX_PLAYLIST_TRACKS]},
        },
        {"$push": {"tracks": _playlist_entry(track)}, "$set": {"updated_at": time.time()}},
    )
    if result.modified_count:
        return "added"
    playlist = await collection.find_one({"_id": playlist_id, "owner_id": owner_id})
    if not playlist:
        return "missing"
    if any(item.get("url") == track.get("url") for item in playlist.get("tracks", [])):
        return "duplicate"
    return "full"


async def _playlist_screen(message, playlists, title="Your Playlists"):
    if playlists:
        body = "".join(
            f"<p><b>{html.escape(item['name'])}</b> · {len(item.get('tracks', []))}/{MAX_PLAYLIST_TRACKS} tracks</p>"
            for item in playlists
        )
        note = f"{len(playlists)} of {MAX_USER_PLAYLISTS} playlists · choose one to view, play, or delete"
    else:
        body = "<p>Save tracks from the player card, or create a playlist with <code>/playlist create name</code>.</p>"
        note = "Your personal music library"
    rich_html, fallback_html = _music_screen(title, body, note=note)
    return await reply_rich(message, rich_html, fallback_html, reply_markup=_playlist_markup(playlists))


async def _playlist_tracks(playlist, requester):
    tracks = []
    for item in playlist.get("tracks", []):
        track = _track(item.get("title"), item.get("url"), item.get("duration"),
                       item.get("kind", "audio"), requester, item.get("thumbnail"))
        track["channel"] = item.get("channel") or "YouTube"
        tracks.append(track)
    return tracks


async def _queue_playlist(message, playlist, status=None, requester=None):
    if not message.chat or message.chat.type == "private":
        return await message.reply_text("Open the playlist in a group to play it in voice chat.")
    if not await _ensure_voice(message):
        return
    tracks = await _playlist_tracks(
        playlist, requester or (message.from_user.first_name if message.from_user else "member")
    )
    if not tracks:
        return await message.reply_text("This playlist is empty.")
    room = _room(message.chat.id)
    accepted = tracks[:max(0, min(MAX_PLAYLIST_TRACKS, MAX_QUEUE - len(room["queue"]))) ]
    if not accepted:
        return await message.reply_text(f"The queue is full ({MAX_QUEUE} tracks).")
    room["queue"].extend(accepted)
    room["autoplay_streak"] = 0
    if room["current"] is None:
        if status:
            await _advance(message.chat.id, reply_to=status)
        else:
            await _advance(message.chat.id)
    return len(accepted)


@app.on_message(filters.command("playlist", prefixes=config.COMMAND_PREFIXES))
async def music_playlist_command(_, message: Message):
    if not message.from_user:
        return await message.reply_text("Playlists need a user account.")
    owner_id = message.from_user.id
    args = message.command[1:]
    if not args:
        return await _playlist_screen(message, await _playlist_list(owner_id))
    action = args[0].lower()
    collection = await _playlist_collection()
    if action == "create":
        name = "".join(args[1:]).strip().lower()
        if not name or len(name) > 24 or not name.replace("_", "").replace("-", "").isalnum():
            return await message.reply_text("Use /playlist create followed by a 1–24 character name (letters, numbers, _ or -).")
        if await collection.count_documents({"owner_id": owner_id}) >= MAX_USER_PLAYLISTS:
            return await message.reply_text(f"You can have up to {MAX_USER_PLAYLISTS} playlists.")
        if await collection.find_one({"owner_id": owner_id, "name_key": name}):
            return await message.reply_text("That playlist already exists.")
        playlist_id = uuid.uuid4().hex[:16]
        await collection.insert_one({"_id": playlist_id, "owner_id": owner_id, "name": name,
                                     "name_key": name, "tracks": [],
                                     "created_at": time.time(), "updated_at": time.time()})
        return await message.reply_text(f"✅ Created <b>{html.escape(name)}</b>. Add a track with <code>/playlist add {html.escape(name)} title or link</code>.", parse_mode=ParseMode.HTML)
    if action == "add":
        if len(args) < 3:
            return await message.reply_text("Usage: /playlist add name song title or supported link")
        playlist = await _playlist_find(owner_id, args[1])
        if not playlist:
            return await message.reply_text("Playlist not found. Run /playlist to see your library.")
        query = " ".join(args[2:])
        try:
            found = await _search_tracks(query, "audio", message.from_user.first_name)
            if not found:
                return await message.reply_text("No matching track found.")
            result = await _playlist_add_track(owner_id, playlist["_id"], found[0])
        except ValueError as exc:
            return await message.reply_text(str(exc))
        notice = {"added": "✅ Track saved.", "duplicate": "That track is already in this playlist.",
                  "full": f"Playlists are limited to {MAX_PLAYLIST_TRACKS} tracks.", "missing": "Playlist not found."}
        return await message.reply_text(notice[result])
    if action == "play":
        if len(args) < 2:
            return await message.reply_text("Usage: /playlist play name")
        playlist = await _playlist_find(owner_id, args[1])
        if not playlist:
            return await message.reply_text("Playlist not found. Run /playlist to see your library.")
        status = await message.reply_text(f"🔎 Loading playlist <b>{html.escape(playlist['name'])}</b>…", parse_mode=ParseMode.HTML)
        try:
            count = await _queue_playlist(message, playlist, status=status)
            if isinstance(count, int) and count > 0:
                await status.edit_text(f"✅ Added {count} track(s) from <b>{html.escape(playlist['name'])}</b>.", parse_mode=ParseMode.HTML)
            else:
                await status.edit_text("Could not queue this playlist. Check that voice playback is ready and the queue has space.")
        except Exception as exc:
            log.exception("Playlist playback failed")
            await status.edit_text(f"Could not play this playlist ({type(exc).__name__}).")
        return
    if action == "delete":
        if len(args) < 2:
            return await message.reply_text("Usage: /playlist delete name")
        result = await collection.delete_one({"owner_id": owner_id, "name_key": args[1].casefold()})
        return await message.reply_text("🗑 Playlist deleted." if result.deleted_count else "Playlist not found.")
    return await message.reply_text("Use /playlist to open your library, or create, add, play, or delete a playlist.")


@app.on_message(filters.command("music", prefixes=config.COMMAND_PREFIXES))
async def music_menu(_, message: Message):
    setup = "✅ Voice assistant ready" if _calls else "⚙️ Voice assistant needs host setup"
    body = (
        f"<p><b>{setup}</b></p>"
        "<p>Queue audio or video to your group's voice chat, then control playback from a live player card. Members can vote to skip; admins can skip instantly.</p>"
        "<p><b>Voice commands:</b> /play, /vplay, /playforce, /vplayforce, /queue, /autoplay on|off</p>"
        "<p><b>Chat downloads:</b> /song and /video</p>"
        "<p><b>Personal library:</b> /playlist · create, save, browse, and play your playlists</p>"
        "<p>Playback needs an active group voice chat and a host-provisioned session for this clone. Never send a session string in chat.</p>"
        "<p>Chat downloads work without voice setup.</p>"
    )
    rich_html, fallback_html = _music_screen("Music Studio", body, note="Search · Listen · Control")
    await reply_rich(message, rich_html, fallback_html, reply_markup=_menu_controls())


@app.on_message(filters.command(["play", "vplay", "playforce", "vplayforce"], prefixes=config.COMMAND_PREFIXES))
async def music_play(_, message: Message):
    command = message.command[0].lower().lstrip("/!. ")
    kind = "video" if command.startswith("vplay") else "audio"
    await _request_play(message, kind, force=command.endswith("force"))


@app.on_message(filters.command(["song", "video"], prefixes=config.COMMAND_PREFIXES))
async def music_download(_, message: Message):
    command = message.command[0].lower().lstrip("/!. ")
    kind = "video" if command == "video" else "audio"
    query = " ".join(message.command[1:]).strip()
    if not query:
        return await message.reply_text(f"Usage: /{command} title or link")
    status = await message.reply_text("🔎 Searching…")
    folder = None
    try:
        tracks = await _search_tracks(query, kind, message.from_user.first_name if message.from_user else "Guest")
        if not tracks:
            return await status.edit_text("No matching media found.")
        async with _DOWNLOAD_SEMAPHORE:
            folder, path, info = await asyncio.to_thread(_download_chat_media, tracks[0]["url"], kind)
        title = info.get("title") or tracks[0]["title"]
        if kind == "audio":
            await message.reply_audio(audio=path, title=str(title)[:64], caption=f"🎧 {html.escape(str(title))}", parse_mode=ParseMode.HTML)
        else:
            await message.reply_video(video=path, caption=f"🎬 {html.escape(str(title))}", parse_mode=ParseMode.HTML, supports_streaming=True)
        await status.delete()
    except ValueError as exc:
        await status.edit_text(str(exc))
    except Exception as exc:
        log.exception("Chat media download failed")
        await status.edit_text(f"Could not send this media ({type(exc).__name__}). Try another result or a shorter file.")
    finally:
        if folder:
            shutil.rmtree(folder, ignore_errors=True)


def _mutate_queued_track(room, queue_id, action):
    """Move one queued item to the front or remove it; never touches current playback."""
    items = list(room["queue"])
    index = next((i for i, track in enumerate(items) if track.get("queue_id") == queue_id), None)
    if index is None:
        return "missing"
    track = items.pop(index)
    if action == "qplay":
        items.insert(0, track)
        room["queue"] = deque(items)
        return "moved"
    if action == "qremove":
        room["queue"] = deque(items)
        return "removed"
    return "invalid"


def _queue_card(room, page=0):
    queue_items = list(room["queue"])
    page_size = 8
    pages = max(1, (len(queue_items) + page_size - 1) // page_size)
    page = max(0, min(int(page), pages - 1))
    now = room["current"]
    parts = []
    if now:
        parts.append(
            f"<p>🔴 <b>NOW PLAYING</b><br><b>{html.escape(now['title'])}</b>"
            f"<br>⏱ {_fmt_duration(_elapsed_seconds(room, now))} / {_fmt_duration(now['duration'])}</p>"
        )
    if queue_items:
        parts.append("<p><b>UP NEXT</b></p>")
    start = page * page_size
    for index, track in enumerate(queue_items[start:start + page_size], start=start + 1):
        parts.append(
            f"<p><b>{index:02}</b> · {html.escape(track['title'])}"
            f"<br>⏱ {_fmt_duration(track['duration'])} · {html.escape(str(track.get('requester') or 'member'))}</p>"
        )
    if not parts:
        parts.append("<p>No tracks are playing or waiting. Start one with /play.</p>")
    if len(queue_items) > page_size:
        parts.append(f"<p>Page {page + 1} of {pages} · {len(queue_items)} queued</p>")
    body = (rich_image(now.get("thumbnail")) if now and now.get("thumbnail") else "") + "".join(parts)
    rich_html, fallback_html = _music_screen(
        "Up Next", body,
        note=f"{len(queue_items)} queued · {('Paused' if room['paused'] else 'Playing') if now else 'Idle'}",
    )
    return rich_html, fallback_html, page, pages


def _queue_keyboard(room, page, pages):
    rows = []
    if pages > 1:
        rows.append([
            colored_button("⬅ Previous", callback_data="nobara_music:qprev", style="primary"),
            colored_button(f"{page + 1} / {pages}", callback_data="nobara_music:queue", style="default"),
            colored_button("Next ➡", callback_data="nobara_music:qnext", style="primary"),
        ])
    queue_items = list(room["queue"])
    start = page * 8
    for index, track in enumerate(queue_items[start:start + 8], start=start + 1):
        queue_id = track.get("queue_id")
        if queue_id:
            rows.append([
                colored_button(f"⬆ Next · {index}", callback_data=f"nobara_music:qplay:{queue_id}", style="primary"),
                colored_button(f"✕ Remove · {index}", callback_data=f"nobara_music:qremove:{queue_id}", style="danger"),
            ])
    rows.extend(_controls(room).inline_keyboard)
    return InlineKeyboardMarkup(rows)


@app.on_message(filters.command(["queue", "cqueue", "playing", "player"], prefixes=config.COMMAND_PREFIXES))
async def music_queue(_, message: Message):
    if not message.chat or message.chat.type == "private":
        return await message.reply_text("Use /queue in a group to view its voice-chat queue.")
    room = _room(message.chat.id)
    rich_html, fallback_html, page, pages = _queue_card(room, room.get("queue_page", 0))
    room["queue_page"] = page
    await reply_rich(
        message, rich_html, fallback_html,
        reply_markup=_queue_keyboard(room, page, pages),
    )


@app.on_message(filters.command(["pause", "resume", "skip", "stop", "end", "shuffle", "loop", "seek", "volume", "mute", "unmute", "auth", "unauth", "authusers", "autoplay"], prefixes=config.COMMAND_PREFIXES))
async def music_admin_controls(_, message: Message):
    if not message.chat or message.chat.type == "private":
        return await message.reply_text("This control is available in groups only.")
    command = message.command[0].lower().lstrip("/!. ")
    room = _room(message.chat.id)
    admin = await _admin_or_auth(_, message.chat.id, message.from_user.id if message.from_user else 0)
    if command in {"auth", "unauth", "authusers"}:
        if not await _is_chat_admin(_, message.chat.id, message.from_user.id if message.from_user else 0):
            return await message.reply_text("Only chat admins can manage authorized music users.")
        await _load_authorized(message.chat.id, room)
        if command == "authusers":
            names = ", ".join(map(str, sorted(room["authorized"]))) or "No authorized users."
            return await message.reply_text(f"Authorized music users: {names}")
        target = message.reply_to_message.from_user if message.reply_to_message else None
        target_id = target.id if target else None
        if not target_id and len(message.command) > 1:
            try:
                target_id = (await _.get_users(message.command[1])).id
            except Exception:
                pass
        if not target_id:
            return await message.reply_text("Reply to a user's message or provide their numeric ID.")
        await _load_authorized(message.chat.id, room)
        from Nobara.database import db
        if command == "auth":
            room["authorized"].add(target_id)
            await db.MusicAuthorized.update_one(
                {"chat_id": message.chat.id}, {"$addToSet": {"user_ids": target_id}}, upsert=True
            )
            return await message.reply_text(f"✅ Authorized <code>{target_id}</code> to control music.", parse_mode=ParseMode.HTML)
        room["authorized"].discard(target_id)
        await db.MusicAuthorized.update_one(
            {"chat_id": message.chat.id}, {"$pull": {"user_ids": target_id}}
        )
        return await message.reply_text(f"✅ Removed <code>{target_id}</code> from music authorization.", parse_mode=ParseMode.HTML)
    if command == "autoplay":
        if not await _is_chat_admin(_, message.chat.id, message.from_user.id if message.from_user else 0):
            return await message.reply_text("Only chat admins can change autoplay for this group.")
        await _load_autoplay(message.chat.id, room)
        if len(message.command) < 2:
            return await message.reply_text(f"Autoplay is {'on' if room['autoplay'] else 'off'}. Use /autoplay on or /autoplay off.")
        value = message.command[1].lower()
        if value not in {"on", "off"}:
            return await message.reply_text("Use /autoplay on or /autoplay off.")
        try:
            await _set_autoplay(message.chat.id, room, value == "on")
        except Exception:
            log.warning("Could not save autoplay setting for chat %s", message.chat.id, exc_info=True)
            return await message.reply_text("Could not save this group's autoplay setting. Try again later.")
        if room.get("current"):
            await _render_panel(message.chat.id, room["current"])
        return await message.reply_text(f"🔄 Autoplay {'enabled' if room['autoplay'] else 'disabled'} for this group.")
    if not await _ensure_voice(message):
        return
    if not admin:
        return await message.reply_text("Only chat admins and authorized users can control playback.")
    current = room["current"]
    if command == "pause":
        if current and await _calls.pause(message.chat.id):
            current["elapsed_before_pause"] = _elapsed_seconds(room, current)
            room["paused"] = True
            room["paused_at"] = asyncio.get_running_loop().time()
            await _render_panel(message.chat.id, current)
            return await message.reply_text("⏸ Playback paused.")
        return await message.reply_text("Nothing is playing.")
    if command == "resume":
        if current and await _calls.resume(message.chat.id):
            current["started_at"] = asyncio.get_running_loop().time() - current.get("elapsed_before_pause", 0)
            room["paused"] = False
            await _render_panel(message.chat.id, current)
            return await message.reply_text("▶️ Playback resumed.")
        return await message.reply_text("Nothing is paused.")
    if command == "skip":
        if not current:
            return await message.reply_text("Nothing is playing.")
        await _skip_current(message.chat.id)
        return await message.reply_text("⏭ Skipped.")
    if command in {"stop", "end"}:
        await _stop_current(message.chat.id)
        return await message.reply_text("⏹ Playback stopped and the assistant left the voice chat.")
    if command == "shuffle":
        queued = list(room["queue"])
        random.shuffle(queued)
        room["queue"] = deque(queued)
        return await message.reply_text(f"🔀 Shuffled {len(queued)} upcoming tracks.")
    if command == "loop":
        if len(message.command) < 2:
            return await message.reply_text(f"Loop count: {room['loop']} (use /loop 0-10).")
        try:
            count = int(message.command[1])
        except ValueError:
            return await message.reply_text("Use /loop 0 to disable or /loop 1-10 to repeat the current track.")
        if not 0 <= count <= 10:
            return await message.reply_text("Loop count must be from 0 to 10.")
        room["loop"] = count
        if current:
            current["repeat"] = count
            await _render_panel(message.chat.id, current)
        return await message.reply_text(f"🔁 Current track will repeat {count} time(s).")
    if command == "volume":
        if len(message.command) < 2:
            return await message.reply_text(f"Volume: {room['volume']}% (use /volume 1-200).")
        try:
            level = int(message.command[1])
            if not 1 <= level <= 200:
                raise ValueError
            await _calls.change_volume_call(message.chat.id, level)
            room["volume"] = level
            if current:
                await _render_panel(message.chat.id, current)
            return await message.reply_text(f"🔊 Volume set to {level}%.")
        except ValueError:
            return await message.reply_text("Volume must be a number from 1 to 200.")
    if command in {"mute", "unmute"}:
        await (_calls.mute if command == "mute" else _calls.unmute)(message.chat.id)
        room["muted"] = command == "mute"
        if current:
            await _render_panel(message.chat.id, current)
        return await message.reply_text("🔇 Muted." if command == "mute" else "🔊 Unmuted.")
    if command == "seek":
        if not current or not current.get("path"):
            return await message.reply_text("Nothing seekable is playing.")
        try:
            seconds = int(message.command[1])
            if seconds < 0 or (current["duration"] and seconds >= current["duration"]):
                raise ValueError
            position = await _seek_current(message.chat.id, seconds)
            if position is None:
                raise ValueError
            return await message.reply_text(f"⏩ Seeked to {_fmt_duration(position)}.")
        except (IndexError, ValueError):
            return await message.reply_text("Use /seek seconds within the current track's duration.")
        except Exception as exc:
            return await message.reply_text(f"Could not seek this track ({type(exc).__name__}).")


@app.on_callback_query(filters.regex(
    r"^nobara_music:(toggle|pause|resume|skip|vote|autoplay|stop|queue|qprev|qnext|seekback|seekfwd|loop|mute|volup|voldown|save|pllist|guide_(play|vplay|song|video)|q(play|remove):[a-f0-9]{10}|pl(view|play|delete|confirm|cancel):[a-f0-9]{16}|pladd:[a-f0-9]{16}:[a-f0-9]{10})$"
))
async def music_button(_, query: CallbackQuery):
    if not query.message or not query.message.chat:
        return await query.answer("This control is no longer available.", show_alert=True)
    chat_id = query.message.chat.id
    parts = (query.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""
    args = parts[2:]
    room = _room(chat_id)

    user_id = query.from_user.id if query.from_user else 0
    if action in {"pllist", "plview", "plplay", "pldelete", "plconfirm", "plcancel", "pladd", "save"}:
        if not user_id:
            return await query.answer("Sign in to manage personal playlists.", show_alert=True)
        collection = await _playlist_collection()
        if action == "pllist":
            playlists = await _playlist_list(user_id)
            body = "".join(f"<p><b>{html.escape(item['name'])}</b> · {len(item.get('tracks', []))} tracks</p>" for item in playlists)
            rich_html, fallback_html = _music_screen("Your Playlists", body or "<p>Create a playlist with /playlist create name.</p>")
            await edit_rich(query.message, rich_html, fallback_html, reply_markup=_playlist_markup(playlists))
            return await query.answer("Playlist library")
        if action == "save":
            current = room.get("current")
            if not current:
                return await query.answer("Nothing is playing to save.", show_alert=True)
            playlists = await _playlist_list(user_id)
            if not playlists:
                return await query.answer("Create a playlist first: /playlist create name", show_alert=True)
            rows = [[colored_button(
                f"📁 {item['name']}",
                callback_data=f"nobara_music:pladd:{item['_id']}:{current['queue_id']}",
                style="primary",
            )] for item in playlists]
            rich_html, fallback_html = _music_screen(
                "Save Track", f"<p><b>{html.escape(current['title'])}</b></p><p>Choose a playlist:</p>"
            )
            await reply_rich(query.message, rich_html, fallback_html, reply_markup=InlineKeyboardMarkup(rows))
            return await query.answer("Choose a playlist")
        if action == "pladd":
            playlist_id, queue_id = args
            current = room.get("current")
            if not current or current.get("queue_id") != queue_id:
                return await query.answer("That track has changed. Open the current player and save again.", show_alert=True)
            result = await _playlist_add_track(user_id, playlist_id, current)
            answer = {"added": "Saved to your playlist", "duplicate": "Already saved",
                      "full": "Playlist is full", "missing": "Playlist not found"}[result]
            return await query.answer(answer, show_alert=result in {"full", "missing"})
        playlist_id = args[0]
        playlist = await collection.find_one({"_id": playlist_id, "owner_id": user_id})
        if not playlist:
            return await query.answer("Playlist not found or not yours.", show_alert=True)
        if action == "plview":
            tracks = playlist.get("tracks", [])
            body = "".join(
                f"<p><b>{index:02}</b> · {html.escape(track.get('title', 'Untitled'))} · {_fmt_duration(track.get('duration', 0))}</p>"
                for index, track in enumerate(tracks[:12], start=1)
            ) or "<p>This playlist is empty. Use /playlist add name title to add tracks.</p>"
            if len(tracks) > 12:
                body += f"<p>… and {len(tracks) - 12} more tracks</p>"
            rich_html, fallback_html = _music_screen(
                f"Playlist · {playlist['name']}", body, note=f"{len(tracks)} / {MAX_PLAYLIST_TRACKS} tracks"
            )
            await edit_rich(query.message, rich_html, fallback_html,
                            reply_markup=_playlist_detail_markup(playlist))
            return await query.answer("Playlist opened")
        if action == "plplay":
            if not query.message.chat or query.message.chat.type == "private":
                return await query.answer("Open this playlist in a group to play it.", show_alert=True)
            status = await query.message.reply_text(f"🔎 Loading {html.escape(playlist['name'])}…")
            try:
                count = await _queue_playlist(
                    query.message, playlist, status=status,
                    requester=query.from_user.first_name or str(user_id),
                )
                if isinstance(count, int) and count > 0:
                    await status.edit_text(f"✅ Added {count} playlist track(s).")
                else:
                    await status.edit_text("Could not queue this playlist. Check voice playback and queue capacity.")
            except Exception as exc:
                log.exception("Saved playlist playback failed")
                await status.edit_text(f"Could not start that playlist ({type(exc).__name__}).")
            return await query.answer("Playlist queued")
        if action == "pldelete":
            rich_html, fallback_html = _music_screen(
                "Delete Playlist?", f"<p>Delete <b>{html.escape(playlist['name'])}</b> and its {len(playlist.get('tracks', []))} saved tracks?</p>"
            )
            markup = InlineKeyboardMarkup([[
                colored_button("🗑 Delete", callback_data=f"nobara_music:plconfirm:{playlist_id}", style="danger"),
                colored_button("Cancel", callback_data=f"nobara_music:plcancel:{playlist_id}", style="default"),
            ]])
            await edit_rich(query.message, rich_html, fallback_html, reply_markup=markup)
            return await query.answer("Confirm playlist deletion")
        if action == "plcancel":
            tracks = playlist.get("tracks", [])
            body = "".join(f"<p>{index:02} · {html.escape(track.get('title', 'Untitled'))}</p>" for index, track in enumerate(tracks[:12], start=1))
            rich_html, fallback_html = _music_screen(f"Playlist · {playlist['name']}", body or "<p>Playlist is empty.</p>")
            await edit_rich(query.message, rich_html, fallback_html,
                            reply_markup=_playlist_detail_markup(playlist))
            return await query.answer("Cancelled")
        if action == "plconfirm":
            await collection.delete_one({"_id": playlist_id, "owner_id": user_id})
            playlists = await _playlist_list(user_id)
            body = "".join(f"<p><b>{html.escape(item['name'])}</b> · {len(item.get('tracks', []))} tracks</p>" for item in playlists)
            rich_html, fallback_html = _music_screen("Playlist Deleted", body or "<p>Your library is empty.</p>")
            await edit_rich(query.message, rich_html, fallback_html, reply_markup=_playlist_markup(playlists))
            return await query.answer("Playlist deleted")

    guides = {
        "guide_play": "In a group: /play song title or supported link",
        "guide_vplay": "In a group: /vplay video title or supported link",
        "guide_song": "In chat: /song artist and track title",
        "guide_video": "In chat: /video title or supported link",
    }
    if action in guides:
        return await query.answer(guides[action], show_alert=True)
    if action == "queue":
        items = ([room["current"]["title"]] if room["current"] else []) + [item["title"] for item in list(room["queue"])[:10]]
        return await query.answer(("\n".join(items) or "Queue empty")[:190], show_alert=True)
    if action in {"qplay", "qremove"}:
        if not await _admin_or_auth(_, chat_id, user_id):
            return await query.answer("Only chat admins and authorized users can edit the queue.", show_alert=True)
        result = _mutate_queued_track(room, args[0], action)
        if result == "missing":
            return await query.answer("That queued track has already changed.", show_alert=True)
        if action == "qremove":
            page_size = 8
            room["queue_page"] = min(room.get("queue_page", 0), max(0, (len(room["queue"]) - 1) // page_size))
        rich_html, fallback_html, page, pages = _queue_card(room, room.get("queue_page", 0))
        room["queue_page"] = page
        await edit_rich(query.message, rich_html, fallback_html,
                        reply_markup=_queue_keyboard(room, page, pages))
        return await query.answer("Moved to the front of the queue." if action == "qplay" else "Removed from the queue.")
    if action == "vote":
        current = room.get("current")
        if not current:
            return await query.answer("Nothing is playing to vote on.", show_alert=True)
        if not user_id:
            return await query.answer("Could not identify your account for voting.", show_alert=True)
        if await _is_chat_admin(_, chat_id, user_id):
            await _skip_current(chat_id)
            return await query.answer("Admin skip — track skipped.")
        votes, required, duplicate = _cast_skip_vote(room, current, user_id)
        if duplicate:
            return await query.answer(f"Your vote is already counted ({votes}/{required}).", show_alert=True)
        if votes >= required:
            room["skip_votes"].clear()
            room["skip_vote_track"] = None
            await _skip_current(chat_id)
            return await query.answer(f"Vote passed ({votes}/{required}); skipped.")
        await _render_panel(chat_id, current)
        return await query.answer(f"Vote counted: {votes}/{required} to skip.")
    if action == "autoplay":
        if not await _is_chat_admin(_, chat_id, user_id):
            return await query.answer("Only chat admins can change group autoplay.", show_alert=True)
        await _load_autoplay(chat_id, room)
        try:
            await _set_autoplay(chat_id, room, not room["autoplay"])
        except Exception:
            log.warning("Could not save autoplay setting for chat %s", chat_id, exc_info=True)
            return await query.answer("Could not save autoplay setting.", show_alert=True)
        if room.get("current"):
            await _render_panel(chat_id, room["current"])
        return await query.answer(f"Autoplay {'on' if room['autoplay'] else 'off'}")
    if action in {"qprev", "qnext"}:
        room["queue_page"] = max(0, int(room.get("queue_page", 0)) + (-1 if action == "qprev" else 1))
        rich_html, fallback_html, page, pages = _queue_card(room, room["queue_page"])
        room["queue_page"] = page
        await edit_rich(
            query.message, rich_html, fallback_html,
            reply_markup=_queue_keyboard(room, page, pages),
        )
        return await query.answer(f"Queue page {page + 1} of {pages}")
    if not await _admin_or_auth(_, chat_id, query.from_user.id if query.from_user else 0):
        return await query.answer("Only chat admins and authorized users can control playback.", show_alert=True)
    if _calls is None:
        return await query.answer("Voice player is not configured.", show_alert=True)

    current = room.get("current")
    if action == "pause" or (action == "toggle" and not room["paused"]):
        if not current or room["paused"]:
            return await query.answer("Nothing is playing.", show_alert=True)
        if not await _calls.pause(chat_id):
            return await query.answer("Could not pause playback.", show_alert=True)
        current["elapsed_before_pause"] = _elapsed_seconds(room, current)
        room["paused"] = True
        room["paused_at"] = asyncio.get_running_loop().time()
        await _render_panel(chat_id, current)
        return await query.answer("Paused")
    if action in {"resume"} or (action == "toggle" and room["paused"]):
        if not current or not room["paused"]:
            return await query.answer("Nothing is paused.", show_alert=True)
        if not await _calls.resume(chat_id):
            return await query.answer("Could not resume playback.", show_alert=True)
        current["started_at"] = asyncio.get_running_loop().time() - current.get("elapsed_before_pause", 0)
        room["paused"] = False
        await _render_panel(chat_id, current)
        return await query.answer("Resumed")
    if action == "skip":
        if not current:
            return await query.answer("Nothing is playing.", show_alert=True)
        await _skip_current(chat_id)
        return await query.answer("Skipped")
    if action == "stop":
        await _stop_current(chat_id)
        return await query.answer("Stopped")
    if action == "loop":
        room["loop"] = 0 if room["loop"] else 1
        if current:
            current["repeat"] = room["loop"]
            await _render_panel(chat_id, current)
        return await query.answer(f"Loop {'on' if room['loop'] else 'off'}")
    if action in {"seekback", "seekfwd"}:
        if not current or not current.get("path"):
            return await query.answer("Nothing seekable is playing.", show_alert=True)
        offset = -10 if action == "seekback" else 10
        target = max(0, _elapsed_seconds(room, current) + offset)
        if offset > 0 and current.get("duration"):
            target = min(target, max(0, current["duration"] - 1))
        try:
            result = await _seek_current(chat_id, target)
            if result is None:
                return await query.answer("Could not seek this track.", show_alert=True)
            return await query.answer(f"Seeked to {_fmt_duration(result)}")
        except Exception:
            return await query.answer("Seek control is unavailable.", show_alert=True)
    if action == "mute":
        try:
            if room["muted"]:
                await _calls.unmute(chat_id)
                room["muted"] = False
            else:
                await _calls.mute(chat_id)
                room["muted"] = True
            if current:
                await _render_panel(chat_id, current)
            return await query.answer("Unmuted" if not room["muted"] else "Muted")
        except Exception:
            return await query.answer("Mute control is unavailable.", show_alert=True)
    if action in {"volup", "voldown"}:
        level = max(1, min(200, room["volume"] + (10 if action == "volup" else -10)))
        try:
            await _calls.change_volume_call(chat_id, level)
            room["volume"] = level
            if current:
                await _render_panel(chat_id, current)
            return await query.answer(f"Volume {level}%")
        except Exception:
            return await query.answer("Volume control is unavailable.", show_alert=True)
