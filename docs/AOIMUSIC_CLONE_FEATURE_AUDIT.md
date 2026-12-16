# AoiMusic clone-runtime feature audit

**Audited revision:** `0ac42bcb211723440df0c64257ef99a64e9157f7` (branch `arena/18baa515-videl1`).

**Scope:** `VidelBot/music_worker/`, its bundled `AoiMusic/` source, Music controller/session/database/lifecycle, runtime entry points and Music tests. This is a source-level inventory; it is not a Telegram staging test.

## Executive finding

The active Music clone worker is **not the original AoiMusic plugin runtime**. `music_worker/__main__.py` imports `music_worker.AoiMusic.clone_worker.engine`; that engine attaches `clone_worker.handlers.attach_music_handlers`. The runtime has no import/registration path to `AoiMusic.plugins`, `AoiMusic.platforms`, or the original `AoiMusic.utils` feature modules. The sibling AoiMusic tree is retained upstream implementation/source, not proof of clone feature parity. The active implementation is a Videl-specific subset with its own queue, resolver, settings UI, and a thin PyTgCalls wrapper.

Do not describe current Music clones as running the full AoiMusic feature set.

## Feature-parity checklist

Legend: **Clone subset** = independent implementation is connected, but is not the upstream feature implementation; **Source only** = upstream implementation exists but is not registered in clone runtime; **Blocked / unverified** = depends on external service, credentials, or real Telegram testing; **Excluded** = must not be ported as-is for clone security.

| Feature family | Original AoiMusic source | Active clone runtime at audited revision | Status / next safe step |
|---|---|---|---|
| Playback commands and queue | `plugins/play/{play,stream,playlist,playmode,autoplay,channel,live,instantplay,toptracks}.py`, `plugins/admins/*.py`, `utils/stream/*`, `core/call.py` | `clone_worker/handlers.py`, `logic.py`, `player.py` implement a separate queue/playback command set | **Clone subset.** Upstream modules are not attached. Compare semantics, then port by injected runtime context; do not claim parity. |
| Search / direct media resolution | `platforms/{Youtube,Spotify,Apple,Telegram,Soundcloud,JioSavan,Resso}.py`, `utils/autoplay.py`, `core/media_api.py` | `clone_worker/resolver.py` uses yt-dlp search/extraction; resolver is not the upstream adapter registry | **Clone subset / blocked by providers.** Upstream adapters are source-only. Validate provider terms, availability and URLs before integration. |
| Audio/video modes | Upstream play, stream, playmode and settings modules | Clone handlers have `/play`, `/vplay`, `/playforce`; stream construction is in `player.py` | **Clone subset.** Bot/assistant call compatibility and true video support need real staging. |
| Voice chat and player controls | `core/call.py`, playback/admin plugins and stream utilities | `player.py` wraps PyTgCalls; engine initializes it independently for a clone | **Clone subset / staging required.** No real-voice-chat test is present. Do not treat a connected bot or queue as playback. Current runtime does not persist all requested detailed state observations. |
| Queue, now-playing, skip, pause/resume, seek, volume/speed, shuffle/repeat/autoplay | Corresponding upstream plugins/utilities | Clone handler subset exists, with Mongo queue/settings and callback controls | **Clone subset.** Some UI defaults/operations are distinct from upstream; test individual failure paths and live player behavior. |
| Channel playback and playlists | `plugins/play/channel.py`, `playlist.py`, related callbacks | Clone-specific linked channel and personal playlists in `handlers.py`/`store.py` | **Clone subset.** Validate authorization and per-group persistence; not upstream implementations. |
| Lyrics, rich thumbnails/cards, inline queries/playback | `plugins/bot/{lyrics,inline}.py`, inline and thumbnail utilities, upstream playback callbacks | No corresponding upstream module registration; clone handlers have basic messages only | **Source only** (some helper code exists); inline query registration and lyrics/card workflows are absent from the clone runtime. |
| Start/help/privacy/language/settings | `plugins/bot/{start,help,privacy,settings}.py`, language decorators and rich panels | Clone handlers provide `/start` and a compact help/settings view | **Clone subset.** Original language/settings panels are not attached. |
| Group management, DJ/auth, playback restrictions, admin controls | `plugins/admins/auth.py`, `plugins/manage/*`, group settings/database helpers | Clone handlers use Telegram group-admin checks, DJ setting, linked channel and a few controls | **Clone subset.** Group data and policy need an explicit context-bound store and role model before porting. |
| Sudo/developer and global administration | `plugins/sudo/*` including sudoers, dev, maintenance, video limits, logging, global bans | No clone-owned sudo/dev registry or owner panel | **Source only / excluded as-is.** Host/global actions, global bans, external deployment commands, and arbitrary execution must not cross into clone privileges. Rebuild only safe clone-scoped operations. |
| Database/config/runtime globals | Original `core/*`, `utils/database/*`, top-level config and `AoiMusic` globals | Clone `MusicWorkerStore` namespaces settings/queues/playlists with stable `bot_id`; engine passes per-clone bot/owner/store/player to a custom handler | **Partial safe redesign.** The upstream modules still assume global clients/config/database and cannot be imported once per clone safely. A typed context and explicit registration factories are not yet implemented. |
| Clone owner `/panel` and diagnostics | No Videl clone-aware panel in original source | Main Videl `/panel` opens the account-scoped clone hub; Music worker command catalogue has no `/panel` | **Missing.** Dedicated private clone owner panel, runtime diagnostics, role management and working submenu callbacks remain to implement. |
| Session setup and encryption | N/A | `filestore/main_bot/plugins/music_session.py` provides owner-scoped guided login/paste, deletion-before-processing, TTL, encryption, and login cleanup | **Partial.** Setup is initiated in the main controller, not the clone. Pasted sessions are format-checked but not connected/validated before activation; there is no owner-safe remove flow. |
| Logging | Upstream logger and log plugin use process-wide config | Clone playback handler sends best-effort track-start event to clone's configured channel | **Clone subset.** Channel access is not checked before confirming the setting; event-category controls, audit events, and a recent-error store are absent. |
| Lifecycle and health | Global one-bot launcher in legacy source | `music_worker/__main__.py` and clone engine reconcile desired state, retry, track local uncertain stops, and clean up per-clone resources | **Clone-specific and useful, but local only.** It is not a distributed lease. Persisted state is coarse (`starting/running/stopping/stopped/uncertain`); assistant/player/voice-chat/track states are not independently reported. |

