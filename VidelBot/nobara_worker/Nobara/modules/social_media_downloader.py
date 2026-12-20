"""Public social-media downloader for manager clones.

The /ytdl flow is metadata-first: users choose a public format and a size cap
before any media payload is fetched. It deliberately uses no browser cookies,
local yt-dlp configuration, or login credentials, and refuses age-restricted
content rather than trying to get around access controls.
"""
from __future__ import annotations

import asyncio
import html
import ipaddress
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from pyrogram import Client, filters
from pyrogram.enums import ParseMode
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from Nobara import app
from Nobara.decorator.errors import error
from Nobara.decorator.save import save
from config import config

log = logging.getLogger("Nobara.social_media_downloader")
MAX_PENDING = 150
SESSION_TTL = 15 * 60
MAX_METADATA_BYTES = 4 * 1024 * 1024
DOWNLOAD_TIMEOUT = 2 * 60 * 60
URL_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
NSFW_RE = re.compile(r"\b(?:nsfw|adult|explicit|porn|hentai|xxx|r18|erotic)\b|18\+", re.I)
ADULT_HOSTS = {"xvideos.com", "xnxx.com", "pornhub.com", "redtube.com", "rule34.xxx", "e621.net"}
_VIDEO_EXTS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v", ".ts"}
_PENDING: dict[str, dict] = {}
_SIZE_CHOICES = ((0.5, 512 * 1024**2), (1.0, 1024**3), (2.0, 2 * 1024**3))


def _clean_url(text: str) -> str:
    match = URL_RE.search(text or "")
    return match.group(0).rstrip(".,!?)]}>") if match else ""


def _safe_public_url(raw: str) -> str:
    """Reject malformed, credential-bearing, and non-public initial URLs."""
    try:
        parsed = urlsplit(raw)
        host = parsed.hostname
        if (parsed.scheme.lower() not in {"http", "https"} or not host
                or parsed.username is not None or parsed.password is not None
                or "@" in parsed.netloc):
            raise ValueError
        _ = parsed.port
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            if host.replace(".", "").isdigit() or ":" in host:
                raise ValueError
        else:
            if not address.is_global or address.is_multicast:
                raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Send a valid public http:// or https:// link.") from None
    return raw


async def _check_public_url(raw: str) -> str:
    """Resolve the original host and reject mixed/private DNS answers."""
    url = _safe_public_url(raw)
    host = urlsplit(url).hostname
    try:
        ipaddress.ip_address(host)
    except ValueError:
        try:
            parsed = urlsplit(url)
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            records = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            raise ValueError("Could not resolve that public media host.") from None
        addresses = {record[4][0] for record in records}
        if not addresses or any(not ipaddress.ip_address(addr.split("%", 1)[0]).is_global
                                for addr in addresses):
            raise ValueError("Media links to private or local network addresses are blocked.")
    return url


