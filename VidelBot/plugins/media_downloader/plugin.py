"""First-party public-media downloader with metadata-first interaction.

Direct files use Videl's SSRF-guarded leech pipeline (aria2c acceleration when
available). Public media pages use yt-dlp, Streamlink, and gallery-dl without
browser cookies, local config, or login credentials. DRM and paywall/login
circumvention are deliberately unsupported.
"""
from __future__ import annotations

import asyncio
import base64
import contextlib
import html
import json
import logging
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit

import aiohttp
from pyrogram import Client, enums, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton as Btn, InlineKeyboardMarkup, Message

import config
from core import rich
from core.plugin_manager import plugin_enabled, plugin_filter
from core.rich import Doc
from core.public_http import validate_url
from platform_core import providers

log = logging.getLogger("videl.plugins.media_downloader")

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
MAGNET_RE = re.compile(r"magnet:\?[^\s<>\"']+", re.I)
TELEGRAM_HOSTS = {"t.me", "www.t.me", "telegram.me", "www.telegram.me"}
NSFW_WORD_RE = re.compile(r"(?:\b(?:nsfw|adult|explicit|porn|hentai|xxx|r18|r-18|erotic)\b|18\+)", re.I)
DIRECT_MEDIA_EXTS = {
    ".3gp", ".aac", ".avi", ".flac", ".gif", ".jpeg", ".jpg", ".m3u8", ".m4a",
    ".mkv", ".mov", ".mp3", ".mp4", ".mpeg", ".mpg", ".ogg", ".opus", ".png",
    ".ts", ".wav", ".webm", ".webp",
}
KNOWN_ADULT_HOSTS = {
    "xvideos.com", "xnxx.com", "pornhub.com", "redtube.com", "rule34.xxx", "e621.net",
}
MAX_GALLERY_ITEMS = 20
MAX_METADATA_BYTES = 1024 * 1024
MAX_PENDING = 200
SESSION_TTL = 15 * 60
ADULT_TERMS_VERSION = "2026-11"
_PENDING: dict[str, dict] = {}
_QBITTORRENT_ADD_LOCK = asyncio.Lock()


def _host_matches(host: str, domains) -> bool:
    host = (host or "").lower().rstrip(".")
    return any(host == domain or host.endswith("." + domain) for domain in domains)


