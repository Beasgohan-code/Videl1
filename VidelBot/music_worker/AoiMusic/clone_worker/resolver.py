"""Title/URL resolution for /play <song> (stage 3).

Uses yt-dlp (this package's own requirements.txt — never the main
bot's) to turn a search phrase or a supported link into a direct
audio stream URL that the player can hand to ffmpeg. Resolution runs
off the event loop; failures return None and the handlers say so
honestly instead of queueing a phantom track.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

_YDL_OPTS = {
    "quiet": True,
    "no_warnings": True,
    "noplaylist": True,
    "format": "bestaudio/best",
    "socket_timeout": 15,
}
_MAX_QUERY_LENGTH = 512
_MAX_SEARCH_RESULTS = 10
_LOCAL_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home")


def _is_safe_direct_url(value: str) -> bool:
    """Accept only ordinary web URLs; reject local targets and credential-bearing URLs."""
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").rstrip(".").lower()
        # Accessing .port also validates malformed port syntax.
        _ = parsed.port
    except ValueError:
        return False
    if (parsed.scheme.lower() not in {"http", "https"} or not host
            or parsed.username is not None or parsed.password is not None):
        return False
    if host == "localhost" or host.endswith(_LOCAL_HOST_SUFFIXES):
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        # Reject single-label names and malformed DNS labels (often local service names).
        try:
            ascii_host = host.encode("idna").decode("ascii")
        except UnicodeError:
            return False
        labels = ascii_host.lower().split(".")
        # Several URL stacks accept legacy octal/hex/numeric IPv4 spellings;
        # do not let those bypass the public-IP check above.
        numeric_address = all(
            (part := label[2:] if label.startswith("0x") else label)
            and all(char in "0123456789abcdef" for char in part)
            for label in labels
        )
        if numeric_address:
            return False
        if len(ascii_host) > 253 or len(labels) < 2 or any(
                not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
                or not all(char.isalnum() or char == "-" for char in label)
                for label in labels):
            return False
        return True
    return address.is_global


def resolver_available() -> bool:
    try:
        import yt_dlp  # noqa: F401
        return True
    except Exception:
        return False


def _extract(query: str, extractor_factory=None, video: bool = False) -> dict | None:
    """Blocking yt-dlp extraction; returns {title, duration, source}."""
    if extractor_factory is None:
        from yt_dlp import YoutubeDL
        extractor_factory = YoutubeDL
    opts = dict(_YDL_OPTS)
    if video:
        opts["format"] = "best"
    target = query if "://" in query else f"ytsearch1:{query}"
    try:
        with extractor_factory(opts) as ydl:
            info = ydl.extract_info(target, download=False)
    except Exception:
        log.warning("track resolution failed", exc_info=True)
        return None
    if not info:
        return None
    if info.get("entries"):  # search result page → first hit
        info = next((e for e in info["entries"] if e), None)
        if not info:
            return None
    source = info.get("url")
    if not source:  # pick the best audio-only format explicitly
        formats = [f for f in info.get("formats") or [] if f.get("url") and f.get("vcodec") == "none"]
        if formats:
            source = formats[-1]["url"]
    if not source:
        return None
    return {
        "title": str(info.get("title") or query)[:120],
        "duration": info.get("duration"),
        "source": source,
    }


async def resolve_title(query: str, extractor_factory=None, video: bool = False) -> dict | None:
    """Resolve a song title or URL to a streamable track, or None."""
    query = (query or "").strip()
    if not query or len(query) > _MAX_QUERY_LENGTH:
        return None
    if "://" in query and not _is_safe_direct_url(query):
        return None
    if extractor_factory is None and not resolver_available():
        return None
    return await asyncio.to_thread(_extract, query, extractor_factory, video)


def _search_entries(query: str, limit: int, extractor_factory=None) -> list[dict]:
    """Blocking search: up to `limit` lightweight tracks (source resolved lazily)."""
    if extractor_factory is None:
        from yt_dlp import YoutubeDL
        extractor_factory = YoutubeDL
    try:
        with extractor_factory(dict(_YDL_OPTS)) as ydl:
            info = ydl.extract_info(f"ytsearch{int(limit)}:{query}", download=False)
    except Exception:
        log.warning("search failed", exc_info=True)
        return []
    out = []
    for entry in (info or {}).get("entries") or []:
        if entry and entry.get("title"):
            out.append({"title": str(entry["title"])[:120],
                        "duration": entry.get("duration"), "source": None})
    return out


async def resolve_many(query: str, limit: int = 3, extractor_factory=None) -> list[dict]:
    """Search results as queueable tracks (used by autoplay prefetch)."""
    query = (query or "").strip()
    if not query or len(query) > _MAX_QUERY_LENGTH or "://" in query:
        return []
    try:
        bounded_limit = min(_MAX_SEARCH_RESULTS, max(1, int(limit)))
    except (TypeError, ValueError, OverflowError):
        return []
    if extractor_factory is None and not resolver_available():
        return []
    return await asyncio.to_thread(_search_entries, query, bounded_limit, extractor_factory)
