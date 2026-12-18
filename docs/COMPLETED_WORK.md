# Completed work

Historical log only: entries below document prior implementation states and are not a statement of current capabilities. New clone registrations now use the Manager runtime in a supervised clone-specific process; saved File Store modes remain supported and unknown legacy modes are preserved without automatic conversion. Current safety notes: `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

## 2026-11-04 — Studio overview and navigation refresh

**Target:** `arena/a69b9f62-videl1` (branch baseline `d99f57c`). No merge, deployment, production service, or production data change was made.

The shared Studio Overview gained an original command-center hero and current-record snapshot, preserving the customizable widgets. Counts are derived from workspace API data, with restricted File Store values remaining unavailable and bot states described as “marked running” rather than live-verified. The shell gained a skip-to-content link that targets sign-in before authentication and workspace content after it, plus named landmarks. The command palette now has combobox/listbox semantics, Arrow Up/Down and Enter selection, visible active-result styling, and return-focus handling. Shared styles now honor reduced-motion settings and device safe-area insets, with small-screen adjustments.

The focused regression test covers rendered shell semantics, the new CSS rules, keyboard behavior code and skip-link retargeting. Verification on the final tree: `python -m pytest tests/test_webapp_saas.py -q` — **35 passed, 1 warning**; complete suite `python -m pytest tests -q` — **832 passed, 74 warnings**; Node syntax check, Python compileall for touched modules, and `git diff --check` passed.

An isolated interactive demo Preview rendered in Chromium at 1440px desktop and 390px/320px phone widths with no browser page errors and no horizontal overflow. Screenshots show seeded demo records, not real users or production telemetry:

- [Desktop Overview screenshot](assets/videl1-studio-overview-desktop.png)
- [Mobile Overview screenshot](assets/videl1-studio-overview-mobile.png)

This is a UI milestone only. It does not close the workspace-isolation, route-level authorization, runtime integration, durable scheduler, storage lifecycle, provider security, real-Mongo concurrency, or production deployment blockers in `TODO.md` and `docs/AUDIT.md`.

## Redeem-code recovery and pagination

Commit `f5fd533bd9e54d99292a454d971112cc10458da4` adds private admin `/codes [page]` listing and safe error guidance for uncertain code creation, deletion, message delivery and redemption. Acknowledged batch audits do not contain codes and no operation is automatically retried, rolled back or repaired. See `VidelBot/core/growth.py`, `VidelBot/tests/test_redeem_code_recovery.py` and `docs/REDEEM_CODE_ACCESS.md`.

Verification: focused synthetic handler tests **54 passed**; complete offline backend suite **1106 passed**, with one Python version warning. Tests use fake Telegram and mock MongoDB; no live Telegram delivery, Mongo concurrency, production deployment or repair of existing records was performed. Offset pages can shift and only show active codes; redemption and premium grants remain nontransactional.

## Redeem claim safeguards

Commit `e2d90fe59e96c6475166db05ae2657ba93b2ec28` conditionally claims the exact code record and duration read and rejects invalid or impossible durations before claiming. See `VidelBot/core/growth.py`, `VidelBot/tests/test_redeem_code_recovery.py` and `docs/REDEEM_CODE_ACCESS.md` for the behavior and limitations. Focused synthetic tests **63 passed** and the complete offline backend suite **1115 passed**, with one Python-version warning. No live MongoDB concurrency or Telegram delivery testing was performed; claims and grants remain separate and extreme existing future expiries can still overflow after claiming.

## Redeem expiry preflight

Commit `504e9d6ca611ac1e3be0cb56deb0b5fdcefb1f6e` checks the user's existing Premium expiry using the shared grant calculation before claiming a redeem-code use. Known overflow or a failed preflight read stops that attempt before its claim; users receive a sanitized explanation. Tests in `VidelBot/tests/test_redeem_code_recovery.py` cover overflow, read failure, lifetime behavior, and an expiry change after the preflight. Focused backend tests **134 passed**; full offline backend suite **1121 passed**, with one Python-version warning. These tests use mock Mongo and fake Telegram. The preflight is not atomic: another grant or date change can still cause failure after a claim; no automatic refund or entitlement repair was added. See `docs/REDEEM_CODE_ACCESS.md`.

## Next Studio overview navigation safety

Commit `dd2547d1c6516e04af9be7b81337d2befcbad103` applies the existing draft/pending guard to overview destinations and avoids clearing a draft on modified link clicks. See `frontend-platform/apps/studio/components/WorkspaceApp.tsx`, `VidelBot/tests/browser/next-navigation-safety.test.cjs` and `docs/WORKSPACE_NAVIGATION_SAFETY.md`. `npm run typecheck` and `npm run build` passed for both frontend workspaces; the complete `npm run test:next` Chromium suite passed against a synthetic API, including 320/390/1440px overview and pending-work checks. Modified clicks were dispatched with the browser default canceled, not validated as real new tabs. SPA history, real users, real Telegram, accessibility and deployment remain unverified.

## Astro preview dependency upgrade

Commit `3ebb5c7c3aa836006ec22913c58fdf307b8d758d` upgrades the Astro preview to Astro 7.4.12, `@astrojs/react` 7.1.9 and Vite 8.3.8, with locked sharp 0.35.5 and esbuild 0.28.2. It raises the frontend Node minimum to 22.23.4, adds a built-static-site browser test and a dedicated frontend build/audit workflow. Relevant files: `frontend-platform/package-lock.json`, `frontend-platform/apps/site/package.json`, `.github/workflows/frontend-platform.yml` and `VidelBot/tests/browser/astro-public-build.test.cjs`.

On Node 22.23.4, a fresh `npm ci`, both workspace typechecks and builds passed; `npm audit --json` reported **zero known vulnerabilities** for that lockfile at scan time. Chromium checked 14 static routes, theme behavior, small-screen navigation and standalone Studio fallback at 320/390/1440px; the full Next Studio suite also passed against a synthetic API. These are local tests, not production, live Telegram, real Mongo or physical-device validation. Registry advisories can change; dependency/licensing and deployment exposure reviews remain incomplete. No production configuration or data was changed. See `docs/OUTBOUND_DEPENDENCY_REVIEW.md`.

## Experimental exclusive clone profiles

Commit `08636cc3730cbac83f4661e8d0d537d3a243df59` adds an owner-only selector for a stopped clone, defaulting legacy records to File Store and preserving stored File Store data. The optional Group Management profile is deliberately limited to stateless help, group ID and permission-checked ban/unban; Music voice-chat playback is **not implemented**. The feature is disabled by default and requires an operator-verified single current worker; process-local locks do not make mixed deployments or all existing lifecycle writers safe. Files include `VidelBot/filestore/worker_bot/{engine,group_profile}.py`, `VidelBot/filestore/main_bot/plugins/clone_profiles.py`, `VidelBot/tests/test_clone_profiles.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

The complete offline backend suite passed **1152 tests**, with one Python-version warning. Tests use simulated Telegram and MongoDB, including a process-local concurrency test; live Telegram, real MongoDB concurrency, multi-process behavior and deployment have not been validated. See the document for stop uncertainty, old command menus, operational restrictions and remaining risks. No deployment or data migration was performed.

## Clone Group Management moderation expansion

Commit `46c2027df24cae0a087047b7f145a7b55cdda63f` expands the independent clone Group Management worker using the public Miss guides as behavioral references. It adds slash and dot command prefixes for ban/mute/kick variants, including timed, delete-reply and silent actions, plus message deletion and pin/unpin. It checks current Telegram actor/bot permissions and target status, protects admins/owners, handles uncertain results without retry, and retains the old `/gban` and `/gunban` aliases. See `VidelBot/filestore/worker_bot/group_profile.py`, `VidelBot/tests/test_clone_group_moderation.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md` for exact behavior and safety limits.

Final complete offline backend suite: **1210 passed**, one Python-version warning. WzGram filters ran with fake Telegram and mock MongoDB; no live Telegram or real Mongo concurrency was tested. The test environment used pip's legacy resolver and WzGram reinstall after removing Kurigram, so it does not establish a clean dependency-resolution result. Profile switching remains disabled by default and single-instance-only; this is not full feature parity, a voice-chat music implementation, or a production deployment.

## Clone group rules and text welcomes

Commit `9175f23f532b936a85f748eeb3f259d22b5fa9f1` adds the clone worker's `/rules`, `/setrules`, `/resetrules`, `/welcome`, `/setwelcome` and `/resetwelcome` with slash/dot prefixes. Configuration checks the current group administrator's change-info permission; rules and text greetings are scoped by both clone bot ID and group ID, with welcomes off by default and user-controlled content safely escaped. Existing File Store and main-bot group settings are not reused or removed. See `VidelBot/filestore/worker_bot/group_info.py`, `VidelBot/tests/test_clone_group_info.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md` for exact behavior and limitations.

