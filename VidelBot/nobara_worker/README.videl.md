# Nobara clone runtime

This directory vendors the MIT-licensed `Eldian-Network/Nobara` repository at
commit `e711418700d34ef7ea651b483f9f76ac5345853c` (retrieved from the upstream
`master` branch on 2026-11-02). The upstream source and its MIT license are
retained here.

Videl starts one supervised subprocess per `clone_profile: "nobara"` record.
Each process receives only its clone token, owner, API credentials, log channel,
and Mongo connection settings; its working directory and Mongo database
namespace are clone-specific (`VidelNobaraClone_<bot_id>`). Mutable files such as
role assignments, trivia state, logs and downloads live under that clone's working
directory; fonts/resources are shared read-only source assets. The shared Mongo URI
is still governed by the host's database permissions, and a subprocess is not
an OS/container security boundary. Videl's controller and File Store remain separate. Existing File Store records continue on the File Store worker;
new clone registrations use Nobara, and restoration preserves the saved mode.
Unknown historical modes are still neither converted nor started.

The upstream configuration module has been replaced with environment-driven,
clone-scoped settings so upstream sample credentials and service-owner IDs are
not inherited. The hard-coded owner in the couple module now uses the configured
clone owner. The upstream `admin/eval.py` and `admin/git.py` entry points are
not loaded: arbitrary Python execution and self-updating a shared checkout are
unsafe in a multi-user host. All other upstream modules are loaded by the clone
runtime. Optional ARQ, OpenAI and Genius integrations remain unconfigured unless
the host operator explicitly supplies `NOBARA_ARQ_API_KEY`, `NOBARA_BRAINSHOP_KEY`,
`NOBARA_OPENAI_KEY` or `NOBARA_LYRICS_GENIUS_TOKEN`. The chatbot feature stays
inactive with a clear reply when its BrainShop key is not configured; its API key
is never embedded in the source. No separate `pyrofork` is installed; Nobara
runs in `/app/nobara_venv`, which exposes Videl's existing WzGram-compatible
Pyrogram API through system site packages while keeping
Nobara's additional dependency versions separate. `Python-ARQ` is installed
without its Pyrogram dependency to avoid replacing WzGram. Additional module
dependencies are in `requirements-runtime.txt`.

## Manager admin controls

Privilege-guarded admin commands check the current Telegram member privileges
before acting and refresh that user's cached privilege snapshot. `/admincache`
replaces the selected group's cache as a unit so demoted admins do not retain
stale permissions; cache refreshes for one group leave other groups untouched.
`/link` verifies the bot itself has Invite Users rights and URL-encodes the
share target before sending it.

## Music module

The Aoi-inspired `/music` Studio adds voice-chat `/play`, `/vplay`, `/playforce`,
`/vplayforce`, `/queue`, `/pause`, `/resume`, `/skip`, `/stop`, `/shuffle`,
`/loop`, `/seek`, `/volume`, `/mute`, `/unmute`, `/auth`, `/unauth`, and
`/authusers`. The player card also supports per-track community vote-skip
(default threshold: three distinct members; configure with
`NOBARA_MUSIC_VOTE_SKIP_LIMIT`, clamped to 2–10). Chat admins can skip directly;
other members can vote once per track. Group admins can enable persisted,
opt-in `/autoplay on|off`; when the queue empties naturally, it searches for one
related result at a time and caps each autoplay run at five consecutive tracks.
Manual skips, stops, and disabled autoplay never trigger recommendations. The
module also supports personal `/playlist` create/add/play/delete workflows and
chat-based `/song` and `/video` uploads. The Rich now-playing
card includes artwork, live progress, source/duration metadata, and responsive
playback controls, including ten-second seek buttons. The queue has a readable
current/up-next layout; admins and
authorized users can move a queued track to the front or remove it from the
queue without disturbing current playback. Requester labels, bounded queues and
playlists, temporary per-track directories, media limits, and ordinary-emoji
fallbacks round out the feature.
This is a focused clone-worker implementation rather than a wholesale copy of
Aoi's bot, services, or database.

Voice playback requires a group call and one assistant user session per clone.
Clone owners can set a Pyrogram StringSession and public support link from their
Manager clone dashboard in the main Videl bot. Session strings are encrypted with
the host's `ENCRYPTION_KEY`, never shown again in the dashboard, deleted from the
submission chat when possible, passed only to that clone's worker, and redacted
from captured logs. Session setup is disabled until encryption is configured.
Owners can generate a Pyrogram StringSession with `/sgen` (choose the Pyrogram
user-session option); enter it only in the private main-bot dashboard. An existing operator-managed host secret named
`NOBARA_MUSIC_SESSION_<bot_id>` remains a fallback when no dashboard session is
saved; never share one assistant session across clones. The per-clone support link
is used on the start and `/alive` screens. Chat-based `/song` and `/video` remain
available without a session.
PyTgCalls/ntgcalls are installed through `requirements-voice.txt` with transitive
dependency resolution disabled so the runtime keeps Videl's WzGram Pyrogram API.

The Python Aoi project is the best integration fit because its Pyrogram/PyTgCalls
stack can run inside the existing Python clone worker. The Rust project is
well-suited to a standalone bot, but would add a second runtime and session
lifecycle here without improving integration.

## Upstream maintenance and controlled restarts

The vendored upstream source is pinned at `e711418700d34ef7ea651b483f9f76ac5345853c`.
The upstream `master` ref was checked on 2026-11-02 and still pointed to this
same commit, so there was no newer upstream source revision to merge at that
check. Videl-specific isolation, Rich UI, music, and dashboard adaptations are
kept as local changes rather than allowing a running clone to rewrite shared
source files.

An owner can use **Restart / apply settings** on their private Manager dashboard
to atomically stop and relaunch their own running clone against the currently
deployed worker build and latest saved settings. This is intentionally a
controlled restart, not a self-updater: arbitrary code download or `git pull`
from a tenant-facing bot could affect every clone sharing the deployment.
The `/alive` screen now reports voice-assistant readiness without revealing the
session, and the version panel shows the pinned upstream revision.
