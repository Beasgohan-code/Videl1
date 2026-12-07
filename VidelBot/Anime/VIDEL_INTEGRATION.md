# Anime / Cantarella integration

This folder vendors the upstream [AniwatchTvdl](https://github.com/abhinai2244/AniwatchTvdl) project as the `Anime` source component. The upstream snapshot used is commit `df81f39c7f34f92c379e1932c7fe74a33b663d52`. Preserve the upstream `LICENSE` and source notices when redistributing or modifying these files. All 50 tracked upstream file paths at that commit are present, including both the Linux `N_m3u8DL-RE` and Windows `.exe` helpers. Git repository metadata is intentionally not nested inside VidelBot; this note records the upstream commit and the local adapter.

VidelBot's adapter is `../plugins/anime_download/`. It deliberately does not import Cantarella's standalone Telegram command modules: those modules depend on a separate bot configuration/database and contain commands that would collide with VidelBot. Instead, the adapter reuses the upstream search, scraping, stream-resolution, download and mux code, and exposes the Anime-specific features through VidelBot's plugin manager and VidelBot-owned storage.

## Plugin behavior

The plugin is named `anime_download`. It is disabled/enabled through VidelBot's normal plugin controls. When disabled, its command filters reject requests and its automatic-download worker is stopped. It does not take over AniList's existing `/anime` command or change `/help`.

Commands are namespaced to avoid collisions:

- `/animewatch <title or URL>` — search supported sources, select a show and episode, choose quality, and receive the episode.
- `/animeongoing` — browse recently updated titles.
- `/animeschedule` — query the reference schedule source using India Standard Time.
- `/animemanage` — show auto-download and mapping status (VidelBot admin).
- `/animeauto on|off` — enable or stop mapped-channel automatic downloads.
- `/animemap <chat_id> <title>` / `/animeunmap <chat_id> [title]` / `/animemaps` — manage title-to-channel mappings (VidelBot admin).
- `/animesource both|anikoto|animesalt`, `/animemode batch|single`, `/animequality all|auto|360|480|720|1080`, and `/animeautodel <seconds>` — configure the auto-download worker (VidelBot admin).
- `/animehelp` — show module commands.

Mappings, feature settings and processed-episode markers are stored in VidelBot's own Mongo database under plugin-specific collections/namespaces. The automatic worker checks recent titles at a bounded interval, downloads only mapped titles, and records successful sends so it will not repeatedly post the same episode.

Mappings compare normalized titles (case, punctuation and spacing are ignored; letters from non-Latin scripts are retained), so use the title shown by `/animeongoing` or search results for reliable matching. The bot must already be an administrator with posting permission in each mapped destination. Source URLs are accepted only for the supported scraper domains.

## Runtime requirements and limitations

Install `curl_cffi` and `pycryptodome` from the main requirements, plus FFmpeg in the runtime image. The platform-appropriate bundled downloader is selected from this folder (Linux binary on POSIX, `.exe` on Windows); if it is removed, install `N_m3u8DL-RE` on `PATH`. Site HTML, schedule endpoints and stream providers are third-party services and may change or become unavailable. Auto-download is off by default and requires channel mappings plus permission for the bot to post there.

## Licensing

The upstream component is GPL-3.0. The adapter is integrated into VidelBot's running bot, so redistribution of the combined program must comply with the GPL-3.0 terms applicable to that combined work. The project must not be described as MIT-only while this integrated GPL component is included. This note is informational, not legal advice; obtain review for a specific distribution model.
