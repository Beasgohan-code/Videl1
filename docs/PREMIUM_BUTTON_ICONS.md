# Premium emoji rendering and Unicode fallback

Premium rendering is enabled by default for Videl bot clients. A shared
Pyrogram/WzGram parse-and-send hook decorates registry-known emoji in outgoing
text, HTML, Markdown, media captions, edits, inline-result text and worker-bot
messages. The rich-card and Bot API helpers also decorate their supported text
and block formats. Eligible keyboard labels may receive a custom button icon.
The original Unicode glyph remains as the entity's alternative text/fallback.
When Telegram explicitly rejects custom emoji, text sends retry without the
custom-emoji entities and that bot is left on Unicode for the rest of the
process. Network failures and unrelated API errors do not trigger this retry.
Telegram does not expose a reliable entitlement check for every bot and
destination, so Telegram's response is the runtime check.

Set `PREMIUM_BUTTON_ICONS=False` to opt out of premium rendering.
`PREMIUM_BUTTON_ICON_BOT_IDS` is an optional comma- or space-separated numeric
allowlist; when blank, all supported bot-client sends try premium rendering.
Never put bot tokens in this setting. User sessions are excluded. Code and
preformatted regions, button labels that are not safe to decorate, copied or
forwarded source messages, and APIs that do not accept message entities remain
unchanged. Low-level raw MTProto calls that bypass Pyrogram's text parser are
outside the automatic hook.

`VidelBot/core/premium_emoji_ids.json` includes 857 distinct source records from
Fiona's semantic registry and emoji packs, plus the supplied News Emoji and
Telegram iOS lists. Multiple IDs for a glyph are preserved; the renderer chooses
a preferred ID, while retaining the other catalog entries. Telegram may still
reject IDs or restrict where they render. For the exact glyphs 📜, 🧰, and 📥,
which have no verified entries in this catalog, premium rendering intentionally
uses the verified 📋, 🔧, and 📤 custom-emoji artwork respectively; Unicode
fallbacks remain the original glyphs. Offline tests validate the registry,
markup and fallback logic, not live eligibility or rendering.
