# Videl Music Clone Worker

A dedicated worker process for Videl clone bots with the **Music** profile.
It uses Videl's existing clone registry, encrypted bot-token and assistant
session fields, profile controls, owner-scoped dashboards, and Mongo-backed
per-clone settings, queues, playlists, and role records. Each clone exposes a
private `/panel` with a live registry-owner-checked overview, editable clone
and per-group settings, paginated group browsing, confirmed/audited clone-scoped
Music-controller roles, and bounded secret-free diagnostics. Controller roles
only allow music controls when DJ mode is enabled; they do not grant owner,
Telegram-admin, sudo, or developer rights. It does not run a separate global
music bot and does not need a second `BOT_TOKEN` or global assistant session.

## Clone lifecycle

- Reads only active, non-deleted records where `clone_profile` is `music`.
- Creates one bot client, optional encrypted-session assistant client, and
  voice-call player for each clone. Handler/store state is scoped by clone ID.
- Reconciles desired state every 10 seconds by default: starts newly activated
  clones, stops deactivated/deleted/profile-changed clones, and reloads changed
  bot or assistant credentials after the old local clients have stopped.
- Tracks clone messages and button activity through Videl's shared last-active
  lifecycle, so its idle sweep can make profile-appropriate decisions.
- Uses bounded exponential retry for failed starts and retries uncertain local
  stops before attempting replacement clients. Runtime status is only a local
  observation published to the dashboard; it is **not** a distributed lease or
  proof that another process has stopped.
- On SIGINT/SIGTERM, stops voice-call engines before assistant/bot clients and
  closes MongoDB. Deploy exactly one Music worker service instance; do not run
  multiple copies or a legacy global bot against the same clone tokens.

The controller already provides the owner flow: choose a clone's Music profile,
securely save its assistant session, then use the clone dashboard to request
start/stop and manage Music defaults. In the main bot, `/panel` and `/mybots`
both open the signed-in user's clone hub; registry reads and dashboard callbacks
are scoped to that Telegram user, so the command does not grant access to other
owners' clones. Bot tokens and user sessions stay in the existing encrypted
clone record; they are never copied to worker env variables.

## Deploy

Use the existing **VidelBot** environment and dependency set, then add the
Music playback dependencies. From the `VidelBot/` directory:

```sh
python -m venv .venv
. .venv/bin/activate
pip install -r music_worker/requirements.txt
```

Configure the same `config.env` values used by Videl, including `API_ID`,
`API_HASH`, `MONGO_URI` (or `DB_URI`), and a valid `ENCRYPTION_KEY`. Set
`MAIN_BOT_USERNAME` on the Music service to enable the panel's direct assistant-setup link.
Set
`CLONE_PROFILES_SINGLE_INSTANCE=True` and configure the deployment for exactly
one worker instance. For non-Docker deployments, install FFmpeg on the host
and ensure both `ffmpeg` and `ffprobe` are on `PATH`. Then start it from
`VidelBot/`:

```sh
MUSIC_CLONE_WORKER=1 python -m music_worker
```

`MUSIC_WORKER_SYNC_SECONDS` optionally changes the polling interval (2–300
seconds; default 10). `MUSIC_CLONE_WORKER=1` is a fail-closed operator
acknowledgement, not distributed fencing. Do not start a second copy. The
worker must be able to reach the same MongoDB database as the main Videl
controller.

For Docker, build from the repository root so the image includes both Videl's
shared clone modules and this worker:

```sh
docker build -f VidelBot/music_worker/Dockerfile -t videl-music-worker .
```

Run the image with Videl's regular environment variables, plus
`MUSIC_CLONE_WORKER=1`. The container has FFmpeg installed for voice playback.

## Code layout

The active clone-aware implementation lives in `AoiMusic/clone_worker/`:
`engine.py` owns per-clone client lifecycle, `handlers.py` attaches commands to
one clone, and `store.py`, `logic.py`, `player.py`, and `resolver.py` provide
isolated persistence and playback primitives. The old `music_worker/*.py`
module paths remain compatibility imports; the launcher imports the namespaced
implementation directly. Adjacent `AoiMusic/core`, `platforms`, and `utils`
modules are archived upstream source and are not loaded by the clone runtime.
`AoiMusic` package initialization is side-effect free, so it does not create a
global bot or user session.

## Music features

Clone-profile handlers currently provide `/play`, queue controls, `/pause`,
`/resume`, `/skip`, `/stop`, `/remove`, `/move`, settings, search and personal
playlists, with per-clone/per-chat isolation. Every active Music clone also
registers a private, registry-owner-checked `/panel` with owner overview, clone
defaults, paginated group overrides, confirmed/audited Music-controller roles,
and bounded secret-free diagnostics; see `docs/AOIMUSIC_CLONE_FEATURE_AUDIT.md`
for the remaining AoiMusic parity and staging gaps. Owners can configure safe
playback defaults and a separate Music playback-log channel from the clone dashboard;
the clone posts a concise entry when a track starts. Playback uses the clone's
assistant session when configured; a missing or unusable player degrades
honestly to queue-only mode. The archived global single-bot source remains in the repository for provenance,
but it is disabled and is not used by this clone-worker runtime.

The upstream MIT `LICENSE` and required copyright notices are retained.