## Connected versus unconnected source

- Connected entry point: `music_worker/__main__.py` → `AoiMusic.clone_worker.engine.MusicWorkerEngine` → `attach_music_handlers()`.
- The active engine does **not** load `AoiMusic.plugins.ALL_MODULES`, call `Client.load_plugins`, or import the upstream plugin packages. The module-level `@app` decorators in upstream plugins therefore do not register on clone clients.
- `AoiMusic/__main__.py` deliberately refuses to run the legacy global launcher. `AoiMusic/__init__.py` is inert.
- `AoiMusic/plugins/__init__.py` now only enumerates bundled source module names without importing them or making network/subprocess calls. The clone engine does not load that inventory. Do not execute external plugin repositories or load upstream modules that assume process-global state.
- `music_worker/engine.py`, `handlers.py`, `logic.py`, `player.py`, `resolver.py`, and `store.py` are compatibility import shims; they do not make upstream plugins operational.

## Clone-specific concerns found

1. The engine calls `build_player(assistant or app)`. With no configured assistant it can initialize PyTgCalls on the bot client; this is not the requested assistant-account voice architecture. No-session Music should be explicit queue-only, and session/connect failures must not silently change client type.
2. A configured but unusable session can leave the clone bot connected while playback is unavailable. The database exposes only a coarse runtime state, so the owner cannot distinguish assistant login failure from a missing PyTgCalls install or an uninitialized player.
3. `music_session.py` deletes secret messages before handling and uses Fernet-backed storage, but a pasted session is accepted on format alone. It should be validated with an isolated assistant client before setting Music active; cleanup must be confirmed before credential activation.
4. Music settings/log channel storage is clone-scoped, but no clone-owned sudo/dev collections, role callbacks, recent diagnostic records, or group configuration UI exists.
5. Current tests exercise custom queue/store/worker paths with mocks. They do not load each original plugin, start two real Telegram clients, join a real voice chat, or prove actual playback. No live staging evidence is available.

