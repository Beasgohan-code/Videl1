"""VidelBot-native anime search and downloader plugin.

The complete upstream source and original GPL notices are vendored in
``VidelBot/Anime``. This adapter exposes its scraper and download pipeline
through VidelBot's own lifecycle, commands, storage and access controls.
"""
from __future__ import annotations

import asyncio
import html
import logging
import os
import queue
import re
import shutil
import sys
import tempfile
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup, Message

import config
from core.bg import spawn
from core.db import vdb
from core.plugin_manager import PluginBase, plugin_enabled, plugin_filter, plugin_manager

log = logging.getLogger("videl.plugins.anime_download")
PLUGIN_DIR = Path(__file__).resolve().parent
BOT_DIR = PLUGIN_DIR.parents[1]
ANIME_DIR = BOT_DIR / "Anime"
_DOWNLOAD_ROOT = ANIME_DIR / "downloads"
_DOWNLOAD_ROOT.mkdir(parents=True, exist_ok=True)
# Append, do not prepend: never shadow VidelBot's config module with Anime/config.py.
if str(ANIME_DIR) not in sys.path:
    sys.path.append(str(ANIME_DIR))

from cantarella.scraper.search import get_scraper  # noqa: E402
from cantarella.scraper.base import get_binary_path  # noqa: E402


class Plugin(PluginBase):
    """Owns the automatic-episode worker and ties it to plugin enable/disable."""

    async def startup(self, client=None) -> None:
        global _CLIENT
        if client is not None:
            _CLIENT = client
        # Old persisted auto-download settings are deliberately inert.
        await _stop_worker()

    async def shutdown(self, client=None) -> None:
        await _stop_worker()

    async def on_enable(self) -> None:
        # Enabling the legacy metadata wrapper must never revive third-party
        # source scraping or automatic episode delivery.
        await _stop_worker()

    async def on_disable(self) -> None:
        await _stop_worker()

    async def on_configure(self, config_map: dict) -> None:
        # Old saved settings are retained for possible migration, but the
        # unsupported provider/download path is never started.
        await _stop_worker()


_SESSIONS: dict[str, dict] = {}
_MAX_SESSIONS = 300
_RESULT_PAGE_SIZE = 8
_EPISODE_PAGE_SIZE = 10
# The legacy third-party episode-source/downloader path is deliberately disabled.
# AniList discovery/metadata remains available through plugins/anilist instead.
ANIME_EPISODE_DOWNLOADS_ENABLED = False
_DOWNLOADS_DISABLED_TEXT = (
    "Third-party episode scraping and downloads are disabled. Use /anime for "
    "AniList metadata; official viewing links require an authorized provider."
)
_SOURCE_NAMES = {"anikoto": "Anikoto", "animesalt": "AnimeSalt"}
_DOWNLOAD_LIMIT = asyncio.Semaphore(2)
_ACTIVE_DOWNLOADS: set[str] = set()
_AUTO_SEND_BUDGET = 20
_SEARCH_LAST_USED: dict[int, float] = {}
_SOURCE_POOL = ThreadPoolExecutor(max_workers=4, thread_name_prefix="anime-source")
_SUPPORTED_HOSTS = {
    "anikoto": ("anikototv.to", "anikoto.to", "animetsu.live", "animetsu.bz"),
    "animesalt": ("animesalt.to", "aniwatchtv.to"),
}
_CLIENT = None
_WORKER: asyncio.Task | None = None


def _collection(name: str):
    return vdb.db[name]


async def _setting(key: str, default=None):
    doc = await _collection("plugin_settings").find_one({"_id": f"anime_download:{key}"})
    return doc.get("value", default) if doc else default


async def _configured_source() -> str:
    source = str(await _setting("source", "both"))
    return source if source in {"both", "anikoto", "animesalt"} else "both"


async def _set_setting(key: str, value):
    # Use the manager's public configuration path so `/plugins info` stays in
    # sync and lifecycle hooks react to settings changed from either surface.
    await plugin_manager.configure_plugin("anime_download", key, value)


def _coerce_bool(value, default: bool = False) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        normalized = value.strip().casefold()
        if normalized in {"1", "true", "on", "yes"}:
            return True
        if normalized in {"0", "false", "off", "no"}:
            return False
    return default


async def _autodel_seconds() -> int:
    try:
        return max(0, min(31_536_000, int(await _setting("autodel_seconds", 0) or 0)))
    except (TypeError, ValueError, OverflowError):
        return 0


def _is_admin(user_id: int) -> bool:
    def ids(values):
        normalized = set()
        for value in values or []:
            try:
                normalized.add(int(value))
            except (TypeError, ValueError):
                continue
        return normalized

    return int(user_id or 0) in ids(getattr(config, "ADMINS", [])) | ids(getattr(config, "OWNERS", []))


