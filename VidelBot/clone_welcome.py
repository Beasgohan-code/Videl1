"""Shared safe interpolation for owner-authored clone welcome messages."""
from __future__ import annotations

import html
import re

_ALLOWED = {"mention", "first", "last", "id", "username", "bot_mention"}
_FIELD = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


def format_clone_welcome(template: str, *, first: str = "", last: str = "",
                          user_id: int = 0, username: str = "", bot_username: str = "") -> str:
    """Interpolate known values as escaped HTML while preserving unknown fields."""
    values = {
        "mention": f'<a href="tg://user?id={int(user_id)}">{html.escape(first or "friend")}</a>',
        "first": html.escape(first or ""),
        "last": html.escape(last or ""),
        "id": str(int(user_id)),
        "username": html.escape(username or ""),
        "bot_mention": html.escape("@" + bot_username) if bot_username else "",
    }

    def replace(match: re.Match) -> str:
        key = match.group(1)
        return values[key] if key in _ALLOWED else match.group(0)

    return _FIELD.sub(replace, str(template or ""))