def _is_adult(info: dict, url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower().rstrip(".")
    if any(host == domain or host.endswith("." + domain) for domain in ADULT_HOSTS):
        return True
    try:
        if int(info.get("age_limit") or 0) >= 18:
            return True
    except (TypeError, ValueError):
        pass
    if info.get("age_restricted") is True or info.get("is_adult") is True:
        return True
    text = " ".join(str(info.get(key) or "") for key in ("title", "description", "categories"))
    return bool(NSFW_RE.search(text))


def _format_choices(info: dict) -> list[dict]:
    formats = info.get("formats") or []
    heights = set()
    for row in formats:
        if (not isinstance(row, dict) or row.get("vcodec") in (None, "none")
                or row.get("has_drm") or row.get("is_drm")):
            continue
        try:
            height = int(row.get("height") or 0)
        except (TypeError, ValueError):
            continue
        if 0 < height <= 16384:
            heights.add(height)
    heights = sorted(heights)
    choices = []
    for bound in (360, 480, 720, 1080, 1440, 2160):
        available = [height for height in heights if height <= bound]
        if available:
            actual = max(available)
            if actual not in {item["height"] for item in choices}:
                choices.append({
                    "label": f"Up to {actual}p",
                    "selector": (
                        f"bestvideo*[height<={actual}][has_drm!=true]+bestaudio[has_drm!=true]/"
                        f"best[height<={actual}][has_drm!=true]"
                    ),
                    "height": actual,
                })
    choices.reverse()
    if heights:
        max_height = max(heights)
        choices.insert(0, {
            "label": f"Best · up to {max_height}p",
            "selector": "bestvideo*[has_drm!=true]+bestaudio[has_drm!=true]/best[has_drm!=true]",
            "height": max_height,
        })
    else:
        choices = [{"label": "Best available", "selector": "bestaudio/best", "height": 0}]
    # Deduplicate selectors while keeping the best choice first.
    output, seen = [], set()
    for choice in choices:
        if choice["selector"] not in seen:
            seen.add(choice["selector"])
            output.append(choice)
    return output[:7]


def _probe_command(url: str) -> list[str]:
    return [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cookies", "--no-cache-dir",
        "--no-playlist", "--no-warnings", "--skip-download", "--dump-single-json",
        "--socket-timeout", "15", "--retries", "1", url,
    ]


async def _probe(url: str) -> dict:
    proc = await asyncio.create_subprocess_exec(
        *_probe_command(url), stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=60)
    except asyncio.TimeoutError:
        proc.kill()
        await proc.wait()
        raise TimeoutError("Media metadata lookup timed out. Try again later.") from None
    if proc.returncode != 0 or not stdout:
        raise LookupError("Could not inspect that public media link. It may be unavailable or protected.")
    if len(stdout) > MAX_METADATA_BYTES:
        raise LookupError("The media metadata response is too large to safely preview.")
    try:
        info = json.loads(stdout)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise LookupError("The media source returned invalid metadata.") from None
    if not isinstance(info, dict) or info.get("_type") == "playlist":
        raise LookupError("Playlists are not supported by this downloader. Send one public media link.")
    return info


def _display_size(size: int) -> str:
    value = max(0, int(size or 0))
    if value >= 1024**3:
        return f"{value / 1024**3:.1f} GB"
    if value >= 1024**2:
        return f"{value / 1024**2:.1f} MB"
    return f"{value / 1024:.0f} KB" if value else "Unknown"


def _metadata_size(info: dict) -> int:
    values = []
    for row in info.get("formats") or []:
        if not isinstance(row, dict) or row.get("has_drm") or row.get("is_drm"):
            continue
        try:
            size = int(row.get("filesize") or row.get("filesize_approx") or 0)
            if size > 0:
                values.append(size)
        except (TypeError, ValueError):
            pass
    return max(values, default=0)


def _preview_markup(sid: str, session: dict) -> InlineKeyboardMarkup:
    rows = []
    for index, choice in enumerate(session["qualities"]):
        rows.append([InlineKeyboardButton(
            f"🎞 {choice['label']}"[:64], callback_data=f"ytdl:q:{sid}:{index}"
        )])
    rows.append([InlineKeyboardButton("✖ Cancel", callback_data=f"ytdl:x:{sid}")])
    return InlineKeyboardMarkup(rows)


def _size_markup(sid: str) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(
        f"≤ {cap:g} GB", callback_data=f"ytdl:s:{sid}:{index}"
    ) for index, (cap, _bytes) in enumerate(_SIZE_CHOICES)]]
    rows.append([InlineKeyboardButton("✖ Cancel", callback_data=f"ytdl:x:{sid}")])
    return InlineKeyboardMarkup(rows)


def _ready_markup(sid: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("⬇ Download now", callback_data=f"ytdl:go:{sid}")],
        [InlineKeyboardButton("✖ Cancel", callback_data=f"ytdl:x:{sid}")],
    ])


def _download_command(url: str, selector: str, output: str, max_bytes: int) -> list[str]:
    if not re.fullmatch(r"[A-Za-z0-9_.*+!\[\]=<>/?()| -]{1,180}", selector, flags=re.ASCII):
        raise ValueError("Invalid media format selection.")
    return [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-cookies", "--no-cache-dir",
        "--no-playlist", "--no-warnings", "--no-progress", "--no-overwrites", "--no-continue",
        "--socket-timeout", "20", "--retries", "1", "--fragment-retries", "1",
        "--max-filesize", str(max_bytes), "--format", selector,
        "--merge-output-format", "mkv", "--output", output, url,
    ]


def _folder_size(folder: str) -> int:
    total = 0
    for root, dirs, files in os.walk(folder, followlinks=False):
        dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(root, name))]
        for name in files:
            path = os.path.join(root, name)
            if not os.path.islink(path):
                try:
                    total += os.path.getsize(path)
                except OSError:
                    pass
    return total