def _supported_source(value: str, default: str | None = None) -> str | None:
    """Resolve only HTTPS/HTTP URLs on a known source host; avoid substring routing."""
    try:
        parsed = urlsplit(str(value or "").strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return default
        if parsed.username or parsed.password or parsed.port not in {None, 80, 443}:
            return default
        host = parsed.hostname.casefold().rstrip(".")
        for source, domains in _SUPPORTED_HOSTS.items():
            if any(host == domain or host.endswith("." + domain) for domain in domains):
                return source
    except (TypeError, ValueError):
        pass
    return default


def _normalize_title(value: str) -> str:
    # Keep letters from all scripts; ASCII-only normalization broke Japanese titles.
    text = unicodedata.normalize("NFKC", str(value or "")).casefold()
    return " ".join("".join(ch if ch.isalnum() else " " for ch in text).split())


async def _run_blocking(function, *args):
    """Run source-site work in a small dedicated pool, not asyncio's shared pool."""
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_SOURCE_POOL, function, *args)


_CLEANUP_TASKS: set[asyncio.Task] = set()


async def _collect_download(task: asyncio.Task) -> None:
    try:
        _, work_dir = await asyncio.shield(task)
        shutil.rmtree(work_dir, ignore_errors=True)
    except Exception:
        # _download_episode removes its own directory when it fails.
        log.debug("Cancelled Anime download finished without an output directory", exc_info=True)


def _schedule_download_cleanup(task: asyncio.Task) -> None:
    cleanup = asyncio.create_task(_collect_download(task), name="anime-download-cleanup")
    _CLEANUP_TASKS.add(cleanup)
    cleanup.add_done_callback(_CLEANUP_TASKS.discard)


async def _download_cancellable(url: str, quality: str, progress: queue.Queue, user_id: int):
    """Avoid orphaned files without making plugin shutdown wait for subprocesses."""
    task = asyncio.create_task(_run_blocking(_download_episode, url, quality, progress, user_id))
    try:
        while not task.done():
            await asyncio.sleep(0.25)
            # The upstream reporter writes every progress event to this queue;
            # drain it during unattended auto-downloads to bound memory use.
            while True:
                try:
                    progress.get_nowait()
                except queue.Empty:
                    break
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        _schedule_download_cleanup(task)
        raise


async def _require_admin(message: Message) -> bool:
    user = message.from_user
    if user and _is_admin(user.id):
        return True
    await message.reply_text("⛔ This Anime control is restricted to VidelBot admins.")
    return False


def _new_session(user_id: int, **state) -> str:
    import secrets

    now = datetime.now(timezone.utc)
    for old_sid, session in list(_SESSIONS.items()):
        if session.get("expires_at", now) <= now:
            _SESSIONS.pop(old_sid, None)
    sid = secrets.token_hex(8)
    _SESSIONS[sid] = {"uid": int(user_id), "expires_at": now + timedelta(minutes=30), **state}
    while len(_SESSIONS) > _MAX_SESSIONS:
        _SESSIONS.pop(next(iter(_SESSIONS)))
    return sid


def _get_session(sid: str, user_id: int) -> dict | None:
    session = _SESSIONS.get(sid)
    if not session or session.get("uid") != int(user_id):
        return None
    if session.get("expires_at", datetime.min.replace(tzinfo=timezone.utc)) <= datetime.now(timezone.utc):
        _SESSIONS.pop(sid, None)
        return None
    return session


def _get_scraper(source: str, **kwargs):
    return get_scraper(source, **kwargs)


def _close_scraper(scraper) -> None:
    session = getattr(getattr(scraper, "client", None), "session", None)
    close = getattr(session, "close", None)
    if close:
        try:
            close()
        except Exception:
            log.debug("Could not close Anime source session", exc_info=True)


def _search_sources(query: str, source_mode: str = "both") -> list[dict]:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return []
    source_hint = _supported_source(query)
    sources = [source_hint] if source_hint else ([source_mode] if source_mode != "both" else ["anikoto", "animesalt"])
    found: list[dict] = []
    seen: set[str] = set()
    for source in sources:
        scraper = None
        try:
            scraper = _get_scraper(source)
            for item in scraper.search_anime(query, limit=24):
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "Anime").strip()[:200]
                if _supported_source(url) != source:
                    continue
                key = url.lower()
                if key in seen:
                    continue
                seen.add(key)
                found.append({**item, "url": url, "title": title, "source": source})
        except Exception as exc:
            log.warning("Anime search failed for %s: %s", source, exc)
        finally:
            if scraper:
                _close_scraper(scraper)
    return found[:48]


def _list_episodes(url: str) -> list[dict]:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return []
    source = _supported_source(url)
    if not source:
        raise ValueError("Unsupported anime source URL")
    scraper = _get_scraper(source)
    try:
        return scraper.list_episodes(url)
    finally:
        _close_scraper(scraper)


def _recently_updated(source_mode: str = "both") -> list[dict]:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return []
    result: list[dict] = []
    seen: set[str] = set()
    sources = ("anikoto", "animesalt") if source_mode == "both" else (source_mode,)
    for source in sources:
        scraper = None
        try:
            scraper = _get_scraper(source)
            for item in scraper.fetch_recently_updated(per_page=20):
                url = str(item.get("url") or "").strip()
                title = str(item.get("title") or "Anime").strip()[:200]
                if _supported_source(url) != source:
                    continue
                key = url.lower()
                if key in seen:
                    continue
                seen.add(key)
                result.append({**item, "url": url, "title": title, "source": source})
        except Exception as exc:
            log.warning("Anime update lookup failed for %s: %s", source, exc)
        finally:
            if scraper:
                _close_scraper(scraper)
    return result[:32]