def _domain(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().rstrip(".")


def _is_nsfw(url: str, metadata=None) -> bool:
    if _host_matches(_domain(url), KNOWN_ADULT_HOSTS) or NSFW_WORD_RE.search(url):
        return True
    metadata = metadata if isinstance(metadata, dict) else {}
    try:
        if int(metadata.get("age_limit") or 0) >= 18:
            return True
    except (TypeError, ValueError):
        pass
    if metadata.get("age_restricted") is True or metadata.get("is_adult") is True:
        return True
    for key in ("rating", "content_rating", "category", "subcategory", "title", "description"):
        if NSFW_WORD_RE.search(str(metadata.get(key) or "")):
            return True
    tags = []
    for key in ("tags", "tag", "categories"):
        values = metadata.get(key) or []
        if isinstance(values, str):
            values = re.split(r"[,| ]+", values)
        if isinstance(values, (list, tuple, set)):
            tags.extend(values)
    return any(NSFW_WORD_RE.search(str(tag)) for tag in tags if tag)


async def _prune_pending(now=None):
    now = time.time() if now is None else now
    stale = [sid for sid, item in _PENDING.items() if now - item.get("created", 0) > SESSION_TTL]
    while len(_PENDING) - len(stale) > MAX_PENDING:
        sid = next((key for key in _PENDING if key not in stale), None)
        if sid is None:
            break
        stale.append(sid)
    for sid in stale:
        item = _PENDING.pop(sid, None) or {}
        if item.get("torrent_added_by_us") and item.get("torrent_info_hash"):
            await _qbit_remove(item["torrent_info_hash"], delete_files=False)


def _record_torrent_consent(session: dict, user_id: int, now=None) -> None:
    session["torrent_terms_accepted"] = True
    session["torrent_terms_by"] = int(user_id)
    session["torrent_terms_at"] = time.time() if now is None else float(now)
    session["torrent_terms_version"] = "2026-11"


def _record_adult_consent(session: dict, user_id: int, now=None) -> None:
    """Record explicit, per-preview adult-content terms approval for the owner user."""
    session["adult_confirmed"] = True
    session["adult_confirmed_by"] = int(user_id)
    session["adult_confirmed_at"] = time.time() if now is None else float(now)
    session["adult_terms_version"] = ADULT_TERMS_VERSION


def _clean_url(text: str) -> str:
    value = text or ""
    match = MAGNET_RE.search(value) or URL_RE.search(value)
    if not match:
        return ""
    return match.group(0).rstrip(".,!?)]}>")


def _parse_magnet(uri: str) -> dict | None:
    """Normalize a magnet to its BitTorrent v1 infohash; strip untrusted tracker URLs."""
    if not isinstance(uri, str) or not uri.lower().startswith("magnet:?"):
        return None
    values = parse_qs(urlsplit(uri).query, keep_blank_values=False)
    xt = next((value for value in values.get("xt", []) if value.lower().startswith("urn:btih:")), "")
    raw_hash = xt.rsplit(":", 1)[-1].strip()
    if re.fullmatch(r"[a-fA-F0-9]{40}", raw_hash, flags=re.ASCII):
        info_hash = raw_hash.lower()
    elif re.fullmatch(r"[A-Z2-7a-z]{32}", raw_hash, flags=re.ASCII):
        try:
            info_hash = base64.b32decode(raw_hash.upper()).hex()
        except (ValueError, base64.binascii.Error):
            return None
    else:
        return None
    display_name = (values.get("dn") or [""])[0][:180]
    safe_parts = [("xt", f"urn:btih:{info_hash}")]
    if display_name:
        safe_parts.append(("dn", display_name))
    normalized = urlunsplit(("magnet", "", "", urlencode(safe_parts), ""))
    return {"url": normalized, "hash": info_hash, "title": display_name or "Magnet torrent"}


@contextlib.asynccontextmanager
async def _qbit_api():
    base = str(getattr(config, "QBITTORRENT_URL", "") or "").strip().rstrip("/")
    username = str(getattr(config, "QBITTORRENT_USERNAME", "") or "")
    password = str(getattr(config, "QBITTORRENT_PASSWORD", "") or "")
    try:
        parsed = urlsplit(base)
        if (parsed.scheme not in {"http", "https"} or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment):
            raise ValueError
    except ValueError:
        raise LookupError("Torrent downloads need an operator-configured qBittorrent Web API (v5.1.4+).") from None
    if not username or not password:
        raise LookupError("qBittorrent is not configured. Ask the bot operator to set its Web API credentials.")
    api = base + "/api/v2"
    timeout = aiohttp.ClientTimeout(total=20, connect=8)
    session = aiohttp.ClientSession(timeout=timeout, cookie_jar=aiohttp.CookieJar(unsafe=True), trust_env=False)
    try:
        async with session.post(api + "/auth/login", data={"username": username, "password": password},
                                headers={"Referer": base + "/"}) as response:
            if response.status != 200 or (await response.text()).strip() != "Ok.":
                raise LookupError("Could not authenticate with the configured qBittorrent Web API.")
        async with session.get(api + "/app/version") as response:
            version = (await response.text()).strip().lstrip("vV") if response.status == 200 else ""
        match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
        if not match or tuple(map(int, match.groups())) < (5, 1, 4):
            raise LookupError("The configured torrent service must be qBittorrent 5.1.4 or newer.")
        yield session, api, version
    except aiohttp.ClientError:
        raise LookupError("The configured qBittorrent service is unavailable.") from None
    finally:
        await session.close()


async def _qbit_json(session, api: str, endpoint: str, *, params=None):
    async with session.get(api + endpoint, params=params) as response:
        if response.status != 200:
            raise LookupError("qBittorrent could not return torrent metadata.")
        try:
            data = await response.json(content_type=None)
        except (aiohttp.ContentTypeError, ValueError):
            raise LookupError("qBittorrent returned invalid torrent metadata.") from None
        return data


async def _qbit_post(session, api: str, endpoint: str, *, data):
    async with session.post(api + endpoint, data=data, headers={"Referer": api.rsplit("/api/v2", 1)[0] + "/"}) as response:
        if response.status != 200:
            raise LookupError("qBittorrent rejected the torrent action.")
        return (await response.text()).strip()


async def _qbit_remove(info_hash: str, *, delete_files=False):
    if not info_hash:
        return
    try:
        async with _qbit_api() as (session, api, _version):
            await _qbit_post(session, api, "/torrents/delete", data={
                "hashes": info_hash, "deleteFiles": "true" if delete_files else "false",
            })
    except Exception:
        log.info("Could not clean up qBittorrent task")


async def _qbit_inspect_magnet(session: dict, sid: str, status: Message) -> dict:
    configured_dir = str(getattr(config, "QBITTORRENT_DOWNLOAD_DIR", "") or "").strip()
    if not configured_dir or not os.path.isabs(configured_dir):
        raise LookupError("The operator must configure an absolute shared QBITTORRENT_DOWNLOAD_DIR for torrent transfers.")
    torrent_configured_dir = os.path.realpath(configured_dir)
    magnet = _parse_magnet(session.get("magnet") or "")
    if not magnet:
        raise LookupError("This magnet link does not contain a supported BitTorrent infohash.")
    info_hash = magnet["hash"]
    async with _qbit_api() as (api_session, api, version):
        # Avoid two simultaneous previews claiming and later deleting the same task.
        async with _QBITTORRENT_ADD_LOCK:
            existing = await _qbit_json(api_session, api, "/torrents/info", params={"hashes": info_hash})
            if isinstance(existing, list) and existing:
                raise LookupError("This torrent is already present in the configured qBittorrent service; it was left untouched.")
            add_result = await _qbit_post(api_session, api, "/torrents/add", data={
                "urls": magnet["url"],
                "paused": "false",
                "stopCondition": "MetadataReceived",
                "savepath": torrent_configured_dir,
                "autoTMM": "false",
                "tags": f"videl_{sid}",
            })
            if add_result.lower() == "fails.":
                raise LookupError("qBittorrent refused this magnet link.")
            session["torrent_added_by_us"] = True
        await rich.edit(status, Doc("🧲", "Reading torrent metadata", "No media files are being downloaded yet."))
        torrent_info = None
        torrent_files = []
        deadline = time.monotonic() + 90
        last_notice = 0.0
        while time.monotonic() < deadline:
            data = await _qbit_json(api_session, api, "/torrents/info", params={"hashes": info_hash})
            if isinstance(data, list) and data:
                torrent_info = data[0]
                if torrent_info.get("has_metadata"):
                    files = await _qbit_json(api_session, api, "/torrents/files", params={"hash": info_hash})
                    if isinstance(files, list) and files:
                        torrent_files = files
                        break
            if time.monotonic() - last_notice >= 15:
                last_notice = time.monotonic()
                await rich.edit(status, Doc("🧲", "Waiting for torrent metadata", "Checking the public DHT/peer metadata only; file data remains paused."))
            await asyncio.sleep(2)
        if not torrent_files:
            await _qbit_post(api_session, api, "/torrents/delete", data={"hashes": info_hash, "deleteFiles": "false"})
            session["torrent_added_by_us"] = False
            raise LookupError("qBittorrent could not retrieve the torrent metadata. Check the link and retry.")
        await _qbit_post(api_session, api, "/torrents/pause", data={"hashes": info_hash})
    if len(torrent_files) > 1000:
        await _qbit_remove(info_hash, delete_files=False)
        session["torrent_added_by_us"] = False
        raise LookupError("This torrent contains too many files to offer a safe selection.")
    safe_files = []
    for index, row in enumerate(torrent_files):
        raw_relative = str(row.get("name") or "").replace("\\", "/")
        normalized_relative = os.path.normpath(raw_relative)
        if (not raw_relative or os.path.isabs(raw_relative)
                or normalized_relative in {"", "."}
                or normalized_relative == ".."
                or normalized_relative.startswith(".." + os.sep)):
            await _qbit_remove(info_hash, delete_files=False)
            session["torrent_added_by_us"] = False
            raise LookupError("This torrent contains an unsafe file path and cannot be downloaded.")
        try:
            file_id = int(row.get("index", index))
            file_size = max(0, int(row.get("size") or 0))
        except (TypeError, ValueError):
            await _qbit_remove(info_hash, delete_files=False)
            session["torrent_added_by_us"] = False
            raise LookupError("qBittorrent returned an invalid file listing.") from None
        if file_id < 0:
            await _qbit_remove(info_hash, delete_files=False)
            session["torrent_added_by_us"] = False
            raise LookupError("qBittorrent returned an invalid file listing.")
        name = _safe_name(os.path.basename(normalized_relative) or f"file_{index + 1}", f"file_{index + 1}")
        safe_files.append({
            "id": file_id,
            "name": name,
            "relative_name": normalized_relative,
            "size": file_size,
        })
    title = str((torrent_info or {}).get("name") or magnet.get("title") or "Torrent")[:180]
    metadata = {
        **session,
        "url": magnet["url"],
        "title": title,
        "provider": f"qBittorrent {version}",
        "category": "BitTorrent",
        "size": sum(item["size"] for item in safe_files),
        "duration": "",
        "items": len(safe_files),
        "qualities": ["Choose torrent file"],
        "kind": "torrent",
        "torrent_info_hash": info_hash,
        "torrent_files": safe_files,
        "torrent_content_path": str((torrent_info or {}).get("content_path") or ""),
        "torrent_metadata_ready": True,
        "torrent_terms_accepted": True,
        "torrent_terms_by": session.get("user_id"),
        "torrent_terms_at": time.time(),
        "nsfw": _is_nsfw(magnet["url"], {
            "title": title,
            "tags": [item["name"] for item in safe_files],
        }),
    }
    return metadata


async def _qbit_download_file(session: dict, max_bytes: int, status: Message) -> str:
    info_hash = str(session.get("torrent_info_hash") or "")
    selected = session.get("torrent_selected_file")
    files = session.get("torrent_files") or []
    configured_root = str(getattr(config, "QBITTORRENT_DOWNLOAD_DIR", "") or "").strip()
    if not os.path.isabs(configured_root):
        raise LookupError("Torrent storage must be configured as an absolute shared directory.")
    root = os.path.realpath(configured_root)
    if (not info_hash or not isinstance(selected, dict) or not root
            or root == os.path.realpath(".")):
        raise LookupError("Torrent selection or shared qBittorrent storage is no longer available.")
    if selected.get("size") and selected["size"] > max_bytes:
        raise ValueError("This torrent file is larger than the selected size cap.")
    success = False
    result_path = ""
    try:
        async with _qbit_api() as (api_session, api, _version):
            all_ids = [str(item["id"]) for item in files if item["id"] != selected["id"]]
            for start in range(0, len(all_ids), 100):
                await _qbit_post(api_session, api, "/torrents/filePrio", data={
                    "hash": info_hash, "id": ",".join(all_ids[start:start + 100]), "priority": "0",
                })
            await _qbit_post(api_session, api, "/torrents/filePrio", data={
                "hash": info_hash, "id": str(selected["id"]), "priority": "1",
            })
            await _qbit_post(api_session, api, "/torrents/start", data={"hashes": info_hash})
            started = time.monotonic()
            while time.monotonic() - started < 3 * 60 * 60:
                file_rows = await _qbit_json(api_session, api, "/torrents/files", params={"hash": info_hash})
                row = next((item for item in file_rows if int(item.get("index", -1)) == selected["id"]), None)
                if row:
                    size = int(row.get("size") or selected.get("size") or 0)
                    progress = float(row.get("progress") or 0)
                    if size > max_bytes:
                        raise ValueError("The torrent file exceeds your selected size limit.")
                    downloaded = int(size * max(0.0, min(1.0, progress)))
                    try:
                        await status.edit_text(
                            f"🧲 <b>Downloading torrent file</b> · <code>{_display_bytes(downloaded)}</code> / <code>{_display_bytes(size or max_bytes)}</code>"
                        )
                    except Exception:
                        pass
                    if progress >= 0.999:
                        break
                await asyncio.sleep(3)
            else:
                raise TimeoutError("The qBittorrent download exceeded the 3-hour safety limit.")
            torrent_rows = await _qbit_json(api_session, api, "/torrents/info", params={"hashes": info_hash})
            torrent = torrent_rows[0] if isinstance(torrent_rows, list) and torrent_rows else {}
            content_path = str(torrent.get("content_path") or session.get("torrent_content_path") or "")
            if not content_path:
                raise RuntimeError("qBittorrent did not report the downloaded content path.")
            content_root = os.path.realpath(content_path)
            candidate = content_root if len(files) == 1 else os.path.join(content_root, selected["relative_name"])
            result_path = os.path.realpath(candidate)
            try:
                inside_shared_root = os.path.commonpath([root, result_path]) == root
                inside_torrent_root = os.path.commonpath([content_root, result_path]) == content_root
            except ValueError:
                inside_shared_root = inside_torrent_root = False
            if not inside_shared_root or not inside_torrent_root:
                raise RuntimeError("The qBittorrent output path is outside the configured torrent folder.")
            await _qbit_post(api_session, api, "/torrents/pause", data={"hashes": info_hash})
            await _qbit_post(api_session, api, "/torrents/delete", data={"hashes": info_hash, "deleteFiles": "false"})
            success = True
        if not os.path.isfile(result_path):
            raise RuntimeError("The selected torrent file is not visible in the configured shared folder.")
        if os.path.getsize(result_path) > max_bytes:
            try:
                os.remove(result_path)
            except OSError:
                pass
            raise ValueError("The downloaded torrent file exceeded your selected size cap.")
        return result_path
    finally:
        if not success:
            await _qbit_remove(info_hash, delete_files=True)


def _parse_telegram_message_link(url: str) -> tuple[str | int, int, bool] | None:
    """Parse supported t.me message links. Private links require member verification."""
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    if host not in TELEGRAM_HOSTS or parsed.scheme.lower() != "https":
        return None
    parts = [part for part in parsed.path.split("/") if part]
    try:
        if len(parts) == 3 and parts[0] == "c" and parts[1].isdigit() and parts[2].isdigit():
            internal_id, message_id = int(parts[1]), int(parts[2])
            if 0 < internal_id < 2**62 and 0 < message_id < 2**31:
                return -int(f"100{internal_id}"), message_id, True
        if len(parts) == 2 and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", parts[0], flags=re.ASCII) and parts[1].isdigit():
            message_id = int(parts[1])
            if 0 < message_id < 2**31:
                return "@" + parts[0], message_id, False
    except (ValueError, OverflowError):
        return None
    return None


def _gallery_extractor(url: str):
    """Return a built-in gallery-dl extractor for a URL, without enabling user configs."""
    try:
        from gallery_dl import extractor
        return extractor.find(url)
    except Exception:
        return None


def _streamlink_plugin(url: str):
    """Return a built-in Streamlink plugin for any supported public URL."""
    try:
        from streamlink import Streamlink
        return Streamlink().resolve_url(url)
    except Exception:
        return None


def _is_direct_media_url(url: str) -> bool:
    path = urlsplit(url).path.lower()
    return os.path.splitext(path)[1] in DIRECT_MEDIA_EXTS


def _gallery_probe_sync(url: str):
    """Use gallery-dl's supported public extractors for a small metadata-only preview."""
    from gallery_dl import extractor

    extractor_obj = extractor.find(url)
    if extractor_obj is None:
        raise LookupError("This public gallery link is not supported by gallery-dl.")
    category = str(getattr(extractor_obj, "category", "gallery"))
    process = subprocess.run(
        [
            "gallery-dl", "--quiet", "--simulate", "--dump-json", "--config-ignore",
            "--no-input", "--no-mtime", "--http-timeout", "15", "--retries", "1",
            "--range", f"1-{MAX_GALLERY_ITEMS}", url,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=25,
        check=False,
    )
    if process.returncode != 0:
        raise LookupError("The gallery extractor could not read this public page.")
    if len(process.stdout) > MAX_METADATA_BYTES:
        raise LookupError("The gallery returned too much metadata for a safe preview.")
    records = []
    for line in process.stdout.decode("utf-8", "replace").splitlines():
        try:
            row = json.loads(line)
        except (TypeError, ValueError):
            continue
        if isinstance(row, dict):
            records.append(row)
        if len(records) >= MAX_GALLERY_ITEMS:
            break
    if not records:
        raise LookupError("No public media items were found on this page.")
    first = records[0]
    title = str(first.get("title") or first.get("filename") or category.title())[:180]
    metadata = {
        "category": category,
        "title": title,
        "tags": first.get("tags") or [],
        "rating": first.get("rating") or first.get("content_rating") or "",
        "items": len(records),
        "size": sum(int(row.get("file_size") or row.get("size") or 0) for row in records),
    }
    return metadata


def _streamlink_probe_sync(url: str):
    from streamlink import Streamlink

    session = Streamlink()
    session.set_option("http-timeout", 15.0)
    final_url, plugin_class, plugin_module = session.resolve_url(url)
    plugin = plugin_class(session, final_url)
    streams = plugin.streams()
    names = [str(name) for name in streams if str(name).lower() not in {"worst", "worst-unfiltered"}]
    if not names:
        raise LookupError("No playable public stream qualities were found.")
    names.sort(key=lambda value: (value.lower() != "best", value.lower() == "audio_only", value.lower()))
    title = ""
    try:
        title = str(plugin.get_title() or "")
    except Exception:
        pass
    return {
        "title": title[:180] or str(plugin_module).replace("streamlink.plugins.", "").title(),
        "streams": names[:5],
        "plugin": str(plugin_module).split(".")[-1],
    }


def _yt_dlp_probe_sync(url: str):
    """Read public extractor metadata/formats without downloading or using credentials."""
    from yt_dlp import YoutubeDL

    options = {
        "quiet": True,
        "no_warnings": True,
        "no_color": True,
        "noplaylist": True,
        "skip_download": True,
        "no_cache_dir": True,
        "nocheckcertificate": False,
        "socket_timeout": 20,
        "retries": 1,
        "fragment_retries": 1,
        "ignoreerrors": False,
        "logger": logging.getLogger("videl.plugins.media_downloader.ytdlp"),
    }
    with YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    if not isinstance(info, dict):
        raise LookupError("This link did not return public media metadata.")
    formats = []
    for item in info.get("formats") or []:
        if not isinstance(item, dict) or not item.get("url") or item.get("has_drm"):
            continue
        protocol = str(item.get("protocol") or "").lower()
        if protocol and not any(part in protocol for part in ("http", "m3u8", "dash")):
            continue
        fmt_id = str(item.get("format_id") or "")
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", fmt_id, flags=re.ASCII):
            continue
        vcodec = str(item.get("vcodec") or "none")
        acodec = str(item.get("acodec") or "none")
        if vcodec == "none" and acodec == "none":
            continue
        height = int(item.get("height") or 0)
        note = str(item.get("format_note") or "").strip()
        label = f"{height}p" if height else (note[:20] or str(item.get("ext") or "Media"))
        selector = fmt_id + ("+bestaudio" if vcodec != "none" and acodec == "none" else "")
        formats.append({
            "id": fmt_id,
            "selector": selector,
            "label": label,
            "height": height,
            "bitrate": float(item.get("tbr") or item.get("abr") or 0),
            "size": int(item.get("filesize") or item.get("filesize_approx") or 0),
        })
    if not formats:
        raise LookupError("No downloadable public formats were found (DRM-protected media is not supported).")
    formats.sort(key=lambda row: (row["height"], row["bitrate"]), reverse=True)
    unique = []
    seen_labels = set()
    for row in formats:
        key = (row["label"], row["height"])
        if key in seen_labels:
            continue
        unique.append(row)
        seen_labels.add(key)
        if len(unique) == 6:
            break
    title = str(info.get("title") or info.get("id") or "Public media")[:180]
    duration = info.get("duration")
    duration_label = f"{int(duration // 60)}:{int(duration % 60):02d}" if isinstance(duration, (int, float)) and duration >= 0 else ""
    return {
        "title": title,
        "provider": str(info.get("extractor_key") or info.get("extractor") or "yt-dlp")[:80],
        "formats": unique,
        "size": next((row["size"] for row in unique if row["size"]), 0),
        "duration": duration_label,
        "age_limit": info.get("age_limit"),
        "age_restricted": info.get("age_restricted"),
        "categories": info.get("categories") or [],
        "tags": info.get("tags") or [],
        "description": str(info.get("description") or "")[:1000],
    }


async def _is_premium(uid: int) -> bool:
    if not uid:
        return False
    try:
        from core.plans import is_encoder_pro
        return bool(await is_encoder_pro(uid))
    except Exception:
        # Fail closed for adult content and higher size caps if Premium can't be checked.
        return False


def _size_cap_gb(uid_premium: bool) -> float:
    key = "LEECH_PRO_GB" if uid_premium else "LEECH_FREE_GB"
    try:
        return max(0.1, min(100.0, float(getattr(config, key, 8 if uid_premium else 2))))
    except (TypeError, ValueError):
        return 8.0 if uid_premium else 2.0


def _size_choices(max_gb: float) -> list[float]:
    candidates = [0.5, 1.0, 2.0, 5.0, 8.0, max_gb]
    values = sorted({min(max_gb, value) for value in candidates if value > 0})
    if len(values) > 5:
        values = values[:4] + [max_gb]
    return values


def _display_bytes(size: int) -> str:
    if not size:
        return "Unknown"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.1f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return "Unknown"


def _quality_markup(sid: str, session: dict) -> InlineKeyboardMarkup:
    rows = []
    qualities = session.get("qualities") or ["original"]
    for start in range(0, len(qualities), 2):
        row = []
        for index in range(start, min(start + 2, len(qualities))):
            name = qualities[index]
            label = "Original" if name == "original" else name[:24]
            row.append(Btn(f"🎞 {label}", callback_data=f"md:quality:{sid}:{index}"))
        rows.append(row)
    return InlineKeyboardMarkup(rows)


def _premium_button(sid: str):
    username = str(getattr(config, "MAIN_BOT_USERNAME", "") or "").strip().lstrip("@")
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", username, flags=re.ASCII):
        return Btn("💎 Get Videl Premium", url=f"https://t.me/{username}?start=premium")
    return Btn("💎 Premium info", callback_data=f"md:premium:{sid}")


def _torrent_file_markup(sid: str, session: dict) -> InlineKeyboardMarkup:
    files = session.get("torrent_files") or []
    page = max(0, int(session.get("torrent_page", 0)))
    per_page = 12
    start = page * per_page
    rows = []
    for file in files[start:start + per_page]:
        label = f"📄 {file['name'][:32]} · {_display_bytes(file['size'])}"
        rows.append([Btn(label[:64], callback_data=f"md:file:{sid}:{file['id']}")])
    pages = max(1, (len(files) + per_page - 1) // per_page)
    if pages > 1:
        nav = []
        if page > 0:
            nav.append(Btn("⬅ Previous", callback_data=f"md:page:{sid}:{page - 1}"))
        if page + 1 < pages:
            nav.append(Btn("Next ➡", callback_data=f"md:page:{sid}:{page + 1}"))
        rows.append(nav)
    return InlineKeyboardMarkup(rows)


def _preview_buttons(sid: str, session: dict, premium: bool) -> InlineKeyboardMarkup | None:
    if session.get("nsfw") and not premium:
        return InlineKeyboardMarkup([[_premium_button(sid)]])
    if session.get("nsfw") and not session.get("adult_confirmed"):
        return InlineKeyboardMarkup([[Btn("✅ Accept terms · 18+", callback_data=f"md:adult:{sid}")]])
    if session.get("kind") == "torrent":
        if not session.get("torrent_metadata_ready"):
            return InlineKeyboardMarkup([[
                Btn("⚖️ I have rights · inspect", callback_data=f"md:torrent:{sid}")
            ]])
        return _torrent_file_markup(sid, session)
    return _quality_markup(sid, session)


def _preview_doc(session: dict, premium: bool) -> Doc:
    kind = session.get("kind", "media")
    doc = Doc("📥", session.get("title") or "Media link", "Metadata preview · no download started")
    rows = [
        ("🔎 Source", session.get("provider", "Public link")),
        ("📦 Type", session.get("category", kind).replace("_", " ").title()),
        ("💾 Size", _display_bytes(int(session.get("size") or 0))),
    ]
    if session.get("duration"):
        rows.append(("⏱ Duration", str(session["duration"])))
    if kind == "gallery":
        rows.append(("🖼 Items", f"Up to {session.get('items', 1)} · archive on download"))
    if kind == "torrent":
        rows.append(("🧲 Torrent files", str(session.get("items") or "Metadata not fetched")))
        rows.append(("🛠 Engine", session.get("provider", "qBittorrent 5.1.4+")))
        if session.get("torrent_info_hash"):
            rows.append(("🔑 Info hash", str(session["torrent_info_hash"])))
    rows.append(("🎚 Quality", ", ".join(
        "Original" if value == "original" else value for value in (session.get("qualities") or ["original"])
    )))
    if session.get("nsfw"):
        rows.append(("🔞 Content", "NSFW · Videl Premium required" if not premium else "NSFW · terms approval required"))
    else:
        rows.append(("📏 Size cap", f"Up to {_size_cap_gb(premium):g} GB for your plan"))
    doc.table(rows, header=("Metadata", "Details"))
    if kind == "torrent":
        if not session.get("torrent_terms_accepted"):
            doc.quote(rich.esc(
                "Torrent files can contain copyrighted, unsafe, or unlawful material. Continue only if you are legally entitled to access and download it. "
                "You accept responsibility for your selection and use. Videl does not verify torrent ownership or provide legal permission."
            ))
        if session.get("nsfw") and premium and not session.get("adult_confirmed"):
            doc.quote(rich.esc(
                "Before continuing, confirm you are 18+ and legally allowed to access this material. "
                "You accept responsibility for the download and use, and confirm you have any required rights or permission. "
                "Videl does not verify ownership or grant rights. Never download illegal, non-consensual, or exploitative content."
            ))
            doc.footer("Accept the 18+ terms, then confirm torrent rights before metadata is fetched.")
        elif session.get("nsfw") and not premium:
            doc.footer("This link is classified as adult. Upgrade to Videl Premium to continue.")
        elif not session.get("torrent_terms_accepted"):
            doc.footer("No torrent metadata is fetched until you approve these terms.")
        elif not session.get("torrent_metadata_ready"):
            doc.footer("Metadata lookup is ready; no media files are downloaded until you choose a file and size.")
        else:
            doc.footer("Choose one torrent file, then set its maximum download size.")
    elif session.get("nsfw") and not premium:
        doc.footer("This link is classified as adult. Upgrade to Videl Premium to continue.")
    elif session.get("nsfw"):
        doc.quote(rich.esc(
            "Before continuing, confirm you are 18+ and legally allowed to access this material. "
            "You accept responsibility for the download and use, and confirm you have any required rights or permission. "
            "Videl does not verify ownership or grant rights. Never download illegal, non-consensual, or exploitative content."
        ))
        if session.get("adult_confirmed"):
            doc.footer("Terms accepted for this preview · choose a quality to continue.")
        else:
            doc.footer("Review and accept the 18+ terms before choosing a quality.")
    else:
        doc.footer("Choose a quality first, then set the maximum download size.")
    return doc


async def _inspect_telegram_message(client, url: str, uid: int) -> dict:
    parsed = _parse_telegram_message_link(url)
    if not parsed:
        raise LookupError("That Telegram message link is not in a supported format.")
    chat_ref, message_id, is_private = parsed
    chat_id = chat_ref
    if is_private:
        # A bot being in a private channel must not grant other users access to its
        # contents. Require the requesting user to be a verified member as well.
        try:
            member = await client.get_chat_member(chat_ref, uid)
        except Exception:
            raise LookupError("I could not verify your membership in that private channel. Join it and try again, or send media you are allowed to share.") from None
        member_status = str(getattr(member, "status", "")).lower().split(".")[-1]
        if member_status not in {"member", "administrator", "creator", "owner"}:
            raise LookupError("You must be a member of that private channel to request its media.")
    try:
        source_message = await client.get_messages(chat_ref, message_id)
    except Exception:
        raise LookupError("I cannot access that Telegram post. The bot must be able to read the channel message.") from None
    if not source_message or getattr(source_message, "empty", False):
        raise LookupError("That Telegram post is unavailable or was deleted.")
    if (getattr(source_message, "has_protected_content", False)
            or getattr(getattr(source_message, "chat", None), "has_protected_content", False)):
        raise LookupError("This channel protects its media from saving; protected posts are not downloaded.")

    media_fields = ("document", "video", "animation", "audio", "voice", "video_note", "photo", "sticker")
    field_name = next((name for name in media_fields if getattr(source_message, name, None)), "")
    if not field_name:
        raise LookupError("That Telegram post does not contain downloadable media.")
    media_obj = getattr(source_message, field_name)
    fallback_ext = {"photo": ".jpg", "video": ".mp4", "animation": ".mp4", "voice": ".ogg",
                    "audio": ".mp3", "video_note": ".mp4", "sticker": ".webp"}.get(field_name, ".bin")
    filename = _safe_name(getattr(media_obj, "file_name", "") or f"telegram_{message_id}{fallback_ext}")
    size = int(getattr(media_obj, "file_size", 0) or 0)
    duration = getattr(media_obj, "duration", 0) or 0
    caption = str(getattr(source_message, "caption", "") or "")[:500]
    media_title = str(getattr(media_obj, "title", "") or getattr(media_obj, "file_name", "") or "")
    title = (media_title or (caption.splitlines()[0] if caption else "") or filename or f"Telegram {field_name}")[:180]
    host_label = "Private Telegram post" if is_private else "Public Telegram post"
    return {
        "url": url,
        "title": title,
        "provider": host_label,
        "category": f"telegram {field_name}",
        "size": size,
        "duration": str(duration) if duration else "",
        "qualities": ["original"],
        "kind": "telegram",
        "nsfw": _is_nsfw(url, {"title": title, "description": caption}),
        "filename": filename,
        "telegram_source_message": source_message,
        "telegram_chat_id": getattr(getattr(source_message, "chat", None), "id", chat_id),
        "telegram_message_id": message_id,
        "is_private_telegram": is_private,
    }


async def _inspect(url: str, uid: int) -> dict:
    try:
        safe_url = validate_url(url)
    except ValueError as exc:
        raise LookupError(str(exc)) from None
    host = _domain(safe_url)
    adult_source = _host_matches(host, KNOWN_ADULT_HOSTS)

    # Resolve any installed public stream extractor, not just a hand-maintained
    # host list. No browser cookies, account tokens, or local config are loaded.
    if not _is_direct_media_url(safe_url) and await asyncio.to_thread(_streamlink_plugin, safe_url) is not None:
        await providers.check_public_url(safe_url)
        data = await asyncio.wait_for(asyncio.to_thread(_streamlink_probe_sync, safe_url), timeout=30)
        meta = {
            "url": safe_url,
            "title": data["title"],
            "provider": f"Streamlink · {data['plugin']}",
            "category": "video stream",
            "size": 0,
            "duration": "Live / unknown",
            "qualities": data["streams"],
            "kind": "stream",
            "nsfw": _is_nsfw(safe_url, data),
        }
        return meta

    # Direct files and storage-provider links keep the existing redirect-by-redirect
    # SSRF guard and aria2/aiohttp transfer path.
    if _is_direct_media_url(safe_url) or not adult_source:
        try:
            manifest = await providers.inspect_source(safe_url, user_id=uid, timeout_sec=20)
        except Exception:
            manifest = None
        item = next((f for f in manifest.files if f.selected), None) if manifest else None
        if item:
            if item.category not in {"video", "audio", "image", "other"}:
                raise LookupError("This link is not a supported media file.")
            if str(item.content_type or "").lower().startswith(("text/html", "application/xhtml+xml")):
                item = None
        if item:
            meta = {
                "url": safe_url,
                "title": item.filename,
                "provider": manifest.provider.replace("_", " ").title(),
                "category": item.category,
                "size": int(item.size_bytes or 0),
                "duration": "",
                "qualities": ["original"],
                "kind": "direct",
                "nsfw": _is_nsfw(safe_url, {"title": item.filename}),
                "filename": item.filename,
            }
            return meta

    # Ask gallery-dl's own built-in extractor registry so newly-supported public
    # gallery/social sites work without extending a brittle domain allowlist.
    if await asyncio.to_thread(_gallery_extractor, safe_url) is not None:
        await providers.check_public_url(safe_url)
        data = await asyncio.wait_for(asyncio.to_thread(_gallery_probe_sync, safe_url), timeout=30)
        meta = {
            "url": safe_url,
            "title": data["title"],
            "provider": f"gallery-dl · {data['category']}",
            "category": "image gallery",
            "size": int(data["size"] or 0),
            "duration": "",
            "items": int(data["items"] or 1),
            "qualities": ["original"],
            "kind": "gallery",
            "nsfw": _is_nsfw(safe_url, data),
        }
        return meta

    # Broad public video/audio fallback for sites outside the stream and gallery
    # extractors. yt-dlp runs without cookies/config, and DRM formats are filtered.
    await providers.check_public_url(safe_url)
    try:
        data = await asyncio.wait_for(asyncio.to_thread(_yt_dlp_probe_sync, safe_url), timeout=75)
    except asyncio.TimeoutError:
        raise LookupError("Media metadata lookup timed out. Try again or use a direct file link.") from None
    meta_flags = {
        "age_limit": data.get("age_limit"),
        "age_restricted": data.get("age_restricted"),
        "categories": data.get("categories") or [],
        "tags": data.get("tags") or [],
        "title": data.get("title"),
        "description": data.get("description"),
    }
    formats = data["formats"]
    return {
        "url": safe_url,
        "title": data["title"],
        "provider": f"yt-dlp · {data['provider']}",
        "category": "public video / audio",
        "size": int(data.get("size") or 0),
        "duration": data.get("duration") or "",
        "qualities": [item["label"] for item in formats],
        "format_selectors": [item["selector"] for item in formats],
        "kind": "yt_dlp",
        "nsfw": _is_nsfw(safe_url, meta_flags),
    }


def _is_private_chat(message: Message) -> bool:
    chat_type = getattr(getattr(message, "chat", None), "type", None)
    # Pyrogram exposes ChatType as an enum; accept its string value too for
    # lightweight test doubles and alternate compatible message objects.
    return getattr(chat_type, "value", chat_type) == enums.ChatType.PRIVATE.value


def _preview_failure_message(url: str) -> str:
    if _host_matches(_domain(url), {"instagram.com"}):
        return (
            "Instagram couldn't expose public media for this link. Try a direct link to a public post or Reel. "
            "Private, login-required, or removed content isn't supported; access restrictions aren't bypassed."
        )
    return "❌ Could not inspect that media link. Check that it is public and try again."


async def _preview(client, message: Message, url: str):
    uid = message.from_user.id if message.from_user else 0
    if not uid:
        return await message.reply_text("Please open a private chat with me to preview media links.")
    if not _is_private_chat(message):
        return await message.reply_text("For privacy, send media links in my private chat.")
    try:
        status = await message.reply_text("🔎 <i>Checking this public media link…</i>")
        magnet = _parse_magnet(url)
        if magnet:
            sid = secrets.token_hex(5)
            session = {
                "url": magnet["url"], "magnet": magnet["url"], "title": magnet["title"],
                "provider": "qBittorrent 5.1.4+", "category": "BitTorrent", "size": 0,
                "duration": "", "items": 0, "qualities": ["Choose torrent file"],
                "kind": "torrent", "torrent_info_hash": magnet["hash"],
                "torrent_metadata_ready": False, "torrent_terms_accepted": False,
                "nsfw": _is_nsfw(magnet["url"], {"title": magnet["title"]}),
                "user_id": uid, "chat_id": message.chat.id, "source_message": message,
                "created": time.time(), "adult_confirmed": False,
            }
            await _prune_pending()
            _PENDING[sid] = session
            premium = await _is_premium(uid)
            return await rich.edit(status, _preview_doc(session, premium),
                                   reply_markup=_preview_buttons(sid, session, premium))
        try:
            safe_url = validate_url(url)
        except ValueError as exc:
            return await status.edit_text(f"ℹ️ {html.escape(str(exc), quote=False)}")
        telegram_link = _parse_telegram_message_link(safe_url)
        if telegram_link:
            meta = await _inspect_telegram_message(client, safe_url, uid)
            meta.update({
                "user_id": uid,
                "chat_id": message.chat.id,
                "source_message": message,
                "created": time.time(),
                "adult_confirmed": False,
            })
            sid = secrets.token_hex(5)
            await _prune_pending()
            _PENDING[sid] = meta
            premium = await _is_premium(uid)
            return await rich.edit(status, _preview_doc(meta, premium),
                                   reply_markup=_preview_buttons(sid, meta, premium))
        if _host_matches(_domain(safe_url), KNOWN_ADULT_HOSTS) and not await _is_premium(uid):
            sid = secrets.token_hex(5)
            stub = {
                "url": safe_url, "title": _domain(safe_url), "provider": "Adult media source",
                "category": "NSFW link", "size": 0, "duration": "", "qualities": ["original"],
                "kind": "direct", "nsfw": True, "user_id": uid, "chat_id": message.chat.id,
                "source_message": message, "created": time.time(), "adult_confirmed": False,
            }
            await _prune_pending()
            _PENDING[sid] = stub
            return await rich.edit(status, _preview_doc(stub, False),
                                   reply_markup=_preview_buttons(sid, stub, False))
        meta = await _inspect(safe_url, uid)
        meta.update({
            "user_id": uid,
            "chat_id": message.chat.id,
            "source_message": message,
            "created": time.time(),
            "adult_confirmed": False,
        })
        sid = secrets.token_hex(5)
        await _prune_pending()
        _PENDING[sid] = meta
        premium = await _is_premium(uid)
        if meta["nsfw"] and not premium:
            doc = _preview_doc(meta, premium)
            return await rich.edit(status, doc, reply_markup=_preview_buttons(sid, meta, premium))
        return await rich.edit(status, _preview_doc(meta, premium),
                               reply_markup=_preview_buttons(sid, meta, premium))
    except LookupError as exc:
        return await status.edit_text(f"ℹ️ {html.escape(str(exc), quote=False)}")
    except asyncio.TimeoutError:
        return await status.edit_text("⏱️ Metadata lookup timed out. Try a direct public file link.")
    except Exception as exc:
        log.info("media preview failed (%s)", type(exc).__name__)
        failure = _preview_failure_message(url)
        if "status" in locals():
            return await status.edit_text(failure)
        return await message.reply_text(failure)


@Client.on_message(filters.private & filters.incoming & filters.text & plugin_filter("media_downloader"))
async def media_autodetect(client: Client, message: Message):
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return
    url = _clean_url(text)
    if url:
        return await _preview(client, message, url)


@Client.on_message(filters.command(["media", "download"]) & plugin_filter("media_downloader"))
async def media_command(client: Client, message: Message):
    url = _clean_url(" ".join((message.command or [])[1:]))
    if not url and message.reply_to_message:
        url = _clean_url(message.reply_to_message.text or message.reply_to_message.caption or "")
    if not url:
        return await message.reply_text("Usage: <code>/download https://public.example/video.mp4</code> (or /media); you can also share a public media link in private chat.")
    return await _preview(client, message, url)


def _size_keyboard(sid: str, premium: bool) -> InlineKeyboardMarkup:
    cap = _size_cap_gb(premium)
    values = _size_choices(cap)
    rows = []
    for start in range(0, len(values), 3):
        rows.append([
            Btn(f"≤ {value:g} GB", callback_data=f"md:size:{sid}:{value:g}")
            for value in values[start:start + 3]
        ])
    if not premium:
        rows.append([Btn("💎 Premium · larger downloads", callback_data="buy_premium")])
    return InlineKeyboardMarkup(rows)


def _safe_name(value: str, fallback="media.bin") -> str:
    name = os.path.basename(str(value or "").replace("\\", "/")).strip().lstrip(".")
    name = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip(" ._")[:160]
    return name or fallback


async def _telegram_download(client, session: dict, workdir: str, max_bytes: int, status: Message) -> str:
    source_message = session.get("telegram_source_message")
    if not source_message or getattr(source_message, "has_protected_content", False):
        raise LookupError("The Telegram source is unavailable or protected.")
    filename = _safe_name(session.get("filename"), "telegram_media.bin")
    target = os.path.join(workdir, filename)
    last_edit = 0.0

    async def progress(current, total, *_args):
        nonlocal last_edit
        if current > max_bytes:
            raise ValueError("The Telegram media exceeded your selected size limit.")
        now = time.monotonic()
        if now - last_edit >= 5:
            last_edit = now
            try:
                await status.edit_text(
                    f"📥 <b>Downloading Telegram media</b> · <code>{_display_bytes(current)}</code> / <code>{_display_bytes(total or max_bytes)}</code>"
                )
            except Exception:
                pass

    result = await client.download_media(source_message, file_name=target, progress=progress)
    path = result if isinstance(result, str) else target
    if not os.path.isfile(path):
        raise RuntimeError("Telegram did not return a downloadable media file.")
    if os.path.getsize(path) > max_bytes:
        raise ValueError("The Telegram media exceeded your selected size limit.")
    return path


async def _gallery_download(url: str, workdir: str, max_bytes: int, key: int) -> str:
    os.makedirs(workdir, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        "gallery-dl", "--quiet", "--config-ignore", "--no-input", "--no-mtime",
        "--http-timeout", "20", "--retries", "1", "--range", f"1-{MAX_GALLERY_ITEMS}",
        "--filesize-max", str(max_bytes), "--directory", workdir, url,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    started = time.monotonic()
    try:
        while proc.returncode is None:
            try:
                from VideoEncoder.utils import jobs
                if jobs.is_cancelled(key):
                    proc.terminate()
                    await proc.wait()
                    raise RuntimeError("cancelled")
            except ImportError:
                pass
            total = 0
            count = 0
            for root, dirs, files in os.walk(workdir, followlinks=False):
                dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
                for name in files:
                    path = os.path.join(root, name)
                    if os.path.islink(path):
                        continue
                    try:
                        total += os.path.getsize(path)
                        count += 1
                    except OSError:
                        pass
            if count > MAX_GALLERY_ITEMS or total > max_bytes:
                proc.terminate()
                await proc.wait()
                raise ValueError("The gallery exceeds your selected size or item limit.")
            if time.monotonic() - started > 20 * 60:
                proc.terminate()
                await proc.wait()
                raise TimeoutError("Gallery download timed out.")
            try:
                await asyncio.wait_for(proc.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass
        if proc.returncode != 0:
            raise RuntimeError("gallery-dl could not download this public gallery.")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    items = []
    for root, dirs, files in os.walk(workdir, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in files:
            path = os.path.join(root, name)
            if os.path.islink(path) or os.path.realpath(path).startswith(os.path.realpath(workdir) + os.sep) is False:
                continue
            if os.path.isfile(path):
                items.append(path)
    if not items:
        raise RuntimeError("The gallery extractor returned no files.")
    archive = os.path.join(workdir, "media-gallery.zip")
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for path in items[:MAX_GALLERY_ITEMS]:
            zf.write(path, os.path.relpath(path, workdir))
    if os.path.getsize(archive) > max_bytes:
        os.remove(archive)
        raise ValueError("The gallery archive exceeds your selected size limit.")
    return archive


async def _yt_dlp_download(url: str, selector: str, workdir: str, max_bytes: int, status: Message) -> str:
    """Download one selected public format with bounded size/time and no account data."""
    if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,140}", selector, flags=re.ASCII):
        raise ValueError("Invalid format selection.")
    output_template = os.path.join(workdir, "media.%(ext)s")
    args = [
        sys.executable, "-m", "yt_dlp",
        "--no-config", "--no-cookies", "--no-cache-dir", "--no-playlist",
        "--no-warnings", "--no-progress", "--no-overwrites", "--no-continue",
        "--socket-timeout", "20", "--retries", "1", "--fragment-retries", "1",
        "--max-filesize", str(max_bytes), "--format", selector,
        "--merge-output-format", "mkv", "--output", output_template, url,
    ]
    proc = await asyncio.create_subprocess_exec(
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    started = time.monotonic()
    try:
        while proc.returncode is None:
            total = 0
            for root, dirs, files in os.walk(workdir, followlinks=False):
                dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
                for name in files:
                    path = os.path.join(root, name)
                    if os.path.islink(path):
                        continue
                    try:
                        total += os.path.getsize(path)
                    except OSError:
                        pass
            if total > max_bytes:
                proc.terminate()
                await proc.wait()
                raise ValueError("The selected format exceeded your size limit.")
            if time.monotonic() - started > 2 * 60 * 60:
                proc.terminate()
                await proc.wait()
                raise TimeoutError("Media download exceeded the 2-hour safety limit.")
            try:
                from VideoEncoder.utils import jobs
                if jobs.is_cancelled(status.id):
                    proc.terminate()
                    await proc.wait()
                    raise RuntimeError("Download cancelled.")
            except ImportError:
                pass
            try:
                await asyncio.wait_for(proc.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass
            if proc.returncode is None:
                try:
                    await status.edit_text(
                        f"📥 <b>Downloading</b> · <code>{_display_bytes(total)}</code> / <code>{_display_bytes(max_bytes)}</code>"
                    )
                except Exception:
                    pass
        if proc.returncode != 0:
            raise RuntimeError("The selected public format could not be downloaded. It may be unavailable or protected.")
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    files = []
    for root, dirs, names in os.walk(workdir, followlinks=False):
        dirs[:] = [d for d in dirs if not os.path.islink(os.path.join(root, d))]
        for name in names:
            path = os.path.join(root, name)
            if os.path.islink(path) or name.endswith((".part", ".ytdl", ".aria2")):
                continue
            if os.path.isfile(path):
                files.append(path)
    if not files:
        raise RuntimeError("The extractor returned no downloadable file.")
    path = max(files, key=os.path.getsize)
    if os.path.getsize(path) > max_bytes:
        raise ValueError("The completed media exceeded your size limit.")
    return path


def _streamlink_download_sync(url: str, quality: str, path: str, max_bytes: int, stop: threading.Event):
    from streamlink import Streamlink

    session = Streamlink()
    session.set_option("http-timeout", 20.0)
    final_url, plugin_class, _ = session.resolve_url(url)
    plugin = plugin_class(session, final_url)
    streams = plugin.streams()
    stream = streams.get(quality)
    if stream is None:
        raise LookupError("That stream quality is no longer available. Preview the link again.")
    reader = stream.open()
    written = 0
    try:
        with open(path, "wb") as output:
            while not stop.is_set():
                chunk = reader.read(64 * 1024)
                if not chunk:
                    break
                written += len(chunk)
                if written > max_bytes:
                    raise ValueError("The stream reached your selected size limit.")
                output.write(chunk)
    finally:
        try:
            reader.close()
        except Exception:
            pass
    if stop.is_set():
        raise RuntimeError("Download cancelled.")
    if not written:
        raise RuntimeError("The stream returned no media data.")
    return written


async def _streamlink_download(url: str, quality: str, path: str, max_bytes: int, status: Message):
    stop = threading.Event()
    worker = asyncio.create_task(asyncio.to_thread(
        _streamlink_download_sync, url, quality, path, max_bytes, stop
    ))
    started = time.monotonic()
    try:
        while not worker.done():
            if time.monotonic() - started > 2 * 60 * 60:
                stop.set()
                raise TimeoutError("Stream capture exceeded the 2-hour safety limit.")
            try:
                from VideoEncoder.utils import jobs
                if jobs.is_cancelled(status.id):
                    stop.set()
                    raise RuntimeError("Download cancelled.")
            except ImportError:
                pass
            size = os.path.getsize(path) if os.path.exists(path) else 0
            if size > max_bytes:
                stop.set()
                raise ValueError("The stream reached your selected size limit.")
            try:
                await asyncio.wait_for(asyncio.shield(worker), timeout=5)
            except asyncio.TimeoutError:
                pass
            if not worker.done():
                try:
                    await status.edit_text(f"📥 <b>Recording stream</b> · <code>{_display_bytes(size)}</code> / <code>{_display_bytes(max_bytes)}</code>")
                except Exception:
                    pass
        return await worker
    except Exception:
        stop.set()
        await asyncio.gather(worker, return_exceptions=True)
        raise


@Client.on_callback_query(filters.regex(r"^md:(adult|premium|quality|size|download|torrent|file|page):[a-f0-9]{10}(?::[\w. -]{1,32})?$"))
async def media_callback(client: Client, query: CallbackQuery):
    if not plugin_enabled("media_downloader"):
        return await query.answer("Media downloader is disabled.", show_alert=True)
    data = (query.data or "").split(":")
    action, sid = data[1], data[2]
    session = _PENDING.get(sid)
    if not session or time.time() - session.get("created", 0) > SESSION_TTL:
        expired = _PENDING.pop(sid, None) or {}
        if expired.get("torrent_added_by_us"):
            await _qbit_remove(expired.get("torrent_info_hash"), delete_files=False)
        return await query.answer("This media preview expired. Share the link again.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if uid != session.get("user_id") or not query.message or query.message.chat.id != session.get("chat_id"):
        return await query.answer("This media menu belongs to another user.", show_alert=True)

    if action == "premium":
        return await query.answer(
            "NSFW downloads need Videl Premium. Open the main bot and choose Premium from its menu.",
            show_alert=True,
        )

    if action == "adult":
        if not await _is_premium(uid):
            return await query.answer("NSFW downloads require Videl Premium.", show_alert=True)
        _record_adult_consent(session, uid)
        await query.answer("Terms accepted for this preview")
        return await rich.edit(query.message, _preview_doc(session, True),
                               reply_markup=_preview_buttons(sid, session, True))

    if action == "torrent":
        if session.get("kind") != "torrent" or session.get("torrent_metadata_ready"):
            return await query.answer("This torrent preview is no longer available.", show_alert=True)
        _record_torrent_consent(session, uid)
        await query.answer("Loading torrent metadata…")
        try:
            updated = await _qbit_inspect_magnet(session, sid, query.message)
        except LookupError as exc:
            if session.get("torrent_added_by_us"):
                await _qbit_remove(session.get("torrent_info_hash"), delete_files=False)
                session["torrent_added_by_us"] = False
            return await rich.edit(query.message, Doc("⚠️", "Torrent setup needed", str(exc)))
        except Exception as exc:
            if session.get("torrent_added_by_us"):
                await _qbit_remove(session.get("torrent_info_hash"), delete_files=False)
                session["torrent_added_by_us"] = False
            log.info("qBittorrent metadata lookup failed (%s)", type(exc).__name__)
            return await rich.edit(query.message, Doc(
                "⚠️", "Torrent metadata unavailable",
                "Could not read torrent metadata from the configured qBittorrent service. Check the service configuration and try again."
            ))
        session.update(updated)
        session["created"] = time.time()
        premium = await _is_premium(uid)
        return await rich.edit(query.message, _preview_doc(session, premium),
                               reply_markup=_preview_buttons(sid, session, premium))

    if session.get("nsfw"):
        if not await _is_premium(uid):
            return await query.answer("NSFW downloads require Videl Premium.", show_alert=True)
        if (not session.get("adult_confirmed")
                or session.get("adult_confirmed_by") != uid
                or session.get("adult_terms_version") != ADULT_TERMS_VERSION):
            return await query.answer("Review and accept the 18+ terms first.", show_alert=True)

    if action == "page":
        if session.get("kind") != "torrent" or len(data) != 4 or not data[3].isdigit():
            return await query.answer("Invalid torrent file page.", show_alert=True)
        page = int(data[3])
        page_count = max(1, (len(session.get("torrent_files") or []) + 11) // 12)
        if page < 0 or page >= page_count:
            return await query.answer("That file page is unavailable.", show_alert=True)
        session["torrent_page"] = page
        premium = await _is_premium(uid)
        await query.answer(f"Files {page * 12 + 1}–{min((page + 1) * 12, len(session.get('torrent_files') or []))}")
        return await rich.edit(query.message, _preview_doc(session, premium),
                               reply_markup=_preview_buttons(sid, session, premium))

    if action == "file":
        if session.get("kind") != "torrent" or len(data) != 4 or not data[3].isdigit():
            return await query.answer("Invalid torrent file selection.", show_alert=True)
        file_id = int(data[3])
        selected = next((row for row in session.get("torrent_files", []) if row.get("id") == file_id), None)
        if not selected:
            return await query.answer("That torrent file is no longer available.", show_alert=True)
        premium = await _is_premium(uid)
        if selected.get("size") and selected["size"] > int(_size_cap_gb(premium) * 1024**3):
            return await query.answer("That file exceeds your plan size cap.", show_alert=True)
        session["torrent_selected_file"] = selected
        session["quality"] = selected["name"]
        session["size"] = selected["size"]
        await query.answer("Torrent file selected")
        doc = Doc("📏", "Choose a size limit", selected["name"])
        doc.table([("Torrent", session.get("title", "Torrent")),
                   ("File size", _display_bytes(int(selected.get("size") or 0))),
                   ("Plan cap", f"{_size_cap_gb(premium):g} GB")], header=("Selection", "Details"))
        return await rich.edit(query.message, doc, reply_markup=_size_keyboard(sid, premium))

    if action == "quality":
        if len(data) != 4 or not data[3].isdigit():
            return await query.answer("Invalid quality selection.", show_alert=True)
        index = int(data[3])
        qualities = session.get("qualities") or ["original"]
        if index < 0 or index >= len(qualities):
            return await query.answer("That quality is no longer available.", show_alert=True)
        session["quality"] = qualities[index]
        selectors = session.get("format_selectors") or []
        if selectors:
            if index >= len(selectors):
                return await query.answer("That format is no longer available.", show_alert=True)
            session["format_selector"] = selectors[index]
        premium = await _is_premium(uid)
        await query.answer(f"Quality: {session['quality']}")
        doc = Doc("📏", "Choose a size limit", f"Quality: {session['quality']}")
        doc.table([("File", session.get("title", "Media")),
                   ("Plan cap", f"{_size_cap_gb(premium):g} GB"),
                   ("Known size", _display_bytes(int(session.get("size") or 0)))], header=("Limit", "Details"))
        return await rich.edit(query.message, doc, reply_markup=_size_keyboard(sid, premium))

    if action == "size":
        if len(data) != 4:
            return await query.answer("Invalid size selection.", show_alert=True)
        try:
            size_gb = float(data[3])
        except ValueError:
            return await query.answer("Invalid size selection.", show_alert=True)
        if not 0.1 <= size_gb <= 100:
            return await query.answer("Invalid size selection.", show_alert=True)
        premium = await _is_premium(uid)
        cap_gb = _size_cap_gb(premium)
        if size_gb > cap_gb:
            return await query.answer("That size limit requires Premium.", show_alert=True)
        if not session.get("quality"):
            return await query.answer("Choose a quality first.", show_alert=True)
        if session.get("size") and session["size"] > int(size_gb * 1024**3):
            return await query.answer("This file exceeds the selected cap.", show_alert=True)
        session["size_cap"] = size_gb
        await query.answer(f"Limit: {size_gb:g} GB")
        doc = Doc("✅", "Ready to download", session.get("title") or "Media")
        doc.table([("🎞 Quality", "Original" if session["quality"] == "original" else session["quality"]),
                   ("📏 Max size", f"{size_gb:g} GB"),
                   ("🔞 Adult content", "18+ confirmed" if session.get("nsfw") else "No adult flag detected")],
                  header=("Selection", "Value"))
        return await rich.edit(query.message, doc, reply_markup=InlineKeyboardMarkup([[
            Btn("⬇️ Download now", callback_data=f"md:download:{sid}"),
        ]]))

    if action != "download":
        return await query.answer("Unknown media action.", show_alert=True)
    if not session.get("quality") or not session.get("size_cap"):
        return await query.answer("Choose quality and maximum size first.", show_alert=True)

    url = session["url"]
    cap_bytes = int(float(session["size_cap"]) * 1024**3)
    if session.get("size") and session["size"] > cap_bytes:
        return await query.answer("The file is larger than your chosen cap.", show_alert=True)
    original_message = session.get("source_message")
    if original_message is None:
        return await query.answer("The source message is no longer available. Share the link again.", show_alert=True)
    _PENDING.pop(sid, None)
    await query.answer("Download queued")
    status = await original_message.reply_text("📥 <i>Starting secure media download…</i>")
    root = os.path.abspath(getattr(config, "DOWNLOAD_DIR", "downloads"))
    os.makedirs(root, exist_ok=True)
    workdir = tempfile.mkdtemp(prefix=f"media_{uid}_", dir=root)
    path = None
    try:
        quality = session["quality"]
        if session["kind"] == "direct":
            from VideoEncoder.utils import leech
            path = await leech.download(url, workdir, name=session.get("filename"), key=status.id,
                                        msg=status, max_bytes=cap_bytes, engine="auto")
        elif session["kind"] == "stream":
            path = os.path.join(workdir, _safe_name(session.get("title"), "stream.ts"))
            await _streamlink_download(url, quality, path, cap_bytes, status)
        elif session["kind"] == "gallery":
            path = await _gallery_download(url, workdir, cap_bytes, status.id)
        elif session["kind"] == "telegram":
            path = await _telegram_download(client, session, workdir, cap_bytes, status)
        elif session["kind"] == "torrent":
            if (not session.get("torrent_terms_accepted")
                    or session.get("torrent_terms_by") != uid
                    or not session.get("torrent_selected_file")):
                raise LookupError("Accept the torrent terms and select a file before downloading.")
            path = await _qbit_download_file(session, cap_bytes, status)
        elif session["kind"] == "yt_dlp":
            selector = session.get("format_selector")
            if not selector:
                raise RuntimeError("Choose a quality again before downloading.")
            path = await _yt_dlp_download(url, selector, workdir, cap_bytes, status)
        else:
            raise RuntimeError("Unknown media source type.")

        if not path or not os.path.isfile(path):
            raise RuntimeError("No media file was produced.")
        if os.path.getsize(path) > cap_bytes:
            raise ValueError("The downloaded file exceeded your selected size cap.")
        await status.edit_text("📤 <i>Download complete · uploading to Telegram…</i>")
        from VideoEncoder.utils.uploads.telegram import upload_to_tg
        await upload_to_tg(path, original_message, status,
                           as_doc=True if session["kind"] == "gallery" else None)
        try:
            await status.delete()
        except Exception:
            pass
    except Exception as exc:
        log.info("media download failed (%s)", type(exc).__name__)
        try:
            await status.edit_text(f"❌ {html.escape(str(exc)[:240], quote=False)}")
        except Exception:
            pass
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
        if session.get("kind") == "torrent" and path and os.path.isfile(path):
            try:
                os.remove(path)
            except OSError:
                pass


__module__ = "Media Downloader"
__help__ = """**Media Downloader**

Share a media link in private chat for automatic metadata preview, or use `/download <link>` (`/media` is an alias). Then choose a format/file and a maximum size in GB. Direct links use SSRF-guarded HTTP and aria2c when installed; public video/audio pages use yt-dlp, live streams use Streamlink, galleries use gallery-dl, and magnet links use an operator-configured qBittorrent 5.1.4+ Web API. Set QBITTORRENT_URL, QBITTORRENT_USERNAME, QBITTORRENT_PASSWORD, and a shared absolute QBITTORRENT_DOWNLOAD_DIR. qBittorrent stops after metadata, downloads only the selected file, and is removed after transfer (no seeding). Telegram post links work only when the bot can access them and, for private posts, your membership is verified; protected media is refused. No cookies, logins, paywalls, or DRM bypass. NSFW-tagged content requires Videl Premium, the user’s confirmation that they are 18+, and explicit acceptance of the terms shown on that preview card."""