The final offline backend suite passed **1232 tests**, with one Python-version warning. These use simulated Telegram and mock MongoDB; real Telegram, MongoDB concurrency, durable delivery and overlapping deployments remain unverified. The test environment used pip's legacy resolver and reinstated WzGram after removing Kurigram; this is not a clean dependency-resolution result. Profile switching stays default-off and subject to its single-instance constraint. No production deployment was performed.

## Clone setup mode selection

Commit `a524218a4483e498686d1c136917ec065190cb45` adds a private mode choice after token and channel verification, before clone registration or startup. New records save the selected File Store or eligible Group Management profile atomically with registration. Music is visibly unavailable, and Group Management retains the default-off single-instance restriction. A restored clone retains its previously saved mode and associated data; mode and token snapshots are included in the conditional restore. See `VidelBot/filestore/main_bot/plugins/create_bot.py`, `VidelBot/filestore/database/main_db.py`, `VidelBot/tests/test_clone_creation_profiles.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

The final offline backend suite passed **1254 tests**, with one Python-version warning. Tests use fake Telegram and mock MongoDB; no live Telegram onboarding, real MongoDB concurrency or deployment was validated. Selection expiry, duplicate-click handling, verification-stop tracking and lifecycle locks are process-local, not a distributed lease. A failed or interrupted operation can leave an uncertain registration or runtime; do not blindly retry. The existing credential helper still permits plaintext when no valid encryption key is configured. The test environment used pip's legacy resolver and WzGram reinstall after removing Kurigram, not a clean dependency-resolution test.

## Optional primary-bot premium button icons and music compatibility review

Commit `55829bd6b09374ff4fa745373e26433e16fce9ab` adds default-off, bot-ID-allowlisted custom emoji icons for matching callback/URL buttons on primary Bot API text sends and edits. Original labels/actions and explicit icons are retained; definite emoji-related Bot API bad requests retry without the automatic icons. It does not decorate clone workers or rich/ephemeral/MTProto paths. See `VidelBot/core/premium_icons.py`, `VidelBot/core/botapi.py`, `VidelBot/tests/test_premium_icons.py` and `docs/PREMIUM_BUTTON_ICONS.md` for eligibility and fallback limits.

Videl0 music was reviewed as a reference, not copied. A local offline `py-tgcalls==2.3.3` / WzGram 3.1.6 constructor probe failed on missing `GroupcallForbidden`; real playback, credential lifecycle and tenant isolation are not implemented. Music remains unavailable and no session string is requested. See `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Offline focused tests **54 passed** across premium icon, WzGram/richgram and Bot API tests; full backend suite **1258 passed**, one Python-version warning. Tests use fake Telegram and mock Mongo; no live emoji eligibility, voice chat, real Mongo concurrency, or deployment was tested. The local test environment uses the legacy pip resolver and test-only FFmpeg.

## Clone group public text notes