def _fetch_schedule() -> list[dict]:
    """Legacy schedule scraper is disabled; use AniList metadata instead."""
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return []
    try:
        from bs4 import BeautifulSoup
        from curl_cffi import requests as c_requests

        today = datetime.now(ZoneInfo("Asia/Kolkata")).strftime("%Y-%m-%d")
        url = f"https://aniwatchtv.to/ajax/schedule/list?date={today}&tzOffset=-330"
        with c_requests.Session(impersonate="chrome124") as session:
            response = session.get(url, timeout=20)
            response.raise_for_status()
            markup = response.json().get("html", "")
        soup = BeautifulSoup(markup, "html.parser")
        items = []
        for row in soup.select("li"):
            title_node = row.select_one(".film-name")
            time_node = row.select_one(".time")
            link_node = row.select_one("a.tsl-link")
            if title_node and link_node:
                items.append({
                    "title": title_node.get_text(" ", strip=True),
                    "time": time_node.get_text(" ", strip=True) if time_node else "Unknown",
                    "url": str(link_node.get("href") or ""),
                })
        return items[:40]
    except Exception as exc:
        log.warning("Anime schedule unavailable: %s", exc)
        return []


def _cleanup_stale_downloads(max_age_hours: int = 48) -> None:
    cutoff = datetime.now(timezone.utc).timestamp() - max_age_hours * 3600
    try:
        for path in _DOWNLOAD_ROOT.iterdir():
            try:
                if path.is_dir() and not path.is_symlink() and path.stat().st_mtime < cutoff:
                    shutil.rmtree(path, ignore_errors=True)
            except OSError:
                log.debug("Could not inspect stale Anime download path %s", path, exc_info=True)
    except OSError:
        log.warning("Could not scan Anime temporary download directory", exc_info=True)