async def _run_download(client: Client, query: CallbackQuery, sid: str, session: dict):
    cap_bytes = session["size_bytes"]
    status = query.message
    source_message = session["source_message"]
    workdir = tempfile.mkdtemp(prefix=f"ytdl_{session['user_id']}_")
    output = os.path.join(workdir, "media.%(ext)s")
    selector = session["qualities"][session["quality_index"]]["selector"]
    proc = None
    session["downloading"] = True
    await query.answer("Download started")
    try:
        await status.edit_text("📥 <b>Downloading selected public format…</b>", parse_mode=ParseMode.HTML,
                               reply_markup=_ready_markup(sid))
        proc = await asyncio.create_subprocess_exec(
            *_download_command(session["url"], selector, output, cap_bytes),
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        started = time.monotonic()
        while proc.returncode is None:
            if session.get("cancelled"):
                proc.terminate()
                await proc.wait()
                raise RuntimeError("Download cancelled.")
            total = _folder_size(workdir)
            if total > cap_bytes:
                proc.kill()
                await proc.wait()
                raise ValueError("The download exceeded your selected size limit.")
            if time.monotonic() - started > DOWNLOAD_TIMEOUT:
                proc.kill()
                await proc.wait()
                raise TimeoutError("Media download exceeded its safety timeout.")
            try:
                await asyncio.wait_for(proc.wait(), timeout=4)
            except asyncio.TimeoutError:
                pass
            if proc.returncode is None:
                try:
                    await status.edit_text(
                        f"📥 <b>Downloading</b> · <code>{_display_size(total)}</code> / "
                        f"<code>{_display_size(cap_bytes)}</code>",
                        parse_mode=ParseMode.HTML, reply_markup=_ready_markup(sid),
                    )
                except Exception:
                    pass
        if proc.returncode != 0:
            raise RuntimeError("The public format could not be downloaded; it may be unavailable or protected.")
        produced = []
        for root, dirs, names in os.walk(workdir, followlinks=False):
            dirs[:] = [name for name in dirs if not os.path.islink(os.path.join(root, name))]
            for name in names:
                path = os.path.join(root, name)
                if os.path.islink(path) or name.endswith((".part", ".ytdl", ".aria2")):
                    continue
                if os.path.isfile(path):
                    produced.append(path)
        if not produced:
            raise RuntimeError("The extractor returned no completed media file.")
        path = max(produced, key=os.path.getsize)
        size = os.path.getsize(path)
        if size > cap_bytes:
            raise ValueError("The completed media exceeded your size limit.")
        caption = html.escape(str(session["title"])[:900])
        await status.edit_text("📤 <b>Download complete · uploading to Telegram…</b>", parse_mode=ParseMode.HTML)
        if Path(path).suffix.lower() in _VIDEO_EXTS:
            await client.send_video(
                chat_id=status.chat.id, video=path, caption=caption, supports_streaming=True,
                reply_to_message_id=source_message.id, parse_mode=ParseMode.HTML,
            )
        else:
            await client.send_document(
                chat_id=status.chat.id, document=path, caption=caption,
                reply_to_message_id=source_message.id, parse_mode=ParseMode.HTML,
            )
        await status.edit_text(f"✅ <b>Sent</b> · <code>{_display_size(size)}</code>", parse_mode=ParseMode.HTML)
    except Exception as exc:
        log.info("clone ytdl failed (%s)", type(exc).__name__)
        try:
            await status.edit_text(f"❌ {html.escape(str(exc)[:240], quote=False)}", parse_mode=ParseMode.HTML)
        except Exception:
            pass
    finally:
        if proc is not None and proc.returncode is None:
            proc.kill()
            await proc.wait()
        shutil.rmtree(workdir, ignore_errors=True)
        _PENDING.pop(sid, None)


async def _prune_pending():
    now = time.time()
    for sid, row in list(_PENDING.items()):
        if now - row.get("created", 0) > SESSION_TTL and not row.get("downloading"):
            _PENDING.pop(sid, None)
    if len(_PENDING) > MAX_PENDING:
        for sid, row in sorted(_PENDING.items(), key=lambda item: item[1].get("created", 0)):
            if not row.get("downloading"):
                _PENDING.pop(sid, None)
            if len(_PENDING) <= MAX_PENDING:
                break


@app.on_message(filters.command("ytdl", prefixes=config.COMMAND_PREFIXES))
@error
@save
async def download_video(client: Client, message: Message):
    url = _clean_url(message.text or "")
    if not url:
        return await message.reply_text("Usage: <code>/ytdl https://public.example/video</code>", parse_mode=ParseMode.HTML)
    try:
        url = await _check_public_url(url)
        # Reuse the shared resolver-aware guard as defense in depth when this
        # worker runtime exposes the platform package.
        try:
            from platform_core import providers
            await providers.check_public_url(url)
        except ImportError:
            pass
        status = await message.reply_text("🔎 <b>Checking public media metadata…</b>", parse_mode=ParseMode.HTML)
        info = await _probe(url)
        if _is_adult(info, url):
            return await status.edit_text(
                "🔞 This clone downloader does not fetch age-restricted/adult media. "
                "Use the main bot's Premium-gated media preview if available.", parse_mode=ParseMode.HTML,
            )
        choices = _format_choices(info)
        sid = os.urandom(5).hex()
        title = str(info.get("title") or "Public media")[:180]
        _PENDING[sid] = {
            "user_id": message.from_user.id if message.from_user else 0,
            "chat_id": message.chat.id,
            "source_message": message,
            "url": url,
            "title": title,
            "duration": info.get("duration"),
            "size": _metadata_size(info),
            "qualities": choices,
            "created": time.time(),
            "downloading": False,
        }
        await _prune_pending()
        known_size = _display_size(_metadata_size(info))
        card = (
            f"<b>📥 {html.escape(title)}</b>\n"
            f"<b>Source:</b> {html.escape(str(info.get('extractor_key') or 'Public media'))}\n"
            f"<b>Known size:</b> {known_size}\n"
            "Metadata only so far · no media file has been downloaded.\n\n"
            "Choose a quality, then set a maximum size."
        )
        await status.edit_text(card, parse_mode=ParseMode.HTML, reply_markup=_preview_markup(sid, _PENDING[sid]))
    except (LookupError, ValueError, TimeoutError) as exc:
        if "status" in locals():
            return await status.edit_text(f"ℹ️ {html.escape(str(exc), quote=False)}", parse_mode=ParseMode.HTML)
        return await message.reply_text(f"ℹ️ {html.escape(str(exc), quote=False)}", parse_mode=ParseMode.HTML)
    except Exception as exc:
        log.info("clone ytdl preview failed (%s)", type(exc).__name__)
        if "status" in locals():
            return await status.edit_text("❌ Could not inspect that public media link.", parse_mode=ParseMode.HTML)
        return await message.reply_text("❌ Could not inspect that public media link.", parse_mode=ParseMode.HTML)


@app.on_callback_query(filters.regex(r"^ytdl:(q|s|go|x):[a-f0-9]{10}(?::\d+)?$"))
async def ytdl_callback(client: Client, query: CallbackQuery):
    parts = (query.data or "").split(":")
    action, sid = parts[1], parts[2]
    session = _PENDING.get(sid)
    if not session or time.time() - session.get("created", 0) > SESSION_TTL:
        _PENDING.pop(sid, None)
        return await query.answer("This media preview expired. Share the link again.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id != session.get("user_id") or not query.message or query.message.chat.id != session.get("chat_id"):
        return await query.answer("This media menu belongs to another user.", show_alert=True)
    if session.get("downloading") and action != "x":
        return await query.answer("A download is already running.", show_alert=True)
    if action == "x":
        session["cancelled"] = True
        if not session.get("downloading"):
            _PENDING.pop(sid, None)
            await query.message.edit_text("Media preview cancelled.", parse_mode=ParseMode.HTML)
        return await query.answer("Cancelled")
    if action == "q":
        if len(parts) != 4 or not parts[3].isdigit():
            return await query.answer("Invalid quality selection.", show_alert=True)
        index = int(parts[3])
        if index >= len(session["qualities"]):
            return await query.answer("That quality is no longer available.", show_alert=True)
        session["quality_index"] = index
        quality = session["qualities"][index]["label"]
        return await query.message.edit_text(
            f"<b>Choose a maximum size</b>\nQuality: {html.escape(quality)}\n"
            f"Known size: {_display_size(session.get('size', 0))}",
            parse_mode=ParseMode.HTML, reply_markup=_size_markup(sid),
        )
    if action == "s":
        if len(parts) != 4 or not parts[3].isdigit() or "quality_index" not in session:
            return await query.answer("Choose a quality first.", show_alert=True)
        index = int(parts[3])
        if index >= len(_SIZE_CHOICES):
            return await query.answer("Invalid size limit.", show_alert=True)
        cap_gb, cap_bytes = _SIZE_CHOICES[index]
        session["size_cap_gb"] = cap_gb
        session["size_bytes"] = cap_bytes
        return await query.message.edit_text(
            f"<b>Ready to download</b>\n{html.escape(session['title'])}\n"
            f"Quality: {html.escape(session['qualities'][session['quality_index']]['label'])}\n"
            f"Maximum size: {_display_size(cap_bytes)}",
            parse_mode=ParseMode.HTML, reply_markup=_ready_markup(sid),
        )
    if action == "go":
        if "quality_index" not in session or "size_bytes" not in session:
            return await query.answer("Choose a quality and size limit first.", show_alert=True)
        return await _run_download(client, query, sid, session)
    return await query.answer("Unknown downloader action.", show_alert=True)


__module__ = "𝖣𝗈𝗐𝗇𝗅𝗈𝖺𝖽𝖾𝗋"
__help__ = """**Public Video Downloader**

Use `/ytdl <public link>` to preview metadata, choose a quality and a maximum file size, then download. Uses yt-dlp without browser cookies, local config, or login credentials. Playlists, age-restricted content, DRM, paywalls, and access-control circumvention are not supported."""