## Anime boundary

The repository has a separate AniList GraphQL plugin (`VidelBot/plugins/anilist`) for anime/manga/character metadata and canonical AniList/MAL links. The `anime_download` plugin and vendored `VidelBot/Anime/cantarella` package use third-party streaming-site scrapers and an external segment downloader. Those download/source-site flows are not authorized-provider integrations. Keep AniList discovery/metadata; disable third-party episode scraping/download/automatic delivery and do not repair those paths. Official viewing links require a verified licensed provider/API before they are added.

## Test evidence and limitations

The Music worker tests cover custom logic, queue/store scoping, session flow, worker lifecycle, and package inertness. They do not establish full upstream plugin parity or live Telegram behavior. After the current post-audit changes, the full offline Python suite was run in a temporary virtual environment: **1,792 passed, 33 skipped**. No real Telegram clone/voice-chat staging test was run. The source-level connection claim above was checked by tracing the runtime import/registration path, not by README claims.

## Integration rule for subsequent phases

One `MusicCloneContext` per registered clone must own its bot/assistant clients, call engine, database adapter, config, permissions, logger and registry. Upstream registration must become explicit factories receiving this context. Do not solve isolation by repeatedly importing the same process-global modules under aliases or by accepting arbitrary external plugins. Preserve the bundled AoiMusic license/copyright notices.

## Changes made after the audited revision

These are bounded safety/entry-point steps, **not full feature parity**:

- Main-bot `/panel` remains callable and visible; the four legacy third-party anime downloader command entries were removed from the shared main-bot menu, bringing the owner command scope below Telegram's 100-command cap. The Music worker registers its own private `/panel` and omits that owner-only command from its group-scope menu.
- The Music clone `/panel` checks the live clone registry record on every open/action, requires the current owner in the clone's private chat, displays only local observations, never renders the encrypted session, and distinguishes local queue/track markers from remote voice state. It now provides owner-checked defaults written atomically to the clone registry, bounded/paginated group-override browsing and controls, confirmed/audited per-clone Music-controller roles, and bounded secret-free runtime diagnostic codes. Controller roles only grant playback controls while DJ mode is enabled; they do not grant Telegram admin, clone-owner, sudo, or developer rights. It remains a partial panel: role rights do not yet have configurable per-group grants, clone-side session entry stays disabled (use the validated main-bot flow), and no panel can independently prove a remote voice-chat join or audible playback.
- The worker no longer constructs PyTgCalls over the bot client when no assistant exists. Missing/invalid assistant sessions yield queue-only mode; a real assistant client is required before constructing the voice player. Saved volume now applies after stream start and when changed through group/owner settings; failed live volume calls are represented by a fixed diagnostic code rather than mistaken for a failed DB save.
- Resolver inputs are bounded (512 characters, at most 10 search results). Direct links must use HTTP(S), omit embedded credentials, and cannot target local names or non-public literal IP addresses. This is input hygiene only: DNS rebinding and private destinations reached through redirects are not comprehensively blocked, so it is not a complete SSRF defense.
- Pasted assistant sessions are now scheduled for live user-account authentication and verified cleanup before storage/profile activation. Guided login remains authenticated by its sign-in flow. This still needs running pytest and Telegram staging verification.
- Music log-channel configuration now verifies the clone token identity, channel type, administrator membership, and posting permission through a short-lived Bot API client before saving; no second polling client is started.
- The anime_download plugin's third-party source scraping, schedule scraping, episode listing/download callbacks, and automatic delivery are hard-disabled, including stale callbacks and old persisted auto-download settings. The plugin defaults off and its legacy commands are removed from Telegram's shared command menus. AniList metadata remains separate; official licensed viewing links are not yet implemented.