def _download_episode(url: str, quality: str, progress_queue: queue.Queue, user_id: int):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        raise RuntimeError(_DOWNLOADS_DISABLED_TEXT)
    binary = get_binary_path()
    if not binary or not Path(binary).is_file():
        raise RuntimeError("N_m3u8DL-RE was not found. Install it or add it to PATH.")
    if os.name == "posix" and not os.access(binary, os.X_OK):
        raise RuntimeError(f"N_m3u8DL-RE is not executable: {binary} (check file permissions)")
    source = _supported_source(url)
    if not source:
        raise ValueError("Unsupported anime source URL")
    work_dir = tempfile.mkdtemp(prefix=f"{user_id}_", dir=_DOWNLOAD_ROOT)
    scraper = None
    try:
        scraper = _get_scraper(source, download_path=work_dir, progress_queue=progress_queue)
        ok = scraper.download_episode(url, quality=quality)
        outputs = sorted(
            (p for p in Path(work_dir).rglob("*") if p.is_file() and p.suffix.lower() in {".mkv", ".mp4", ".m4v"}),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not ok or not outputs:
            raise RuntimeError("The source did not produce a downloadable episode.")
        return outputs, work_dir
    except Exception:
        shutil.rmtree(work_dir, ignore_errors=True)
        raise
    finally:
        if scraper:
            _close_scraper(scraper)


def _trim_label(text: str, size: int = 38) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= size else text[: size - 1] + "…"


def _results_keyboard(sid: str, page: int) -> InlineKeyboardMarkup:
    results = _SESSIONS[sid]["results"]
    page = max(0, min(int(page), max(0, (len(results) - 1) // _RESULT_PAGE_SIZE)))
    start = page * _RESULT_PAGE_SIZE
    buttons = [
        [Btn(f"{_trim_label(item['title'])} · {_SOURCE_NAMES.get(item['source'], item['source'])}", callback_data=f"ad:r:{sid}:{idx}")]
        for idx, item in enumerate(results[start : start + _RESULT_PAGE_SIZE], start)
    ]
    nav = []
    if page:
        nav.append(Btn("‹ Previous", callback_data=f"ad:rp:{sid}:{page - 1}"))
    if start + _RESULT_PAGE_SIZE < len(results):
        nav.append(Btn("Next ›", callback_data=f"ad:rp:{sid}:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([Btn("✖ Close", callback_data=f"ad:x:{sid}")])
    return InlineKeyboardMarkup(buttons)


def _episodes_keyboard(sid: str, page: int) -> InlineKeyboardMarkup:
    episodes = _SESSIONS[sid]["episodes"]
    page = max(0, min(int(page), max(0, (len(episodes) - 1) // _EPISODE_PAGE_SIZE)))
    start = page * _EPISODE_PAGE_SIZE
    buttons = []
    for idx, item in enumerate(episodes[start : start + _EPISODE_PAGE_SIZE], start):
        number = item.get("ep_number") or idx + 1
        title = _trim_label(item.get("title") or f"Episode {number}", 30)
        buttons.append([Btn(f"Ep {number} · {title}", callback_data=f"ad:e:{sid}:{idx}")])
    nav = []
    if page:
        nav.append(Btn("‹ Previous", callback_data=f"ad:ep:{sid}:{page - 1}"))
    if start + _EPISODE_PAGE_SIZE < len(episodes):
        nav.append(Btn("Next ›", callback_data=f"ad:ep:{sid}:{page + 1}"))
    if nav:
        buttons.append(nav)
    buttons.append([Btn("↩ Results", callback_data=f"ad:back:{sid}"), Btn("✖ Close", callback_data=f"ad:x:{sid}")])
    return InlineKeyboardMarkup(buttons)


def _quality_keyboard(sid: str, episode_index: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [Btn("Auto", callback_data=f"ad:q:{sid}:{episode_index}:auto"), Btn("All", callback_data=f"ad:q:{sid}:{episode_index}:all")],
        [Btn("1080p", callback_data=f"ad:q:{sid}:{episode_index}:1080"), Btn("720p", callback_data=f"ad:q:{sid}:{episode_index}:720")],
        [Btn("480p", callback_data=f"ad:q:{sid}:{episode_index}:480"), Btn("360p", callback_data=f"ad:q:{sid}:{episode_index}:360")],
        [Btn("↩ Episodes", callback_data=f"ad:ep:{sid}:0")],
    ])


async def _delete_after(client, chat_id: int, message_id: int, seconds: int) -> None:
    try:
        await asyncio.sleep(seconds)
        await client.delete_messages(chat_id, message_id)
    except Exception:
        log.debug("Auto-delete failed for %s/%s", chat_id, message_id, exc_info=True)


async def _send_files(client, chat_id: int, files: list[Path], title: str, episode_no: str, work_dir: str, reply_to: int | None = None):
    autodel = await _autodel_seconds()
    try:
        for file_path in files:
            if file_path.stat().st_size > 1_900_000_000:
                raise RuntimeError(f"{file_path.name} is too large for a Telegram bot upload.")
            caption = f"🎌 {title} · Episode {episode_no}"
            sent = await client.send_document(
                chat_id=chat_id,
                document=str(file_path),
                caption=caption[:900],
                reply_to_message_id=reply_to,
            )
            if autodel > 0:
                spawn(_delete_after(client, chat_id, sent.id, autodel), name="anime-result-autodelete")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


async def _search_command(message: Message, query: str) -> None:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    query = (query or "").strip()
    if not query:
        return await message.reply_text("<b>Usage:</b> <code>/animewatch title or source URL</code>")
    user_id = message.from_user.id if message.from_user else 0
    now = asyncio.get_running_loop().time()
    previous = _SEARCH_LAST_USED.get(user_id, 0.0)
    if now - previous < 4:
        return await message.reply_text("Please wait a few seconds before searching again.")
    _SEARCH_LAST_USED[user_id] = now
    if len(_SEARCH_LAST_USED) > 2048:
        _SEARCH_LAST_USED.clear()
        _SEARCH_LAST_USED[user_id] = now
    status = await message.reply_text("🔎 Searching supported anime sources…")
    try:
        source_mode = await _configured_source()
        results = await _run_blocking(_search_sources, query, source_mode)
    except Exception as exc:
        log.exception("Anime search failed")
        return await status.edit_text(f"❌ Search failed: <code>{html.escape(str(exc)[:180])}</code>")
    if not results:
        return await status.edit_text("No anime results found. The source may be unavailable; try again later.")
    sid = _new_session(message.from_user.id if message.from_user else 0, query=query, results=results)
    await status.edit_text(
        f"🎌 <b>Results for</b> <code>{html.escape(query[:100])}</code>\nChoose a title:",
        reply_markup=_results_keyboard(sid, 0),
    )


@Client.on_message(filters.command("animewatch") & plugin_filter("anime_download"))
async def animewatch_cmd(client: Client, message: Message):
    query = (message.text or "").split(None, 1)[1].strip() if message.command and len(message.command) > 1 else ""
    await _search_command(message, query)


@Client.on_message(filters.command("animeongoing") & plugin_filter("anime_download"))
async def animeongoing_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    status = await message.reply_text("📡 Loading recently updated anime…")
    try:
        source_mode = await _configured_source()
        results = await _run_blocking(_recently_updated, source_mode)
    except Exception as exc:
        log.exception("Anime updates lookup failed")
        return await status.edit_text(f"❌ Could not load updates: <code>{html.escape(str(exc)[:180])}</code>")
    if not results:
        return await status.edit_text("No recent updates were returned. Anime source sites may be unavailable.")
    sid = _new_session(message.from_user.id if message.from_user else 0, query="recent", results=results)
    await status.edit_text("📡 <b>Recently updated anime</b>\nChoose a title to view its episodes:", reply_markup=_results_keyboard(sid, 0))


@Client.on_message(filters.command("animeschedule") & plugin_filter("anime_download"))
async def animeschedule_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    status = await message.reply_text("📆 Fetching today's release schedule (IST)…")
    items = await _run_blocking(_fetch_schedule)
    if not items:
        return await status.edit_text("No schedule was returned. The upstream schedule endpoint may be unavailable or empty today.")
    lines = ["📆 <b>Today's anime schedule · IST</b>"]
    for item in items:
        lines.append(f"• <b>{html.escape(str(item.get('title') or 'Anime'))}</b> — {html.escape(str(item.get('time') or 'Unknown'))}")
    await status.edit_text("\n".join(lines)[:4000], disable_web_page_preview=True)


@Client.on_message(filters.private & filters.command("animemanage") & plugin_filter("anime_download"))
async def animemanage_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    auto = _coerce_bool(await _setting("auto_download", False))
    mode = str(await _setting("mapping_mode", "batch"))
    source = str(await _setting("source", "both"))
    quality = str(await _setting("auto_quality", "all"))
    autodel = await _autodel_seconds()
    mappings = await _collection("anime_download_mappings").count_documents({})
    await message.reply_text(
        "<b>🎌 Anime downloader controls</b>\n"
        f"Auto-download: <b>{'ON' if auto else 'OFF'}</b>\n"
        f"Source: <code>{html.escape(source)}</code> · Mapping mode: <code>{html.escape(mode)}</code>\n"
        f"Auto quality: <code>{html.escape(quality)}</code> · Auto-delete: <code>{autodel}s</code>\n"
        f"Mapped channels: <code>{mappings}</code>\n\n"
        "Commands: <code>/animeauto on|off</code>, <code>/animemap</code>, <code>/animeunmap</code>, "
        "<code>/animemaps</code>, <code>/animesource</code>, <code>/animemode</code>, "
        "<code>/animequality</code>, <code>/animeautodel</code>"
    )


@Client.on_message(filters.private & filters.command("animeauto") & plugin_filter("anime_download"))
async def animeauto_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    if not args:
        enabled = _coerce_bool(await _setting("auto_download", False))
        return await message.reply_text(f"Auto anime downloads are <b>{'ON' if enabled else 'OFF'}</b>. Use <code>/animeauto on</code> or <code>/animeauto off</code>.")
    value = args[0].lower()
    if value not in {"on", "off", "true", "false", "1", "0"}:
        return await message.reply_text("Usage: <code>/animeauto on</code> or <code>/animeauto off</code>")
    enabled = value in {"on", "true", "1"}
    await _set_setting("auto_download", enabled)
    if enabled:
        _start_worker(client)
        await message.reply_text("✅ Automatic anime updates enabled. Map titles to destination channels with <code>/animemap</code>.")
    else:
        await _stop_worker()
        await message.reply_text("⏸ Automatic anime downloads disabled.")


@Client.on_message(filters.private & filters.command("animesource") & plugin_filter("anime_download"))
async def animesource_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    allowed = {"both", "anikoto", "animesalt"}
    if not args:
        return await message.reply_text(f"Current source: <code>{html.escape(str(await _setting('source', 'both')))}</code>. Choose both, anikoto, or animesalt.")
    source = args[0].lower()
    if source not in allowed:
        return await message.reply_text("Usage: <code>/animesource both|anikoto|animesalt</code>")
    await _set_setting("source", source)
    await message.reply_text(f"✅ Anime source set to <code>{source}</code>.")


@Client.on_message(filters.private & filters.command("animequality") & plugin_filter("anime_download"))
async def animequality_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    allowed = {"all", "auto", "360", "480", "720", "1080"}
    if not args:
        return await message.reply_text(f"Auto-download quality: <code>{html.escape(str(await _setting('auto_quality', 'all')))}</code>. Options: all, auto, 360, 480, 720, 1080.")
    quality = args[0].lower()
    if quality not in allowed:
        return await message.reply_text("Usage: <code>/animequality all|auto|360|480|720|1080</code>")
    await _set_setting("auto_quality", quality)
    await message.reply_text(f"✅ Auto-download quality set to <code>{quality}</code>.")


@Client.on_message(filters.private & filters.command("animemode") & plugin_filter("anime_download"))
async def animemode_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    if not args:
        return await message.reply_text(f"Mapping mode is <code>{html.escape(str(await _setting('mapping_mode', 'batch')))}</code>. Choose batch or single.")
    mode = args[0].lower()
    if mode not in {"batch", "single"}:
        return await message.reply_text("Usage: <code>/animemode batch|single</code>")
    await _set_setting("mapping_mode", mode)
    await message.reply_text(f"✅ Mapping mode set to <code>{mode}</code>.")


@Client.on_message(filters.private & filters.command("animeautodel") & plugin_filter("anime_download"))
async def animeautodel_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    if not args:
        seconds = await _autodel_seconds()
        return await message.reply_text(f"Auto-delete is <code>{seconds}s</code>. Use <code>/animeautodel 600</code>; 0 disables it.")
    try:
        seconds = int(args[0])
        if seconds < 0 or seconds > 31_536_000:
            raise ValueError
    except ValueError:
        return await message.reply_text("Enter seconds from 0 to 31536000.")
    await _set_setting("autodel_seconds", seconds)
    await message.reply_text(f"✅ Anime output auto-delete set to <code>{seconds}s</code>.")


@Client.on_message(filters.private & filters.command("animemap") & plugin_filter("anime_download"))
async def animemap_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    if len(args) < 2:
        return await message.reply_text("Usage: <code>/animemap -1001234567890 Anime Title</code>")
    try:
        chat_id = int(args[0])
    except ValueError:
        return await message.reply_text("Channel ID must be a Telegram integer such as <code>-1001234567890</code>.")
    raw_title = " ".join(args[1:]).strip()
    title = _normalize_title(raw_title)
    if not title or len(title) > 180:
        return await message.reply_text("Provide an anime title between 1 and 180 characters.")
    try:
        chat = await client.get_chat(chat_id)
        label = chat.title or chat.first_name or str(chat_id)
        member = await client.get_chat_member(chat_id, "me")
        status = str(getattr(member, "status", "")).lower().split(".")[-1]
        if status not in {"administrator", "owner", "creator"} or getattr(member, "can_post_messages", True) is False:
            return await message.reply_text("⛔ Add VidelBot as a channel administrator with permission to post before mapping it.")
    except Exception as exc:
        return await message.reply_text(f"Can't access/post to that destination: <code>{html.escape(str(exc)[:180])}</code>")
    await _collection("anime_download_mappings").update_one(
        {"_id": chat_id}, {"$addToSet": {"anime_names": title}}, upsert=True
    )
    await message.reply_text(f"✅ Mapped <code>{html.escape(title)}</code> → <b>{html.escape(label)}</b> (<code>{chat_id}</code>).")


@Client.on_message(filters.private & filters.command("animeunmap") & plugin_filter("anime_download"))
async def animeunmap_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    args = message.command[1:] if message.command else []
    if not args:
        return await message.reply_text("Usage: <code>/animeunmap -1001234567890 [Anime Title]</code>")
    try:
        chat_id = int(args[0])
    except ValueError:
        return await message.reply_text("Channel ID must be an integer.")
    mappings = _collection("anime_download_mappings")
    if len(args) > 1:
        raw_title = " ".join(args[1:]).strip()
        title = _normalize_title(raw_title)
        if not title:
            return await message.reply_text("Provide the mapped anime title to remove.")
        await mappings.update_one(
            {"_id": chat_id},
            {"$pull": {"anime_names": {"$in": [title, raw_title.casefold()]}}},
        )
        doc = await mappings.find_one({"_id": chat_id})
        if doc and not doc.get("anime_names"):
            await mappings.delete_one({"_id": chat_id})
        return await message.reply_text(f"✅ Removed mapping for <code>{html.escape(title)}</code> from <code>{chat_id}</code>.")
    await mappings.delete_one({"_id": chat_id})
    await message.reply_text(f"✅ All Anime mappings removed for <code>{chat_id}</code>.")


@Client.on_message(filters.private & filters.command("animemaps") & plugin_filter("anime_download"))
async def animemaps_cmd(client: Client, message: Message):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await message.reply_text(_DOWNLOADS_DISABLED_TEXT)
    if not await _require_admin(message):
        return
    rows = await _collection("anime_download_mappings").find({}).sort("_id", 1).to_list(length=100)
    if not rows:
        return await message.reply_text("No Anime channel mappings are configured. Use <code>/animemap</code>.")
    chunks = ["<b>🎌 Anime destination mappings</b>"]
    for row in rows:
        names = ", ".join(html.escape(str(name)[:180]) for name in row.get("anime_names", [])[:20])
        line = f"• <code>{int(row['_id'])}</code>: {names or '—'}"
        if len("\n".join(chunks)) + len(line) > 3500:
            await message.reply_text("\n".join(chunks))
            chunks = ["<b>🎌 Anime destination mappings · continued</b>"]
        chunks.append(line)
    if len(rows) == 100:
        chunks.append("Showing first 100 channel mappings.")
    await message.reply_text("\n".join(chunks))


@Client.on_message(filters.private & filters.command("animehelp") & plugin_filter("anime_download"))
async def animehelp_cmd(client: Client, message: Message):
    await message.reply_text(
        "<b>Anime information</b>\n"
        "Use <code>/anime title</code> for AniList metadata and links to AniList / MyAnimeList records.\n\n"
        "Third-party episode scraping, downloads and auto-delivery are disabled.\n\n"
        "The Anime commands are distinct from AniList's existing <code>/anime</code> search."
    )


async def _mapping_targets(title: str) -> list[int]:
    normalized = _normalize_title(title)
    if not normalized:
        return []
    docs = await _collection("anime_download_mappings").find({}).to_list(length=500)
    targets = []
    for doc in docs:
        for candidate in doc.get("anime_names", []):
            mapped = _normalize_title(str(candidate))
            if normalized == mapped:
                targets.append(int(doc["_id"]))
                break
    return targets


async def _auto_send_one(client, source: str, anime: dict, episode: dict, channel_id: int, quality: str) -> bool:
    ep_no = str(episode.get("ep_number") or "0")
    episode_key = episode.get("ep_id") or episode.get("url") or ep_no
    identity = f"{source}:{anime.get('id') or anime.get('url')}:{episode_key}:{channel_id}"
    processed = _collection("anime_download_processed")
    prior = await processed.find_one({"_id": identity})
    if prior and (prior.get("complete") or ("processed_at" in prior and "sent_files" not in prior)):
        return False
    sent_names = set(prior.get("sent_files", [])) if prior else set()
    progress: queue.Queue = queue.Queue()
    work_dir = None
    try:
        async with _DOWNLOAD_LIMIT:
            files, work_dir = await _download_cancellable(episode["url"], quality, progress, 0)
        if not plugin_enabled("anime_download"):
            shutil.rmtree(work_dir, ignore_errors=True)
            return False
        autodel = await _autodel_seconds()
        for file_path in files:
            file_key = file_path.name
            if file_key in sent_names:
                continue
            if file_path.stat().st_size > 1_900_000_000:
                raise RuntimeError("episode exceeds Telegram bot upload size")
            caption = f"🎌 {anime.get('title', 'Anime')} · Episode {ep_no}"
            sent = await client.send_document(chat_id=channel_id, document=str(file_path), caption=caption[:900])
            await processed.update_one(
                {"_id": identity},
                {
                    "$set": {"source": source, "anime": anime.get("title"), "episode": ep_no,
                             "chat_id": channel_id, "processed_at": datetime.now(timezone.utc)},
                    "$addToSet": {"sent_files": file_key},
                },
                upsert=True,
            )
            if autodel > 0:
                spawn(_delete_after(client, channel_id, sent.id, autodel), name="anime-channel-autodelete")
        await processed.update_one(
            {"_id": identity},
            {"$set": {"complete": True, "processed_at": datetime.now(timezone.utc)}},
            upsert=True,
        )
        return True
    except Exception:
        log.exception("Automatic Anime download/send failed for %s Ep %s", anime.get("title"), ep_no)
        return False
    finally:
        if work_dir:
            shutil.rmtree(work_dir, ignore_errors=True)


async def _auto_cycle(client) -> None:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return
    source_mode = await _configured_source()
    quality = str(await _setting("auto_quality", "all"))
    if quality not in {"all", "auto", "360", "480", "720", "1080"}:
        quality = "all"
    mode = str(await _setting("mapping_mode", "batch"))
    if mode not in {"batch", "single"}:
        mode = "batch"
    # Keep the processed ledger bounded without relying on Mongo TTL-index rights.
    await _collection("anime_download_processed").delete_many({
        "processed_at": {"$lt": datetime.now(timezone.utc) - timedelta(days=90)}
    })
    entries = await _run_blocking(_recently_updated, source_mode)
    attempts = 0
    for anime in entries[:20]:
        targets = await _mapping_targets(str(anime.get("title") or ""))
        if not targets:
            continue
        try:
            episodes = await _run_blocking(_list_episodes, anime["url"])
        except Exception:
            log.exception("Auto Anime episode listing failed for %s", anime.get("title"))
            continue
        if not episodes:
            continue
        chosen = episodes[-3:] if mode == "batch" else episodes[-1:]
        for episode in chosen:
            for chat_id in targets:
                if attempts >= _AUTO_SEND_BUDGET:
                    return
                attempts += 1
                sent = await _auto_send_one(client, anime.get("source", "anikoto"), anime, episode, chat_id, quality)
                if sent:
                    await asyncio.sleep(1)  # stay comfortably below Telegram's send rate limits


async def _worker_loop(client) -> None:
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return
    while plugin_enabled("anime_download"):
        # PluginManager initializes before the primary Telegram client starts.
        # Wait for Telegram readiness before the first auto-post cycle.
        if not getattr(client, "is_connected", True):
            await asyncio.sleep(2)
            continue
        try:
            if _coerce_bool(await _setting("auto_download", False)):
                await _auto_cycle(client)
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("Automatic Anime worker cycle failed")
        try:
            configured_interval = int(await _setting("poll_interval_seconds", 900) or 900)
        except (TypeError, ValueError, OverflowError):
            configured_interval = 900
        interval = max(300, min(86400, configured_interval))
        await asyncio.sleep(interval)


def _start_worker(client) -> None:
    """Compatibility no-op: unauthorized/unverified source delivery is disabled."""
    global _CLIENT, _WORKER
    _CLIENT = client
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return
    if _WORKER is None or _WORKER.done():
        _WORKER = asyncio.create_task(_worker_loop(client), name="videl-anime-auto-download")


async def _stop_worker() -> None:
    global _WORKER
    if _WORKER and not _WORKER.done():
        _WORKER.cancel()
        try:
            await _WORKER
        except asyncio.CancelledError:
            pass
    _WORKER = None


@Client.on_callback_query(filters.regex(r"^ad:(r|rp|e|ep|q|back|x):([0-9a-f]{16})(?::(\d+))?(?::([a-z0-9]+))?$"))
async def anime_download_callback(client: Client, query: CallbackQuery):
    if not ANIME_EPISODE_DOWNLOADS_ENABLED:
        return await query.answer(_DOWNLOADS_DISABLED_TEXT, show_alert=True)
    if not plugin_enabled("anime_download"):
        return await query.answer("Anime downloader plugin is disabled.", show_alert=True)
    match = query.matches[0]
    action, sid, raw_index, raw_quality = match.group(1), match.group(2), match.group(3), match.group(4)
    user_id = query.from_user.id if query.from_user else 0
    session = _get_session(sid, user_id)
    if not session:
        return await query.answer("This Anime selection expired. Run /animewatch again.", show_alert=True)
    try:
        if action == "x":
            _SESSIONS.pop(sid, None)
            await query.answer("Closed")
            return await query.message.edit_text("Anime selection closed.")
        if action == "rp":
            await query.answer()
            return await query.message.edit_reply_markup(_results_keyboard(sid, int(raw_index or 0)))
        if action == "back":
            await query.answer()
            return await query.message.edit_text("Choose a title:", reply_markup=_results_keyboard(sid, 0))
        if action == "r":
            idx = int(raw_index or 0)
            result = session["results"][idx]
            await query.answer("Loading episodes…")
            status = await query.message.edit_text(f"📺 Loading episodes for <b>{html.escape(result['title'])}</b>…")
            try:
                episodes = await _run_blocking(_list_episodes, result["url"])
            except Exception as exc:
                log.exception("Anime episode lookup failed")
                return await status.edit_text(f"❌ Could not list episodes: <code>{html.escape(str(exc)[:180])}</code>")
            if not episodes:
                return await status.edit_text("No episodes were found for this title.")
            session.update(selected=result, episodes=episodes)
            return await status.edit_text(
                f"📺 <b>{html.escape(result['title'])}</b> · {len(episodes)} episodes\nChoose an episode:",
                reply_markup=_episodes_keyboard(sid, 0),
            )
        if action == "ep":
            await query.answer()
            return await query.message.edit_reply_markup(_episodes_keyboard(sid, int(raw_index or 0)))
        if action == "e":
            idx = int(raw_index or 0)
            episode = session["episodes"][idx]
            number = html.escape(str(episode.get("ep_number") or idx + 1))
            title = html.escape(str(episode.get("title") or "Episode"))
            await query.answer()
            return await query.message.edit_text(
                f"⬇️ Choose quality for <b>{html.escape(str(session['selected']['title']))}</b> · Episode {number}\n{title}",
                reply_markup=_quality_keyboard(sid, idx),
            )
        if action == "q":
            idx = int(raw_index or 0)
            quality = raw_quality if raw_quality in {"auto", "all", "360", "480", "720", "1080"} else "auto"
            episode = session["episodes"][idx]
            download_key = f"{sid}:{idx}"
            if download_key in _ACTIVE_DOWNLOADS:
                return await query.answer("This episode is already downloading.", show_alert=True)
            _ACTIVE_DOWNLOADS.add(download_key)
            task = None
            work_dir = None
            try:
                await query.answer("Starting download…")
                status = await query.message.reply_text("⏳ Preparing the selected episode…")
                async with _DOWNLOAD_LIMIT:
                    progress_queue: queue.Queue = queue.Queue()
                    task = asyncio.create_task(_run_blocking(_download_episode, episode["url"], quality, progress_queue, user_id))
                    latest_progress = ""
                    last_update = 0.0
                    try:
                        while not task.done():
                            await asyncio.sleep(2)
                            while True:
                                try:
                                    payload = progress_queue.get_nowait()
                                except queue.Empty:
                                    break
                                if payload.get("percent"):
                                    latest_progress = f"\n{html.escape(str(payload['percent']))} · {html.escape(str(payload.get('speed') or ''))}"
                            now = asyncio.get_running_loop().time()
                            if latest_progress and now - last_update >= 5:
                                try:
                                    await status.edit_text("📥 Downloading episode…" + latest_progress)
                                except Exception:
                                    pass
                                last_update = now
                        files, work_dir = await asyncio.shield(task)
                        if not plugin_enabled("anime_download"):
                            shutil.rmtree(work_dir, ignore_errors=True)
                            work_dir = None
                            return await status.edit_text("⏸ Anime plugin was disabled; the downloaded temporary files were removed.")
                        await _send_files(
                            client, query.message.chat.id, files,
                            str(session["selected"]["title"]),
                            str(episode.get("ep_number") or idx + 1), work_dir,
                            reply_to=query.message.id,
                        )
                        work_dir = None  # _send_files owns and removes it.
                        await status.edit_text("✅ Episode sent.")
                    except asyncio.CancelledError:
                        # N_m3u8DL-RE runs in a worker thread; reap output later.
                        if task and not task.cancelled() and work_dir is None:
                            _schedule_download_cleanup(task)
                        raise
                    except Exception as exc:
                        log.exception("Anime episode download/send failed")
                        await status.edit_text(f"❌ Download failed: <code>{html.escape(str(exc)[:220])}</code>")
                    finally:
                        if work_dir:
                            shutil.rmtree(work_dir, ignore_errors=True)
            finally:
                _ACTIVE_DOWNLOADS.discard(download_key)
            return
    except (IndexError, KeyError, ValueError) as exc:
        log.warning("Invalid Anime callback state: %s", exc)
        return await query.answer("Selection expired or invalid. Run /animewatch again.", show_alert=True)
    except Exception as exc:
        log.exception("Anime downloader callback failed")
        try:
            return await query.answer(f"Error: {str(exc)[:180]}", show_alert=True)
        except Exception:
            return
