"""Create a Batbin paste from already-sanitized logs.

Batbin's paste may be public to anyone with its URL. Callers must redact
credentials and personal identifiers before uploading. Network failures are
deliberately non-fatal to bot operation.
"""
from urllib.parse import urlparse

import httpx

BATBIN_API_URL = "https://batbin.me/api/v2/paste"
BATBIN_HOSTS = {"batbin.me", "www.batbin.me"}
MAX_PASTE_CHARS = 16_000


def _valid_url(value):
    if not isinstance(value, str):
        return None
    parsed = urlparse(value.strip())
    if (parsed.scheme != "https" or parsed.hostname not in BATBIN_HOSTS
            or parsed.username or parsed.password or not parsed.path.strip("/")):
        return None
    return value.strip()


def _extract_url(payload, response):
    candidates = [response.headers.get("Location")]
    if isinstance(payload, dict):
        candidates.extend(payload.get(key) for key in ("url", "link", "paste_url"))
        key = payload.get("key") or payload.get("id")
        if isinstance(key, str) and key.replace("-", "").replace("_", "").isalnum():
            candidates.append(f"https://batbin.me/{key}")
    elif isinstance(payload, str):
        candidates.append(payload)
    for candidate in candidates:
        if url := _valid_url(candidate):
            return url
    return None


async def publish(text: str, *, timeout: float = 4.0) -> str | None:
    """Upload sanitized log text; accept only links hosted on Batbin over HTTPS."""
    if not isinstance(text, str) or not text.strip():
        return None
    content = text[-MAX_PASTE_CHARS:]
    try:
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as session:
            response = await session.post(BATBIN_API_URL, json={"content": content})
            if response.status_code in {400, 404, 405, 415, 422}:
                response = await session.post(BATBIN_API_URL, data={"content": content})
            response.raise_for_status()
            try:
                payload = response.json()
            except ValueError:
                payload = response.text
            return _extract_url(payload, response)
    except Exception:
        return None
