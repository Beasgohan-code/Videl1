# Premium emoji rendering and Unicode fallback

Premium rendering is enabled by default for Videl bot clients. Common shared UI
send/edit helpers decorate known Unicode emoji in HTML message and media-caption
text with Telegram custom-emoji markup, and add custom icons to eligible button
labels. In both cases, the original Unicode glyph remains in the content. When
Telegram explicitly rejects custom emoji, Videl retries with the original
Unicode text and plain button markup, then remembers that bot's rejection for
the process lifetime. Network failures and unrelated API errors do not trigger
that retry. Telegram does not expose a reliable entitlement check for every bot
and destination, so Telegram's response is the runtime check.

Set `PREMIUM_BUTTON_ICONS=False` to opt out of premium rendering.
`PREMIUM_BUTTON_ICON_BOT_IDS` is an optional comma- or space-separated numeric
allowlist; when blank, all supported shared UI paths try premium rendering.
Never put bot tokens in this setting. Disabled/noop, login, payment, copy, code,
preformatted text, and existing custom-emoji spans are left alone. Direct raw
plugin sends that bypass the shared UI and Bot API helpers are not rewritten.

`VidelBot/core/premium_emoji_ids.json` includes 857 distinct source records from
Fiona's semantic registry and emoji packs, plus the supplied News Emoji and
Telegram iOS lists. Multiple IDs for a glyph are preserved; the renderer chooses
a preferred ID, while retaining the other catalog entries. Telegram may still
reject IDs or restrict where they render. For the exact glyphs 📜, 🧰, and 📥,
which have no verified entries in this catalog, premium rendering intentionally
uses the verified 📋, 🔧, and 📤 custom-emoji artwork respectively; Unicode
fallbacks remain the original glyphs. Offline tests validate the registry,
markup and fallback logic, not live eligibility or rendering.