Commit `83b2e491a03839aaab9ea6abb05f9f935ceb6e48` adds independent, plain-text `/save`, `/get`, `/notes` and `/clear` commands (also dot-prefixed) to the Group Management worker, inspired by the [Miss notes guide](https://reference docs/docs/notes/). Notes are scoped by clone and group; group admins with change-info permission can save and clear, while group members can read them. The implementation bounds note count and size, escapes content and uses a random-version single-document CAS for concurrent changes. See `VidelBot/filestore/worker_bot/group_notes.py`, `group_profile.py`, `VidelBot/tests/test_clone_group_notes.py`, and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Focused offline group/profile tests **115 passed**; full backend tests **1268 passed**, one Python-version warning. Tests use fake Telegram and mock Mongo; real Telegram delivery and Mongo concurrency are unverified. Notes are public in the group, retained through profile switches and soft-deletion, and may appear in administrator backups. Restore or external writers can break CAS assumptions; do not restore concurrently with note updates. Attachments, hashtags and private/admin-only notes are not implemented. Experimental clone profiles remain disabled by default; Music remains unavailable.

## Group clone guide and bot permission snapshot

Commit `717d9f68ea4a33cf8543e6828ff6f106fe638655` replaces the Group Management clone's long private `/start` and group `/help` with an interactive read-only guide: home, moderation, messages, welcomes, notes and setup. Static callback pages only edit a bot-authored guide in a supported chat; they do not perform moderation actions. `/gcheck` / `.gcheck` inspects the current bot's group role and four reported admin permissions without changing anything. Unknown rights remain unknown; actor/target rights, bot privacy and update delivery are not checked. Existing commands and separate profile runtimes are retained. See `VidelBot/filestore/worker_bot/group_ui.py`, `group_profile.py`, `VidelBot/tests/test_clone_group_ui.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Final focused offline tests **126 passed**; full backend suite **1279 passed**, one Python-version warning. One earlier full-suite rerun was stopped after remaining at 84% with high CPU for over five minutes; a subsequent verbose full run completed successfully. Tests use fake Telegram and mock Mongo: live guide rendering, permissions, delivery and real Mongo concurrency remain unverified. The clone UI uses ordinary Unicode buttons; the existing opt-in premium icons are not enabled for clone WzGram paths. Music and other roadmap features remain unfinished.

## Clone group manual warning counters

Commit `17a539919f7544a28ec2501a8e6401fe775947fb` adds manual `/warn`, `/warns`, `/rmwarn` and `/resetwarn` (with dot-prefix and reply support) to the independent group worker, inspired by the [Miss warnings guide](https://reference docs/docs/moderation/warnings/). Counters are scoped by clone, group and user. Group admins with restrict-members rights manage counters and view others; a member can view their own. New warnings require verified eligible non-admin members; no automatic punishment, expiry, warning history or stored reasons are implemented. Reasons are escaped in the group response but remain in the Telegram command. See `VidelBot/filestore/worker_bot/group_warns.py`, `group_profile.py`, `group_ui.py`, `VidelBot/tests/test_clone_group_warns.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Single-document version CAS and a per-user message-ID watermark reject duplicate and older out-of-order changes; legitimate delayed commands may be skipped. Uncertain writes are not retried. Backup restore or other writers can invalidate version/watermark assumptions; records, including reset watermarks, survive profile switches and soft-deletion and can be backed up. Counters are capped per user but the total number of users with records is not capped. Focused offline tests **139 passed**; final full backend suite **1292 passed**, one Python-version warning. The tests include a BSON int64 round trip and mock conflict/replay cases, but use fake Telegram and mock Mongo; real Telegram and Mongo concurrency remain unverified. The local setup used the legacy pip resolver and test-only FFmpeg.

## Clone group text filters

Commit `3d0e229f1b22fe4e15054f63849de9902856116f` adds `/filter WORD TEXT`, `/filters` and `/stopfilter WORD` (also dot-prefixed) to the Group Management worker, independently inspired by the [Miss filters guide](https://reference docs/docs/filters/). Direct group admins with change-info rights can configure up to 25 plain-text keyword replies per clone/group. Replies are escaped and public; single-word whole-match only, with no phrases, attachments or formatting. A separate WzGram handler group preserves ordinary commands. See `VidelBot/filestore/worker_bot/group_filters.py`, `group_profile.py`, `group_ui.py`, `VidelBot/tests/test_clone_group_filters.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

The listener is best-effort and opt-in by saving a filter. Per-group read/reply throttles, a shared read token bucket, concurrency and memory caps, timeouts and process-local replay checks can skip messages. These controls are not distributed or durable and reset/evict; Telegram privacy mode can prevent delivery. In-flight replies can still finish after filter removal. Every eligible ordinary group message can incur a bounded settings lookup even where no filters are configured. Configuration updates use single-document version CAS; restore/external writers can break its assumptions. Responses are retained through profile switches and soft-deletion and can appear in administrator backups.

Focused offline tests **151 passed**; final full backend suite **1304 passed**, one Python-version warning. Tests use fake Telegram and mock Mongo; live delivery, real Mongo concurrency and production rollout remain unverified. The local setup used the legacy pip resolver and test-only FFmpeg.

## File Store record scoping and Next rename drafts

Implementation commit `d6427190c74b3ad87f753d5cf7a80db6a468342c` scopes action writes, deletes and final reads to the selected document's `_id`, workspace and file UID; physical alias detection now excludes only that document, rather than all colliding UIDs. Missing or unacknowledged results do not report success. Next File Studio asks before discarding a changed rename draft, restores focus on cancel, and retains drafts on declined navigation and failed requests. See `VidelBot/webapp/services_clone_files.py`, `VidelBot/webapp/db_models.py`, `VidelBot/tests/test_filestore_record_scope.py`, `frontend-platform/apps/studio/components/FileStudio.tsx` and `docs/WORKSPACE_NAVIGATION_SAFETY.md`.

Verification: focused File Store/backend suite **50 passed**, full backend suite **1318 passed**, one Python-version warning, with fake Telegram/mock Mongo and a test-only FFmpeg wheel; the test environment used pip's legacy resolver, not clean production dependency resolution. Both frontend typechecks and builds passed on Node 22.23.4. Five targeted Next Chromium suites passed using an in-memory synthetic API, including rename draft/focus at 320/390/1440px and pending/error behavior. The duplicate-UID and alias checks simulate missing indexes; they are not real Mongo concurrency tests. File/DB changes remain nontransactional, alias checks and filesystem operations remain racy, and browser history can bypass navigation guards. Real storage concurrency, physical devices, live Telegram, production and deployment were not validated.

## Next File Store list contract and sample disclosure

Commit `a12639d01ed22bc0ff94df38b24b308c528b2714` fixes a real API/Next mismatch: the list endpoint previously omitted sampling fields that the preview required. It fetches one extra record beyond its 2,000-record cap to report truncation; older or malformed sampling metadata renders with completeness unknown. The UI explains that database category/status filtering precedes the sample but search and sorting follow it. See `VidelBot/webapp/services_clone_files.py`, `frontend-platform/apps/studio/{lib/api.ts,components/FileStudio.tsx}`, `VidelBot/tests/test_webapp_saas.py` and the two `next-file-*.test.cjs` contract tests. A CI step now checks the Next File Store against actual local aiohttp routes with mock Mongo.

Verification: focused backend **51 passed**; full offline backend **1319 passed**, one Python-version warning, using fake Telegram, mock Mongo and test-only FFmpeg. Setup used pip's legacy resolver, so it is not clean production dependency-resolution evidence. Frontend typechecks and builds passed on Node 22.23.4. Five targeted synthetic Chromium suites passed, including old/current/malformed sampling responses at 320/390/1440px; an additional Chromium test passed twice against real local Python routes with a synthetic signed login, mock Mongo and temporary disk. CI was added but its remote result is not yet established. This is not real Mongo concurrency, live Telegram, physical-device or production validation; sample membership and pages can change and matching files outside the sample can be missed. No deployment or data migration occurred.

## Analytics UTC bucket accuracy

Commit `0672218c5df5548fe0aa9138edeaf53a28e93324` fixes rolling analytics periods that previously counted a record while omitting its final UTC date from the chart and CSV. Rolling and comparison intervals are half-open; every overlapping UTC date is represented, with partial first/last dates. Custom date ranges now require valid ordered ISO dates spanning 1–365 days instead of silently falling back or truncating. The Next UI explains partial dates and warns about older backends; the legacy UI no longer calls a rolling 24-hour window “Today.” See `VidelBot/webapp/services_clone_files.py`, `VidelBot/tests/test_analytics_time_windows.py`, `frontend-platform/apps/studio/components/AnalyticsStudio.tsx` and `docs/ANALYTICS_TIME_WINDOWS.md` for exact behavior and compatibility changes.

Focused backend tests **50 passed**; final full offline backend **1332 passed**, one Python-version warning. An earlier quiet full-suite run stalled at 86% and was stopped; the subsequent verbose run and final verbose rerun passed, without establishing the cause. Tests used fake Telegram, mock Mongo, test-only FFmpeg and pip's legacy resolver. Astro/Next typechecks and builds passed; synthetic analytics and compact-table Chromium tests passed, including older-backend warning at representative widths. The combined local aiohttp/Next mock-Mongo browser test verified a current-day upload in chart and CSV before the final equivalent ISO date-formatting refinement; CI reruns the expanded test. Sampling, separate non-snapshot reads, mixed-version CSV requests, real Mongo concurrency, live Telegram, physical devices and production remain unverified. No deployment or data migration occurred.

## Next Analytics custom UTC date ranges

Commit `61e624f8f583c41b2663130c98733f518b5e767b` adds inclusive 1–365-day custom UTC filtering to the Next preview, using the existing workspace analytics JSON and CSV routes. It validates dates, guards unapplied filter drafts, checks the returned UTC date sequence and requires a new backend `X-Videl-Analytics-Contract: utc-range-v1` header before downloading a custom CSV. Old or mixed-worker responses fail closed for custom ranges/exports; rolling presets retain backward compatibility. Large daily charts scroll inside the panel on narrow screens. See `frontend-platform/apps/studio/components/AnalyticsStudio.tsx`, `VidelBot/webapp/api_routes.py`, `VidelBot/tests/browser/next-analytics-custom.test.cjs` and `docs/ANALYTICS_TIME_WINDOWS.md`.

Verification: focused backend **50 passed** and full offline backend **1332 passed**, one Python-version warning, using fake Telegram, mock Mongo, test-only FFmpeg and pip's legacy resolver. Both frontend typechecks and builds passed on Node 22.23.4. Synthetic Chromium checked date validation, guarded drafts, old/mixed backend behavior, 365-day layout and CSV at 320/390/1440px; related analytics, table and navigation checks passed. A separate Chromium check used actual local aiohttp routes, signed synthetic login, mock Mongo and temporary disk to select a custom date and download its CSV. This does not establish real Mongo concurrency, physical-device behavior, live Telegram or production. File metrics remain sampled/non-snapshot, and separate chart/CSV requests can differ. No deployment or data migration occurred.

## Next shared inbox reviewed read state

Commit `c32034708d097f12eae2f9477a4cda44709608ef` adds a separate workspace/logs-scoped notification read endpoint with expected-state checks, selected-document identity, acknowledgement checks and duplicate-ID rejection. The Next inbox advertises/gates the capability, represents missing read state as unavailable, and requires refresh after uncertain/conflicting updates. Explicit mark-all remains workspace-wide and includes new arrivals; it is not an atomic snapshot. Old clients and the old unconditional endpoint remain available. See `VidelBot/webapp/api_routes.py`, `frontend-platform/apps/studio/components/NotificationStudio.tsx`, `VidelBot/tests/test_webapp_saas.py` and `docs/NOTIFICATION_READ_SAFETY.md` for mixed-version, ABA, duplicate-insert and legacy-writer limitations.

Focused backend **42 passed**; full offline backend **1336 passed**, one Python-version warning. Tests used fake Telegram/mock Mongo, test-only FFmpeg and pip's legacy resolver. Astro/Next typechecks and builds passed. Synthetic Chromium covered old/mixed workers, unknown states, pending/conflicts, workspace-wide mark-all and representative widths; a local aiohttp/Next browser test also changed a synthetic team notification using mock Mongo and temporary disk. No real Mongo concurrency, live Telegram, physical-device tests or production changes were made. The prior PR's native-tools CI install timed out (exit 124); detailed logs returned EOF and an attempted GitHub rerun was rejected, so its cause was not established.

## Clone token verification race safeguards

Commit `d9dfb3a3704c1e3f5ae8b6d5760c1a00abe31c1a` claims the token-validation step in the current process before awaiting Telegram or the clone registry. It ties manual and managed-bot results to the original wizard, preventing a cancelled or replaced setup from being revived and blocking competing validation submissions in one process. Managed watcher/proof paths additionally recheck the pending username. Validation/lookup exceptions are reported without their text. See `VidelBot/filestore/main_bot/plugins/create_bot.py`, `managed_bots.py`, `VidelBot/tests/test_clone_creation_profiles.py`, and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Final focused offline tests: **105 passed**. Full offline suite: **1310 passed, 33 skipped**, one Python-version warning; native FFmpeg was unavailable, accounting for the skipped media tests. Tests use fake Telegram and mock MongoDB; pip's legacy resolver was used, followed by WzGram reinstall after Kurigram removal. This does not validate live Telegram, Mongo concurrency, complete managed-bot ownership/proof behavior, mixed workers, durable session cleanup or deployment. No files in `VidelBot/filestore/worker_bot/` were changed. Separate Group Management worker integration and Music remain open; see `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

## Clone controller separation investigation

Commit `4e02828f7a225d1551b29fa0234afa7ecaa59af3` adds a standard-library, read-only AST import inventory and CI unit tests for planning a future shared-controller migration. It finds direct/constant-string application imports of the current clone engine and group modules without loading application code; its report identifies parse/read failures and explicitly notes that dynamic/indirect callers can be missed. See `scripts/audit_clone_controller.py`, `scripts/tests/test_audit_clone_controller.py` and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Verification: **4 standard-library unit tests passed**, and the inventory completed with no parse errors; `git diff --check` passed. No file in `VidelBot/filestore/worker_bot/` was changed, no new controller/receiver was started, and no migration or deployment was performed. The separate group runtime is still not wired; real Telegram, MongoDB, concurrency and worker-switch behavior remain unverified. At preceding PR head `ea2f166`, Python and frontend CI passed while Ubuntu native package installation timed out with exit 124; detailed logs were inaccessible and the cause remains unknown. See `docs/CI_NATIVE_TOOLS.md`.

## Primary bot guest/guardian routing and managed rotation safeguards

Commit `5fa66edd006006f800bccce54d958cfeeabf49a7` adds primary-bot WzGram guest introductions and guardian manual-review queue attempts through the existing dispatcher, with bounded process-local guards. Guardian query updates are separated from ordinary join-request and force-sub handlers; no automatic approve/decline or guest commands were added. Owner `/botapi` diagnostics distinguish reported capability from delivery. Managed token rotation now has private expiring one-use confirmation, explicit default-off operator opt-in and single-instance gate, valid encryption and bot-ID checks, a direct outgoing Bot API call, encrypted conditional Mongo update, uncertainty fences and manual restart guidance. See `VidelBot/core/guest_modes.py`, `VidelBot/filestore/main_bot/plugins/managed_bots.py`, `VidelBot/tests/test_guest_guard_modes.py`, `VidelBot/tests/test_managed_rotation_safety.py` and `docs/TELEGRAM_BOT_MODES.md`.

Verification: final full backend **1334 passed, 33 skipped, 1 warning** with fake Telegram/mock Mongo, unavailable native FFmpeg, pip's legacy resolver and WzGram reinstalled after Kurigram removal; controller inventory **4 passed**. These tests are not live Telegram, query-deadline, real Mongo concurrency, multiworker, production or deployment validation. Rotation's fences are process-local and disappear on restart; the gate is not a distributed lease. Guardian queue attempts can fail or be skipped and do not constitute full protection. BotFather toggles alone do not prove delivery. No files in `VidelBot/filestore/worker_bot/` changed; clone guardian behavior, separate Group Management runtime and Music remain unfinished.

## Managed token rotation reservation

Commit `aa66ee5786b0e2157d733c10e41e3165072d3db7` adds a non-expiring, non-secret reservation to the clone registry before a managed-token rotation. Conditional writes request majority+journal acknowledgement; the matching reservation is removed atomically with the encrypted token save. Ambiguous reservation or Telegram/save outcomes fail closed in the current process, and a retained marker blocks this version after restart. See `VidelBot/filestore/main_bot/plugins/managed_bots.py`, `VidelBot/tests/test_managed_rotation_safety.py` and `docs/TELEGRAM_BOT_MODES.md` for recovery and limitations.

Verification: focused offline tests **102 passed**; full backend **1343 passed, 33 skipped, 1 warning**, plus **4** controller-inventory tests. Tests used fake Telegram and mock Mongo; a local Motor construction check confirmed the requested write concern configuration but did not connect to a MongoDB server. Dependencies were installed with pip's legacy resolver, and WzGram was reinstalled after Kurigram removal; native FFmpeg was unavailable. Real Mongo write-concern/failover, Telegram, mixed-worker and deployment behavior remain unverified. An absent reservation is not proof that a rotation did not occur, and the reservation is not a shared lifecycle lease. Rotation remains default-off; no File Store worker files were changed.

## Next personal settings and navigation draft safety

Commit `7ecbc0b89ec29018e1ce54de3ce6cdd7241d0a57` keeps account-scoped personal-settings drafts and pending saves guarded when the selected workspace changes. Workspace creation is blocked while a draft/save is reported, and preferences are temporarily disabled during creation. Guarded SPA navigation no longer drops the warning merely because a click was approved; it stays until the destination renders. Added the settings and navigation browser tests to Python CI using the separate synthetic API fixture. See `frontend-platform/apps/studio/components/{WorkspaceApp,PersonalSettings}.tsx`, `VidelBot/tests/browser/next-{settings,navigation-safety}.test.cjs` and `docs/WORKSPACE_NAVIGATION_SAFETY.md`.

Verification: Astro and Next typechecks/builds passed on Node 22.23.4; `npm audit --audit-level=high` reported zero known vulnerabilities at the time. Seven synthetic Chromium suites passed: settings, navigation safety, page finder, preview, theme, File Store rename safety and Studios. Draft preservation was checked at 320/390/1440px; pending saves, workspace-creation overlap and a delayed Next route response were also exercised. A first local run using `127.0.0.1` was blocked by Next dev-origin policy; using `localhost` passed and CI is configured accordingly. These tests use an in-memory synthetic API and headless Chromium, not real Telegram/Mongo, physical devices, browser-history interception or all routing failures. No backend or File Store worker files changed, and no production deployment was performed. Remote CI for this commit remains to be observed.

## `/clone` Telegram creation choice

Commit `c79b1a85b74114d8f97db1ae941e3e5beb9082be` adds **Create a bot with Telegram** to the primary `/clone` hub only when a fresh, bounded Bot API `getMe` confirms the configured bot's capability; manual token setup remains available. The shortcut rechecks eligibility, limits, cooldown and capability; a failed/unknown check falls back to the manual prompt. The user still confirms creation in Telegram and completes channel and profile setup. Private-chat checks, process-local entry claims and stale/canceled-wizard checks reduce duplicate or late setup actions; in-flight registration is not cleared by `/clone` or `/cancel`. See `VidelBot/core/menus.py`, `VidelBot/filestore/main_bot/plugins/{create_bot,managed_bots}.py`, `VidelBot/tests/test_clone_telegram_creation.py` and `docs/TELEGRAM_BOT_MODES.md`.

Verification: focused offline tests **181 passed**; full backend **1362 passed, 33 skipped, 1 warning**, plus **4** controller-inventory tests. Tests used fake Telegram/mock Mongo; pip's legacy resolver was used and WzGram reinstalled after removing Kurigram. Native FFmpeg was unavailable. No live Telegram, real MongoDB, multiworker, complete managed ownership or proof-poller behavior was validated; capability flags do not prove creation or a running worker. No files in `VidelBot/filestore/worker_bot/` changed, and no deployment was performed.

### Managed-clone creator confirmation

Commit `fb05adb` replaces automatic suggested-username token retrieval and the renamed-bot child update poller with a creator-bearing managed-bot update followed by a private, one-use, expiring user confirmation. The confirmed candidate's bot ID must match both the retrieved token prefix and token-validation result. The in-process wizard claims the retrieval before awaiting, rejects stale/cancelled confirmations, bounds token retrieval, and preserves manual-token onboarding. See `VidelBot/filestore/main_bot/plugins/managed_bots.py`, `create_bot.py`, `VidelBot/tests/test_managed_creation_confirmation.py`, and `docs/TELEGRAM_BOT_MODES.md`.

Verification: focused offline suites **113 passed** before the final additional race test; the full backend suite including that test passed **1364 passed, 33 skipped, 1 warning**. The controller inventory passed **4 tests** via unittest; an initial pytest invocation of that standalone inventory could not import the unrelated repository-root package because `orjson` was missing. Compileall and `git diff --check` passed. Tests used fake Telegram/mock MongoDB and WzGram parser objects, not live Telegram or real MongoDB. The update is not tied to a particular creation link, user confirmation is not independent ownership proof, and expiration/claims are process-local; old or multiple workers and missed or delayed updates remain unresolved. No worker-folder files changed, and no deployment was performed.

### Attempt-scoped managed creation controls

Commit `1b39c7d6e5f81b630d267916760b2745d7246a18` binds the managed-creation link, candidate, timeout and retrieval-failure manual-token/cancel buttons to a random in-process attempt nonce. Controls reject stale attempts, unrelated users/chats and advanced wizard steps; the manual path still performs the existing creation eligibility checks. Token retrieval now rechecks the wizard after callback acknowledgement and inside the scheduled retrieval task. Current-attempt cancellation also remains available during verification. See `VidelBot/filestore/main_bot/plugins/managed_bots.py`, the two managed-creation test modules, and `docs/TELEGRAM_BOT_MODES.md`.

Offline verification: **120 focused tests passed** before the final additional scheduling-race test; **1371 passed, 33 skipped, 1 warning** in the full backend suite, including that test. The read-only controller inventory passed **4 tests**, compileall and `git diff --check` passed. Tests use fake Telegram and mock MongoDB; dependencies were installed with pip's legacy resolver and WzGram reinstalled after Kurigram removal. This is not live Telegram or real MongoDB validation. Claims are process-local; an already-sent Telegram request or message edit cannot be recalled, and generic controls elsewhere or on pre-upgrade messages remain an open task. No File Store worker-folder files changed; no deployment or merge was performed.

### Stage-scoped clone creation controls

Commit `0003fc5194e05c61fe272772768493b2b125c37d` scopes new manual-token, channel and mode-selection Cancel buttons to the current process-local wizard and stage. The Telegram-create button on the manual prompt is also scoped, and opening managed creation invalidates the prior manual controls. Old unscoped `cancel_creation` and `managed_new` buttons fail closed with guidance rather than acting on a newer wizard. Current cancellation still clears pending credentials and profile timers and cannot cancel an in-progress registration. See `VidelBot/filestore/main_bot/plugins/create_bot.py`, `managed_bots.py`, `VidelBot/tests/test_clone_creation_controls.py`, and `docs/TELEGRAM_CLONE_REGISTRATION_SAFETY.md`.

Verification: **128 focused tests passed**; the full offline backend suite passed **1378 tests, 33 skipped, 1 warning**. The read-only controller inventory passed **4 tests**; compileall and `git diff --check` passed. Tests used fake Telegram and mock MongoDB; dependencies used pip's legacy resolver and WzGram reinstall after Kurigram removal. Live Telegram, real MongoDB, multi-worker behavior and already-sent edits remain unverified. Generic navigation such as Back to Menu can still clear a different setup; older workers still accept legacy buttons. No File Store worker-folder files changed and no production deployment or merge was performed.

### Restored clone card and creation-method choice

Commit `9a069af6bb9ebcf3cde86f20c5c2f00d44dec2e2` restores the prior FileStore-style small-caps clone card and original button arrangement. **Create Bot** now opens a separate choice with **Paste a token** and, only after a fresh matching capability check, **Create a bot with Telegram**. A second capability check occurs before opening the Telegram link; manual setup remains available if it fails. The choice and manual-prompt controls remain process-local and stage-scoped, and a delayed capability result cannot override a newer manual selection. Existing eligibility, channel and mode steps remain in place. See `VidelBot/core/menus.py`, `core/texts.py`, `filestore/main_bot/plugins/create_bot.py`, `managed_bots.py`, and `VidelBot/tests/test_clone_telegram_creation.py`.

Verification: **132 focused tests passed**; full offline backend suite passed **1382, with 33 skipped** without native media tools, and **1415 passed** with the hash-pinned CI-only FFmpeg/ffprobe binaries (one warning each). The read-only controller inventory passed **4 tests**, compileall and `git diff --check` passed. Tests use fake Telegram and mock MongoDB; no live Telegram or real MongoDB validation was performed. A delayed Telegram edit, mixed-version workers, generic navigation and cross-process races remain unresolved. The File Store worker folder was untouched; no deployment or merge was performed.

### Clone navigation preserves active setup

Commit `293336490325a7647f051f532bfe1a60632bebfd` prevents generic Home, Back to Menu, My Bots, dashboard and Create Bot callbacks from silently discarding a different active setup or bot-setting prompt in the current process. The user is directed to continue or use `/cancel`; existing settings prompts whose generic dashboard button was labelled Cancel now require `/cancel`. My Bots remains available during an in-progress registration without removing its state, while the dashboard and another creation are blocked. List/dashboard reads recheck for a setup started during the lookup. The managed-flow manual fallback is tied to its exact prior state. See `VidelBot/core/menus.py`, `filestore/main_bot/plugins/{create_bot,managed_bots,my_bots}.py`, and `VidelBot/tests/test_clone_navigation_safety.py`.

Offline verification: **218 focused tests passed**; the full backend suite passed **1445 tests, 1 warning** with the hash-pinned CI-only FFmpeg/ffprobe binaries. The read-only controller inventory passed **4 tests**; compileall and `git diff --check` passed. Tests use fake Telegram and mock MongoDB; no live Telegram or real MongoDB validation was performed. `/start` and `/clone` commands, other dashboard actions, edits already in flight, mixed workers and cross-process state writers remain outside this guard. No files in the File Store worker folder changed; no merge or production deployment was performed.

## Next File Store clamped-page navigation and sample labels

Commit `d563f948732245a920aa283a68c10a8b1934e171` makes Previous/Next use the page actually returned by the server, including after concurrent changes clamp a requested page, and rejects invalid page metadata instead of navigating from it. The pagination controls have a named navigation landmark and page announcement. File counts, sizes and empty results are explicitly labeled as sample-based, including with old or malformed sampling metadata. See `frontend-platform/apps/studio/{components/FileStudio.tsx,lib/api.ts}`, `VidelBot/tests/browser/next-file-{pagination,sampling,filters,rename-safety,backend}.test.cjs` and `.github/workflows/ci.yml`.

Verification: both frontend typechecks and builds passed on Node 22.23.4; `npm audit` reported zero vulnerabilities at the time of the scan. Synthetic Chromium pagination, sampling, filter and rename checks passed at 320/390/1440px (plus a pending-rename case). A separate Chromium check passed against local aiohttp routes, mock Mongo and temporary storage. The new pagination and sampling suites were added to CI; their remote results are not yet known. These checks do not prove real Mongo concurrency, live Telegram, physical devices or production behavior. Samples can still shift, miss records and are not snapshots; indexed server-side searching and pagination remain open. No clone creation or File Store worker code was changed, and no deployment or data migration was performed.

## Next shared inbox filter recovery

Commit `b7504398a5af1e52abd2b97146db654274980b22` retains and visibly labels a selected notification category when it is absent from refreshed loaded records, instead of letting the select appear to show all categories while a hidden filter remains active. Users can clear search, status and category together. The loaded count distinguishes a list-read failure from an empty successful list, and an uncertain write preserves the last successful list while existing write safeguards remain in effect. See `frontend-platform/apps/studio/{components/NotificationStudio.tsx,app/globals.css}`, `VidelBot/tests/browser/next-notification-filters.test.cjs`, and `docs/NOTIFICATION_READ_SAFETY.md`.

Verification: Astro and Next typechecks and builds passed on Node 22.23.4; npm audit reported zero vulnerabilities at the time of the scan. Synthetic Chromium filter recovery, read-state safety and library/inbox suites passed at 320/390/1440px; the new suite also covers a workspace switch and a failed write against an empty loaded list. The filter and read-safety suites were added to CI, but their remote result is not yet known. Tests do not establish real MongoDB concurrency, live Telegram, physical-device or production behavior. The inbox still loads at most 80 records and filters only that list; mark-all still affects the workspace beyond the filter and is not a reviewed snapshot. No clone creation, File Store worker, production deployment or data migration changes were made.

## Telegram user information and bot-first priority

Commit `6a3a0d2d4709e22e920aefda6d91b802e24351cf` expands the normal `/info` user snapshot with Telegram-returned verification and account flags, reports unknown values as unavailable, validates the resolved ID, escapes bounded names when constructing the mention, and replaces raw lookup exception text with a generic error. The optional user widget now reads WzGram's nested verification fields too, with compatibility for older direct fields. It does not request phone numbers or private messages. Existing user info requested in a group remains visible there; the optional widget remains DM-only and can still be forwarded. Group `/info` membership rules and the File Store worker are unchanged. See `VidelBot/core/{tools,telegram_profile}.py`, `VidelBot/plugins/widget/details.py` and `VidelBot/tests/test_info_profile_safety.py`.

Verification: focused offline tests **36 passed**, full offline backend suite **1457 passed**, one Python-version warning, using fake Telegram, mock Mongo and pinned CI-only FFmpeg binaries; the test environment used pip's legacy resolver, not evidence of clean production dependency resolution. Clone-controller inventory **4 passed**; Python compilation and `git diff --check` passed. These checks do not establish live Telegram, real MongoDB concurrency or production behavior. The user requested scheduling the webapp rewrite last; `TODO.md` records that ordering without closing outstanding web/security blockers. No merge, deployment, data migration or protected worker-folder change was made.

At prior PR head `a705969`, the frontend check passed, while Python CI failed in its local-backend browser step and native CI failed in native-tool installation. GitHub log downloads returned EOF, so the causes could not be verified; neither failure should be described as fixed or attributed to a particular error without logs. New commit checks were not yet available at documentation time.

## Guardian assignment check and guest entry point

Commit `e6fdba75be8395a5082f319c9be0f2ee41dd3354` adds private `/guardcheck <group/channel ID or @username>` on the primary bot. It verifies the requester is a directly identified administrator of the resolved chat and reports the observed guard assignment only when Telegram returns a valid bot ID; absent values remain unknown. It discloses this process's queue setting, not protection, and does not mutate chat configuration or applicants. Guest introductions optionally include a URL button using the primary client's syntactically validated cached username; username changes/reassignment and live delivery remain unverified. Guest and guardian local replay keys normalize numeric query IDs. No guest content or query ID is placed in the link, and no second receiver was added. See `VidelBot/core/guest_modes.py`, `VidelBot/tests/test_guest_guard_modes.py` and `docs/TELEGRAM_BOT_MODES.md`.

Verification: focused guest/guardian and existing clone group suites **148 passed**, full offline backend suite **1479 passed**, one Python-version warning, with fake Telegram, mock Mongo and CI-only pinned FFmpeg; pip's legacy resolver was used. Controller inventory **4 passed**; compilation and `git diff --check` passed. This does not establish real Telegram assignment or query behavior, rights, privacy, delivery, queue outcomes, real Mongo concurrency or production readiness. Existing group worker files were not edited and separate-worker migration remains open. A deliberately unsupported PyTgCalls 3.0.0/ntgcalls 2.2.5 offline probe failed before the WzGram adapter; it is not evidence of compatibility with a supported native dependency. Music playback and session collection remain unavailable. No merge, production deployment or data migration occurred.

At prior PR head `bd24f1c`, GitHub Python CI failed during its synthetic workspace-draft browser step, while native and frontend jobs passed; job-log retrieval returned EOF, so the failure cause is unknown. New commit checks were not yet available at documentation time.

## Guard diagnostics: rights and bounded lookups

Commit `e72ff3fca5106006df024eb4791be7c3dfda2248` extends the primary bot's private, admin-verified `/guardcheck` with a separate observed bot-membership and invite-users permission check. Missing/malformed privileges and failed bot lookups are shown as unavailable; none of these observations proves that a group is protected or queries are delivered. A per-caller cooldown, bounded concurrent checks and global start limit limit diagnostic requests independently of guardian-query capacity; these are process-local, not distributed, and are lost on restart. No applicant is approved or declined and no group setting changes. See `VidelBot/core/guest_modes.py`, `VidelBot/tests/test_guest_guard_modes.py`, and `docs/TELEGRAM_BOT_MODES.md`.

Verification: **45** focused fake-Telegram tests and **1491** full offline backend tests passed, one Python-version warning, with mock Mongo and CI-only pinned FFmpeg. The environment used pip's legacy resolver, not clean production dependency-resolution evidence. Controller inventory **4 passed**; compilation and `git diff --check` passed. Telegram rights, query delivery, cancellation/transport timing, real Mongo, multi-process limits and production remain unverified. No File Store worker files, clone creation, webapp, deployment or data were changed.

At preceding PR head `1a39ba1`, GitHub Python CI failed during the synthetic workspace-draft browser step and native CI failed during native-tool installation; frontend CI passed. Detailed job logs returned EOF, so the causes remain unknown. New commit checks were not yet available at documentation time.

## Owner clone health reporting and repair safeguards

Commit `7cbd6b2d8d4aa4fb44f6bbf1b87be553478c7be3` makes `/check` describe local-process observations rather than global runtime status, verifies returned bot IDs, omits raw exceptions/untrusted identifiers, bounds displayed examples and reports invalid or changed records as unknown. On explicitly requested `/check fix`, a changed observed client or unconfirmed stop aborts the remaining repair instead of running watchdog recovery; uncertain errors report possible partial effects. The existing watchdog invocation remains fleet-wide and its reported count is not independently verified. The pre-stop check and stop are not atomic, other lifecycle writers and old/mixed workers can race, and automatic watchdog behavior is unchanged. See `VidelBot/filestore/main_bot/plugins/owner_cmds.py`, `VidelBot/tests/test_clone_health_report.py` and `docs/CLONE_HEALTH_DIAGNOSTICS.md`.

Verification: focused clone, creation-navigation, profile and guardian tests **119 passed**, and the full offline backend suite **1503 passed**, one Python-version warning, using fake Telegram, mock Mongo and pinned CI-only FFmpeg. The environment used pip's legacy resolver, not clean production dependency resolution. Controller inventory **4 passed**; compilation and `git diff --check` passed. Real Telegram, real MongoDB, cancellation/transport behavior, distributed ownership and production recovery remain unverified. No protected File Store worker file or creation flow was changed; no deployment, merge or data migration occurred. At previous head `ea26de9`, frontend CI passed and Python/native checks were still pending when observed; new commit checks were not yet available.

## Owner clone registry directory

Commit `f2c5f200e4b9bd932c8b133236d7ebce50780846` improves private owner `/clonestats` (`/fsstats`) and `/bots [page]` with profile-aware registry counts, bounded display pages and explicit process-local client observations. Reads project only required Mongo fields; invalid records and failure states are not silently presented as an empty fleet. Existing records and the protected File Store worker are unchanged. See `VidelBot/filestore/main_bot/plugins/owner_cmds.py`, `VidelBot/filestore/database/main_db.py`, `VidelBot/tests/test_clone_owner_directory.py` and `docs/CLONE_OWNER_DIRECTORY.md`.

Verification: focused owner directory and telemetry tests **34 passed**; complete offline backend suite **1489 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. Fake Telegram and mock MongoDB only; no live service or production deployment. The projected registry read remains unbounded and pagination is not a snapshot. Music remains unsupported; see the linked documentation and TODO for limitations.

## Safer clone idle-notice reactivation

Commit `3551cb7c0392e82cf4b76d04726b8cb368f826dd` hardens the existing `cl_on` reactivation action for File Store and Group Management records: a directly identified owner in private chat may start an explicitly inactive supported clone, and the active marker is updated only if key registry fields still match. Failures are reported as uncertain without disclosing exception text or automatically retrying. Local client presence is not represented as verified availability. See `VidelBot/filestore/main_bot/plugins/clone_lifecycle.py`, `VidelBot/filestore/database/main_db.py`, `VidelBot/tests/test_clone_reactivation_safety.py`, `VidelBot/tests/test_phase10.py` and `docs/CLONE_REACTIVATION_SAFETY.md`.

Verification: focused lifecycle/profile/registration suite **78 passed** before the final identity regression; full backend **1512 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. Tests use fake Telegram and mock MongoDB. Starting and the database update are not atomic, other lifecycle writers and multi-process behavior are not fenced, and live Telegram and real MongoDB were not tested. The protected File Store worker folder was not changed in this work; no deployment was performed.

## Group clone dashboard and BSON ID compatibility

Commit `273ff0ef36a2603960c329d286a3c233dacd98b7` adds a private, owner-only Group Management clone dashboard with group setup guidance, saved-state and process-local client observations, a validated-username Telegram group-add link and existing lifecycle/profile controls. Unsupported profiles get a limited view; File Store remains on its existing dashboard. This is a presentation change, not a lifecycle fence or authorization for old buttons. See `VidelBot/filestore/main_bot/plugins/my_bots.py` and `docs/CLONE_GROUP_DASHBOARD.md`.

The same commit fixes a compatibility error introduced in earlier owner reports and idle reactivation: PyMongo's decoded `bson.int64.Int64` values are now accepted for registry bot/owner IDs in the affected paths, without accepting booleans or out-of-range values. Tests include real BSON encoding/decoding, with fake Telegram and mock MongoDB; they do not establish real database concurrency or Telegram link behavior. See `VidelBot/filestore/utils/registry_ids.py` and `VidelBot/tests/test_clone_bson_ids.py`.

Verification: focused dashboard, BSON, navigation, reactivation, diagnostics, lifecycle and profile tests **149 passed**; complete offline backend **1535 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. No live Telegram/Mongo testing or deployment was performed. The File Store worker folder and clone creation flow were unchanged. Music remains unavailable; other ID validators and lifecycle races remain on TODO.

## Controller-side group clone setup check

Commit `5987e9c8a9740f81f01914cbafa9e25c549ce802` adds the private primary-bot `/clonegroupcheck BOT_ID GROUP_ID` diagnostic and links to it from the Group Management dashboard. It uses an existing local clone client to report a group administrator/clone owner's and the clone's observed moderation-related rights; authorization and identity are rechecked, errors are generic, and no group settings are changed. See `VidelBot/filestore/main_bot/plugins/group_clone_check.py`, `VidelBot/tests/test_group_clone_check.py` and `docs/GROUP_CLONE_SETUP_CHECK.md`. It does not copy the existing `group_mod` plugin, introduce a receiver, or modify the protected File Store worker folder. The current group profile still uses the existing shared engine; separation remains unfinished.

Verification: focused group-clone, dashboard, BSON, group UI, guest/guard and command tests **181 passed**; complete offline backend **1572 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. Fake Telegram/mock Mongo only; no live group, real MongoDB concurrency or multi-worker validation. Rights and ownership checks are snapshots, not an atomic fence; no deployment was performed.

## Idle clone sweep uncertainty safeguards

Commit `cbf5b4118063e792797de09c34b5d09cc250e2ad` changes the existing idle sweep for File Store and Group Management clones to require a matching local client and registry snapshot, an explicitly confirmed local stop and an acknowledged conditional inactive update before sending a deactivation notice. Unknown plan lookups no longer fall back to a shorter timeout. Ambiguous stops or writes are held in the current process without automatic repeat; the bounded hold capacity fails closed. See `VidelBot/filestore/main_bot/plugins/clone_lifecycle.py`, `VidelBot/filestore/database/main_db.py`, `VidelBot/tests/test_clone_idle_sweep_safety.py` and `docs/CLONE_IDLE_SWEEP_SAFETY.md`.

Verification: focused lifecycle, profile, reactivation and health tests **105 passed**; complete offline backend **1600 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. Fake clients and mock MongoDB with a BSON round trip only. Holds disappear on restart and are not observed by other workers, watchdog or manual actions; stop and database update are not atomic. No live Telegram/real Mongo concurrency test or deployment was performed. The File Store worker folder and the primary Group Mode plugin were not changed or copied.

## Encoder command admission and validation

Commit `023213f56b6fcccb6f85d843bb085ef70cd56231` resolves the Encoder plan before duplicate and per-user limit checks, removes the one-second post-submission sleep, and validates `/sample`, `/screens`, and timestamp arguments before queueing or downloading. Non-finite/overflowing timestamps are rejected; sample lengths clamp to 5–120 seconds and screenshot counts to 1–10. See `VidelBot/VideoEncoder/plugins/encode.py`, `VidelBot/VideoEncoder/utils/tasks.py`, `VidelBot/VideoEncoder/utils/ffcmd.py`, `VidelBot/tests/test_encoder_admission_validation.py`, and `docs/ENCODER_COMMAND_ADMISSION.md`.

Verification: focused Encoder tests **134 passed, 24 skipped**; complete offline backend **1614 passed, 33 skipped**, one Python-version warning; shared-controller inventory **4 passed**; compile and diff checks passed. Fake Telegram/mock Mongo only. Admission is process-local, not a multi-process fence; no live Telegram, real MongoDB concurrency, or end-to-end FFmpeg benchmark was performed. The File Store worker folder and primary Group Mode plugin were not changed or copied.

## Encoder probe speed (4133378)

Cached successful `ffprobe` summaries by path/mtime/size with bounded TTL, parallel mux/merge probing, and one-probe upload metadata. Focused tests passed 166 with 26 skipped; full backend passed 1619 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Fake-probe/mock evidence only; no real FFmpeg benchmark, live Telegram, real MongoDB, or multi-process proof. Protected worker and Group Mode plugin untouched.

## Encoder screenshot batching (93cf483)

`/screens` now captures all requested frames in one ffmpeg process with one fast-seek input per timestamp, falling back per missing frame to the previous command and preserving order. The single process remains attached to the job registry for pause/cancel. Focused tests passed 102 with 11 skipped; full backend passed 1623 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Real static FFmpeg batch capture was verified locally; no live Telegram, real MongoDB, multi-process, or timing benchmark proof. Protected worker and Group Mode plugin untouched.

## Encoder probe reuse for audio/subtitle checks (a18ee17)

`/af` audio selection and subtitle extraction now reuse the cached probe summary instead of separate `ffprobe` calls for audio/subtitle streams. Bitmap first-subtitle rejection is preserved using codec name/tag. Focused tests passed 137 with 11 skipped; full backend passed 1627 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Fake-probe/mock evidence only; no live Telegram, real MongoDB, multi-process, or timing benchmark proof. Protected worker and Group Mode plugin untouched.

## Group Mode read-only setup check (71ffd38)

Added admin-only `/gcheck` to the main `group_mod` plugin: automation state plus a live snapshot of this bot's restrict/delete/pin/change-info/invite rights as granted, missing, or unknown. It performs no moderation and changes no settings. Focused group/security tests passed 20; full backend passed 1629 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Fake-client/mock evidence only; no live Telegram, real MongoDB, or multi-process proof. Clone worker untouched and the Group Mode plugin was not copied into it.

## Encoder overload admission guards (1c5bcd1)

Added a global Encoder queue cap (`ENC_MAX_QUEUE_TOTAL`, default 50) and a memory-overload admission guard: when RAM is at/above `MEMORY_PAUSE_NEW_TASKS_PCT` and the queue is already non-empty, new tasks are rejected instead of piling up; an idle queue can still start one task. Focused overload/phase tests passed 83 with 15 skipped; full backend passed 1634 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Process-local/mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Encoder queue restore cap (3cdd2c2)

Queue restore after restart now stops at `ENC_MAX_QUEUE_TOTAL` and drops excess persisted tasks instead of instantly rebuilding an overloaded queue. Focused overload/phase tests passed 58 with 15 skipped; full backend passed 1635 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Process-local/mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Encoder low-disk admission guard (18443c2)

New Encoder tasks are now rejected when free disk is below `MIN_FREE_DISK_GB`, instead of starting downloads/encodes that can fail mid-task. Focused overload/phase tests passed 74 with 15 skipped; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Process-local/mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Waste-code cleanup: unused Encoder probe helpers (3588046)

Deleted three now-unused Encoder helpers (`get_codec`, `get_media_streams`, `get_width_height`) after the cached-probe refactor, and removed stale test references to them. Focused tests passed 138 with 21 skipped; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. No protected worker files, preserved data, or Group Mode plugin code were deleted.

## Waste-code cleanup: unused Encoder size/snapshot helpers (a29fad7)

Deleted three more unused Encoder helpers (`ffcmd.estimate_size`, `ffcmd.ceil_div`, `scheduler.snapshot`) and the now-unused `time` import in scheduler. Focused tests passed 107 with 21 skipped; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. No protected worker files, preserved data, or Group Mode plugin code were deleted.

## Waste-code cleanup: unused imports and locals (7d1e13f)

Removed pyflakes-flagged unused imports/locals in Encoder encoding/tasks/encode and Group Mode plugin, while keeping `encode.asyncio` because tests patch it. Focused tests passed 167 with 21 skipped; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. No protected worker files or preserved data were deleted.

## Clone health checks use projected records (091e8da)

Owner `/check` now reads only projected clone-directory fields instead of full bot records, so health diagnostics never fetch tokens or other credentials. Focused clone tests passed 82; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker untouched.

## Admin clone count uses projected records (9821948)

Admin stats now counts clones from projected clone-directory records instead of fetching full bot records just for a count. Focused admin/clone tests passed 149; full backend passed 1637 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker untouched.

## Encoder status admission state (6ac705c)

`/status` now shows an Admissions row mirroring the overload guards: `Open` with queued/cap count, or `Paused` with active reasons (queue full, memory pressure while busy, or low disk). Memory pressure alone does not pause an idle queue, matching `_enqueue()`. Focused overload/status tests passed 37; full backend passed 1640 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock evidence only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Bounded owner clone directory reads (d574595)

Owner `/bots` now fetches one DB-side page at a time (valid/non-deleted filter, `_id` sort, projection), and `/clonestats` uses bounded profile aggregation plus counts instead of loading every projected record. The local-client count streams valid `_id`s one at a time. Focused owner/BSON/health tests passed 37; full backend passed 1641 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock MongoDB only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Admin clone counts without loading records (144136d)

Admin stats now counts clones via `count_all_clone_records()` and active clones via `count_active_clone_records()` instead of loading projected/full records just to count them. Semantics preserved (total includes deleted/invalid; active is `is_active` true). Focused admin/owner tests passed 111; full backend passed 1641 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock MongoDB only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Per-bot stats counts without loading IDs (89a7016)

Per-bot `/stats` and backup counts now use `WorkerDB.total_admins()`, `total_channels()`, and `total_banned()` (`count_documents`) instead of loading every ID just to count. List methods remain for callers that need the IDs. Focused WorkerDB/settings tests passed 71; full backend passed 1642 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock MongoDB only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Projected idle sweep records (bc104aa)

The idle sweep now reads only the fields it needs (`get_active_clone_sweep_records`) instead of full active bot records, including `inactive_warned` so warnings are not repeated. Watchdog startup still uses full records because it needs tokens. Focused sweep tests passed 46; full backend passed 1643 with 33 skipped and 1 warning; inventory passed 4; compile/diff checks passed. Mock MongoDB only; no live Telegram, real MongoDB, multi-process, or production proof. Protected worker and Group Mode plugin untouched.

## Standard group management and moderation log

Commits `b099ca2` (Standard expansion), `5ef5d68` (moderation log), `125867b` (roadmap docs), `d5175b8` (version bump), `5c6c751` (README), `ed46dba` (TODO) on branch `arena/18baa515-videl1` (PR #3, not merged).

The main-bot `group_mod` plugin gained Miss Standard restriction aliases (`/ban`, `/tban`, `/dban`, `/sban`, `/unban`, `/tmute`, `/dmute`, `/smute`, `/dkick`, `/skick`, `/swarn`, `/dwarn`, `/rmwarn`, `/resetwarn`), warning policy commands (`/warnings`, `/setwarnlimit`, `/setwarnmode`), 40+ granular locks with custom modes, blocklists, phrase/list filters, notes, configurable anti-flood, button CAPTCHA, `/pin`/`/unpin`/`/purge`, and a bounded moderation log (`/modlog`, `/modhistory`). No credits added. Clone worker untouched. See `VidelBot/plugins/group_mod/plugin.py`, `VidelBot/plugins/group_mod/plugin.yaml`, `VidelBot/plugins/group_mod/README.md`, `docs/GROUP_MANAGEMENT_ROADMAP.md` Stages 11–13, and `VidelBot/tests/test_group_mod_and_security.py`.

Verification: focused group tests **48 passed**; complete offline backend suite **1645 passed, 33 skipped**, with one Python-version warning. Tests use fake Telegram clients and mock MongoDB; no live Telegram, real Mongo concurrency, or production deployment was performed. CI on PR #3: all checks pass (Python CI, Frontend, native tools, Vercel).

CI reliability fix: commits `2589dbf` and `5808602` replaced fragile `curl --retry 30` health checks with a `wait_for_url` polling loop (up to ~3 min) and added per-test retries with server log dumping. The "Test Next workspace drafts with synthetic API" step had been failing consistently since `a04f6cd` despite identical frontend code; all six browser tests pass locally with sparticuz Chromium.

## Clone worker reliability and flood controls (working-tree changes)

Group and Music worker shutdown now retains uncertain Telegram clients across stop failures and cancellation, retries them on a subsequent stop, and prevents a clone from restarting while any prior client may remain alive. Music teardown additionally stops the PyTgCalls player before its assistant/bot clients; player shutdown is bounded and uncertain player instances remain fenced for retry. The Group settings panel now exposes bounded flood threshold/window choices (3–20 messages, 3–60 seconds). Updated worker docs and TODO to distinguish completed offline features from single-controller cutover and live validation still pending. The protected `VidelBot/filestore/worker_bot/` folder and `run.py` were not changed.

Verification: complete offline backend suite **1726 passed, 33 skipped**, one Python-version warning; targeted clone-worker suites passed. Fake Telegram/player and test-store evidence only; no live Telegram voice chat, real MongoDB concurrency, multi-process ownership or production rollout was tested. Changes remain uncommitted on `arena/18baa515-videl1`.

## Music clone repeat and queue controls (working-tree changes)

Reviewed Music clone feature coverage and added repeat modes (`/loop off|one|all`) and `/shuffle`, which only reorders upcoming tracks; repeat settings and queue ordering persist per clone/group. The controls are available in both commands and the now-playing panel; repeat mode also appears in Music settings. Upcoming-only `/remove` and `/move` protect the current track and persist queue changes. The standalone worker already includes playlists, channel playback, autoplay, and seek/speed controls.

Verification: full offline backend suite **1729 passed, 33 skipped**, one Python-version warning. Tests exercise repeat transitions, current-track preservation, deterministic shuffle behavior, protected upcoming edits and persisted queue state. Real Telegram voice-chat joining and audible loop/seek/speed behavior remain unverified; standalone ownership and live rollout are still pending.

## Group worker AniList commands and anti-channel guard (working-tree changes)

Added `/anime`, `/manga`, `/character`, `/gettags`, `/browse`, `/airing`, `/topanime` and `/anisettings` to the standalone Group worker. AniList requests use a fixed GraphQL endpoint, bounded user searches, a short per-clone cache, a serialized request interval, concurrency limits and timeouts. Result cards escape API text, suppress spoiler-marked tags, request the non-adult media filter and only create buttons for validated AniList URLs. No credentials or user-configurable endpoints are accepted.

Added admin `/antichannel [on|off]` plus a Security settings toggle. It deletes posts sent as an external channel profile only when enabled; posts sent as the group itself (including anonymous group admins) are exempt, and no channel bans are attempted. Deletion still depends on Telegram bot rights.

Verification: complete offline backend suite **1734 passed, 33 skipped**, one Python-version warning; focused Group/AniList suites passed. AniList was tested with mocked HTTP responses only; live API, Telegram delivery and delete permissions remain unverified. Protected File Store worker and `run.py` remain unchanged.

## Group worker: per-group word and sticker blacklists

Implemented bounded per-clone/group blocked words and stickers in
`VidelBot/group_worker/`, with case-insensitive whole-word/phrase matching,
admin list/add/remove and action-mode commands, and sticker-ID commands.
Modes are `off`, `del`, `warn`, `ban`, `kick`, `mute`, `tban`, and `tmute`;
timed actions are clamped to 1 minute–365 days, and warning mode follows the
group's existing warn escalation. Approved users and admins are exempt, and
blocklist checks run before note/filter auto-replies. Focused Group/AniList
tests passed (33); syntax and `git diff --check` passed. Telegram permissions
and live moderation outcomes remain unverified.


## Group worker: combined message cleaner toggle

Added admin `/cleaner [on|off]`, which toggles service-message cleanup and
post-handler deletion of incoming messages beginning with `/`. This complements
the existing clean-service setting and keeps command handlers able to process
commands before cleanup runs. Syntax, focused tests and live bot delete rights
remain subject to validation.


## Prevent Music profiles from entering the File Store watchdog retry loop

Separated active clone queries by runtime: the in-process File Store engine and
watchdog now load only legacy/File Store profiles, while standalone Group and
Music engines query their own profiles. Music dashboard start/stop controls
now write owner/profile-checked desired state; the standalone Music worker
reconciles changes every 10 seconds, publishes local runtime state, and backs
off repeated startup failures. Added an explicit owner-confirmed Music-to
File Store/Group recovery path that refuses a reported running/uncertain Music
client and warns that it cannot stop another process. This does not add Music
or Group to `run.py` or change the protected File Store worker engine.

Focused profile-routing, Music-engine, Group-worker, clone-profile and
reactivation suites pass (130 tests). Python compile and `git diff --check` pass.
This remains registry desired-state coordination, not a distributed lease; live
deployment and Telegram client stop/start behavior need validation.

A follow-up closes the stale-observation recovery dead end: Music runtime reports
are refreshed by the worker's 10-second reconcile loop. Fresh `starting`,
`running`, `stopping`, or `uncertain` reports still block recovery; after two
minutes without a report, the dashboard marks it stale and permits a second
owner confirmation. The atomic recovery write applies the same freshness cutoff
in Mongo, while missing timestamps stay conservative. Staleness is not proof a
separate process exited; owners must independently confirm it is disconnected.


## Group worker: Markdown text and media filters

Expanded `/filter` to support quoted phrase triggers, Markdown replies and safe
dynamic user/chat placeholders; added `/mfilter` for reply-based media filters,
`/stop` across both types, `/filters`, and owner-only `/stopall`. Media file IDs
and filter counts are bounded/validated on settings import; approved filters are
scoped per clone and chat. Focused Group tests (33) cover parsing, placeholders,
media dispatch, removal, owner authorization and import validation. Live Telegram
media delivery and Markdown rendering remain unverified.


## Group worker: `/id` message and forwarded-origin details

Added `/id` in groups and private chats for the command sender, chat and message;
when replying it reports the replied user's ID/username, and includes forwarded
user/chat origins or hidden-sender labels when Telegram provides them. Output is
HTML-escaped and does not mislabel the command author as a forwarded message
sender. Group-focused tests pass; live Telegram forward metadata variants remain
unverified.

## Music credential-refresh and session-flow hardening

The standalone Music reconciler now detects changed encrypted bot/assistant credentials or command owner with non-reversible in-memory fingerprints. It stops the old worker first, refuses replacement if shutdown is uncertain, then restarts from the current registry record with normal retry backoff. The main bot's legacy toggle callback routes Music clones to desired-state writes, never the File Store engine. Owners can also edit clone-wide DJ/autoplay/repeat/volume/speed defaults from the main dashboard while Music is offline; existing per-chat settings override the defaults, and values are normalized on read.

Assistant-session writes now require the current owner and a non-deleted clone. Setup input messages (session string, phone, OTP, 2FA password) are deleted before processing; deletion failure cancels the flow without saving credentials. Expired flows disconnect their temporary login client, late session strings are discarded, pending flows are bounded and serialized per owner, late credentials are discarded,
and uncertain login-client cleanup is retained for retries. Focused Music/profile/Group
regression suites pass; fake Telegram and mock Mongo only. Live credential revocation, bot API deletion rights, multi-process ownership and production recovery remain unverified.
