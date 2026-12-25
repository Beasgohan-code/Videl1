
import asyncio
import logging
import os
import re
import signal
import sys
import time
import weakref
import html as _html
from logging.handlers import RotatingFileHandler
from pathlib import Path
from types import SimpleNamespace

from config import env_int
from pyrogram import Client, filters, ContinuePropagation
from pyrogram.errors import FloodWait
from pyrogram.handlers import MessageHandler, CallbackQueryHandler
from pyrogram.enums import ParseMode
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
    ChatJoinRequest,
)
from core.premium_transport import install_pyrogram_premium_emoji

install_pyrogram_premium_emoji()

from filestore.fs_config import API_ID, API_HASH, LOGGER, OWNERS
from filestore.database.main_db import MainDB
from filestore.database.worker_db import WorkerDB
from filestore.utils.security import decrypt_token
from filestore.utils.helpers import encode, decode, get_messages, get_message_id, get_exp_time

MAX_LINK_FILES = env_int("MAX_LINK_FILES", 1000)   # files one share link may deliver
log = LOGGER(__name__)
main_db = MainDB()


class _ManagerWorkerProcess:
    """Supervise one Manager bot in a dedicated subprocess and data directory."""

    def __init__(self, bot_id: int, process, identity, output_task, bot_doc):
        self.bot_id = bot_id
        self.process = process
        self.me = identity
        self._output_task = output_task
        self._bot_doc = dict(bot_doc)
        self._monitor_task = None

    @property
    def is_connected(self):
        return self.process.returncode is None

    @property
    def is_initialized(self):
        return self.is_connected

    async def get_me(self):
        if not self.is_connected:
            raise RuntimeError("Manager clone process is no longer running")
        return self.me

    async def stop(self, block=True):
        if self.process.returncode is None:
            try:
                os.killpg(self.process.pid, signal.SIGTERM)
            except (ProcessLookupError, PermissionError, AttributeError):
                self.process.terminate()
            try:
                await asyncio.wait_for(self.process.wait(), timeout=15)
            except asyncio.TimeoutError:
                try:
                    os.killpg(self.process.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, AttributeError):
                    self.process.kill()
                await self.process.wait()
        if self._output_task and not self._output_task.done():
            try:
                await asyncio.wait_for(asyncio.shield(self._output_task), timeout=1)
            except asyncio.TimeoutError:
                self._output_task.cancel()
                await asyncio.gather(self._output_task, return_exceptions=True)



def _client_still_running(app):
    return (getattr(app, "is_connected", False) is True
            or getattr(app, "is_initialized", False) is True)


class WorkerEngine:
    """
    Manages legacy File Store clients and isolated Manager clone processes.

    Historical File Store records run as Pyrogram Client instances; new
    registrations run the full Manager stack in one supervised subprocess each.
    """

    def __init__(self):
        self.workers: dict[int, Client | _ManagerWorkerProcess] = {}  # bot_id -> live worker
        self._lock = asyncio.Lock()
        # The per-bot locks coordinate starts, stops and profile selection in
        # this process only. They do not provide a distributed lease.
        self._operation_locks = weakref.WeakValueDictionary()
        self._uncertain_stops = {}

    def _operation_lock(self, bot_id: int):
        lock = self._operation_locks.get(bot_id)
        if lock is None:
            lock = asyncio.Lock()
            self._operation_locks[bot_id] = lock
        return lock

    async def start_all_workers(self):
        """Start all active bots from the database."""
        bots = await main_db.get_all_active_bots()
        log.info(f"Starting {len(bots)} worker bots...")

        # Start workers in parallel batches for speed
        # Manager starts three Telegram runtimes per clone; keep rollout concurrency low.
        BATCH_SIZE = 2
        for i in range(0, len(bots), BATCH_SIZE):
            batch = bots[i:i + BATCH_SIZE]
            tasks = []
            for bot_doc in batch:
                tasks.append(self._safe_start_worker(bot_doc))
            await asyncio.gather(*tasks)
            if i + BATCH_SIZE < len(bots):
                log.info(f"  Started {min(i + BATCH_SIZE, len(bots))}/{len(bots)} bots...")

        log.info(f"Worker engine: {len(self.workers)} bots running")

    async def _safe_start_worker(self, bot_doc: dict):
        """Start a worker with error handling (used in parallel batches)."""
        try:
            await self.start_worker(bot_doc)
        except Exception:
            bot_id = bot_doc.get("_id", "?")
            log.error(f"Failed to start worker bot {bot_id}.")

    async def start_worker(self, bot_doc: dict):
        """Start using the current registry record, serialized per bot locally."""
        bot_id = bot_doc["_id"]
        try:
            async with self._operation_lock(bot_id):
                current = await main_db.get_bot(bot_id)
                if not current or current.get("is_deleted"):
                    raise RuntimeError("Clone record is unavailable")
                if bot_id in self._uncertain_stops:
                    raise RuntimeError("Previous clone stop could not be confirmed")
                await self._start_worker_locked(current)
        except Exception as exc:
            await self._report_start_failure(bot_doc, exc)
            raise

    async def _report_start_failure(self, bot_doc: dict, exc: Exception):
        """Send a sanitized #CloneFailed alert to the configured owner DMs."""
        safe_errors = {
            "Clone record is unavailable",
            "Previous clone stop could not be confirmed",
            "Unsupported clone profile",
            "Clone credential unavailable",
            "Manager clone startup failed",
            "Manager clone startup timed out",
            "Manager clone exited before startup completed",
            "Manager clone identity could not be confirmed",
            "Manager clone exited during startup",
        }
        reason = str(exc) if str(exc) in safe_errors else type(exc).__name__
        import traceback
        details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        await self._report_clone_failed(bot_doc, "Clone startup could not be confirmed", reason, details)

    async def _report_runtime_failure(self, bot_doc: dict, error_type: str, exception=None):
        """Notify owners of an uncaught clone-handler or reported Manager error."""
        safe_type = error_type if isinstance(error_type, str) and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", error_type) else "UnknownError"
        import traceback
        details = "".join(traceback.format_exception(type(exception), exception, exception.__traceback__)) if exception else ""
        await self._report_clone_failed(bot_doc, "Clone runtime error was reported", safe_type, details)

    def _sanitized_failure_logs(self, bot_doc: dict, reason: str, details: str = "") -> str:
        """Read a bounded local log tail and scrub credentials/owner identifiers."""
        lines = [f"Failure: {reason}"]
        if details:
            lines.extend(details.splitlines()[-60:])
        bot_id = bot_doc.get("_id")
        if isinstance(bot_id, int) and bot_id > 0 and bot_doc.get("clone_profile") == "nobara":
            runtime_root = Path(os.environ.get("NOBARA_RUNTIME_ROOT", "/tmp/videl-nobara"))
            path = runtime_root / str(bot_id) / "supervisor.log"
            try:
                with path.open("rb") as file:
                    size = path.stat().st_size
                    file.seek(max(0, size - 48_000))
                    raw_tail = file.read().decode("utf-8", "replace")
                lines.extend(raw_tail.splitlines()[-100:])
            except OSError:
                lines.append("No local runtime log file was available.")
        else:
            lines.append("No local runtime log file was available for this worker type.")

        text = "\n".join(lines)
        # IDs are identifiers, not secrets, but owner/channel IDs should never
        # escape in a public paste. Redact exact numeric tokens even when a
        # synthetic/test deployment uses a short ID (secret-value checks below
        # deliberately ignore short strings to avoid mangling ordinary logs).
        for label, identifier in (("owner", bot_doc.get("owner_id")),
                                  ("log channel", bot_doc.get("log_channel_id"))):
            if isinstance(identifier, int) or (isinstance(identifier, str) and identifier.isdigit()):
                value = str(identifier)
                if value:
                    text = re.sub(rf"(?<!\d){re.escape(value)}(?!\d)",
                                  f"[redacted {label} id]", text)
        secrets = []
        try:
            encrypted = bot_doc.get("bot_token_encrypted")
            if isinstance(encrypted, str):
                secrets.append(encrypted)
                secrets.append(decrypt_token(encrypted))
        except Exception:
            pass
        try:
            import config as host_config
            secrets.extend([str(getattr(host_config, "MONGO_URI", "")), str(API_HASH)])
        except Exception:
            pass
        for env_key in ("NOBARA_ARQ_API_KEY", "NOBARA_BRAINSHOP_KEY", "NOBARA_OPENAI_KEY", "NOBARA_LYRICS_GENIUS_TOKEN"):
            if os.environ.get(env_key):
                secrets.append(os.environ[env_key])
        for secret in secrets:
            # Short placeholders such as API_HASH="x" would corrupt every log line.
            if len(secret) >= 6 and secret not in {"0", "None"}:
                text = text.replace(secret, "[redacted]")
        text = re.sub(r"\b\d{5,}:[A-Za-z0-9_-]{20,}\b", "[redacted bot token]", text)
        text = re.sub(r"(?i)mongodb(?:\+srv)?://\S+", "[redacted database URI]", text)
        text = re.sub(r"(?i)nobara", "Manager", text)
        return text[-12_000:]

    async def _report_clone_failed(self, bot_doc: dict, title: str, reason: str, details: str = ""):
        """Common sanitized #CloneFailed event with inline and Batbin log excerpts."""
        try:
            from core import botlog
            bot_id = botlog.esc(bot_doc.get("_id", "unknown"))
            owner_id = botlog.esc(bot_doc.get("owner_id", "unknown"))
            username = botlog.esc(bot_doc.get("bot_username", "unknown"))
            profile = "Manager" if bot_doc.get("clone_profile") == "nobara" else "File Store"
            excerpt = self._sanitized_failure_logs(bot_doc, reason, details)
            paste_url = None
            try:
                import config as host_config
                if getattr(host_config, "BATBIN_LOGS_ENABLED", True):
                    from core.batbin import publish
                    paste_url = await asyncio.wait_for(publish(excerpt), timeout=5)
            except Exception:
                paste_url = None
            detail = botlog.esc(excerpt[-1200:])
            log_section = f"\n\n<b>Recent error logs:</b>\n<pre>{detail}</pre>"
            if paste_url:
                log_section += f"\n\n🔗 <a href=\"{botlog.esc(paste_url)}\">Open full sanitized logs on Batbin</a>"
            body = (f"<b>❌ {botlog.esc(title)}.</b>\n\n"
                    f"<b>Clone:</b> @{username} (<code>{bot_id}</code>)\n"
                    f"<b>Mode:</b> {profile}\n"
                    f"<b>Clone owner ID:</b> <code>{owner_id}</code>\n"
                    f"<b>Safe diagnostic:</b> {botlog.esc(reason)}\n"
                    f"{log_section}\n\n"
                    "Raw credentials are redacted from the excerpt.")
            await botlog.event("CloneFailed", body, dm=True)
        except Exception:
            log.warning("Clone failure notification could not be queued.")

    async def _monitor_manager_exit(self, worker: _ManagerWorkerProcess):
        """Report unexpected exits after readiness, including the captured log tail."""
        try:
            return_code = await worker.process.wait()
            if worker._output_task:
                await asyncio.gather(worker._output_task, return_exceptions=True)
            async with self._lock:
                if self.workers.get(worker.bot_id) is not worker:
                    return  # an intentional stop removed it before signaling
                self.workers.pop(worker.bot_id, None)
            await self._report_runtime_failure(
                worker._bot_doc, "WorkerExited",
                RuntimeError(f"Manager worker exited unexpectedly (code {return_code})"),
            )
        except asyncio.CancelledError:
            raise
        except Exception:
            log.warning("Manager worker exit could not be fully reported.")

    async def _start_worker_locked(self, bot_doc: dict):
        bot_id = bot_doc["_id"]
        profile = bot_doc.get("clone_profile", "filestore")
        if profile not in {"filestore", "nobara"}:
            raise RuntimeError("Unsupported clone profile")

        prior = self.workers.get(bot_id)
        if isinstance(prior, _ManagerWorkerProcess) and not prior.is_connected:
            if prior._monitor_task and prior._monitor_task is not asyncio.current_task():
                # Wait for its exit monitor to drain diagnostics and remove the
                # old entry before _start_manager_worker_locked checks the map.
                await asyncio.gather(prior._monitor_task, return_exceptions=True)
            prior = self.get_worker(bot_id)
        else:
            # Also reap disconnected File Store clients before duplicate checks.
            prior = self.get_worker(bot_id)

        # A mode change (for example, restoring a removed clone as Manager)
        # must replace a stale in-process worker instead of silently keeping the
        # old runtime just because this bot ID already exists in `workers`.
        if prior is not None:
            running_profile = "nobara" if isinstance(prior, _ManagerWorkerProcess) else "filestore"
            if running_profile != profile:
                if not await self._stop_worker_locked(bot_id):
                    raise RuntimeError("Previous clone stop could not be confirmed")
                prior = None

        if profile == "nobara":
            return await self._start_manager_worker_locked(bot_doc)

        async with self._lock:
            if bot_id in self.workers:
                log.warning("File Store worker %s is already running; skipping duplicate start", bot_id)
                return

        try:
            token = decrypt_token(bot_doc["bot_token_encrypted"])
        except Exception:
            log.error("Cannot decrypt token for bot %s.", bot_id)
            raise RuntimeError("Clone credential unavailable") from None

        log_channel_id = bot_doc["log_channel_id"]
        owner_id = bot_doc["owner_id"]
        bot_username = bot_doc.get("bot_username", "unknown")
        worker_db = WorkerDB(bot_id)

        # Increased worker threads to handle concurrent requests without freezing
        app = Client(
            name=f"worker_{bot_id}",
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=token,
            in_memory=True,
            workers=4,
        )

        if hasattr(app, "on_error"):
            async def report_clone_handler_error(_client, exception, _handler, _update, _users, _chats):
                await self._report_runtime_failure(bot_doc, type(exception).__name__, exception)
            app.on_error()(report_clone_handler_error)

        # Global middleware to update last_active
        # (throttle checked here first, so busy clones don't spawn a task per update)
        async def update_activity_middleware(client, update):
            if time.monotonic() - main_db._last_active_written.get(bot_id, -1e9) >= 60:
                from core.bg import spawn
                spawn(main_db.update_last_active(bot_id), name="clone-last-active")
            raise ContinuePropagation

        app.add_handler(MessageHandler(update_activity_middleware), group=-1)
        app.add_handler(CallbackQueryHandler(update_activity_middleware), group=-1)

        from filestore.worker_bot.flink_logic import setup_flink
        from filestore.worker_bot.link_gen import setup_link_gen

        # We need a small wrapper to pass `is_admin` to flink logic properly
        # since it's defined lower down, but we can just define a helper.
        async def flink_is_admin(uid: int) -> bool:
            return uid == owner_id or uid in OWNERS or await worker_db.admin_exist(uid)

        setup_flink(app, worker_db, log_channel_id, flink_is_admin)
        setup_link_gen(app, log_channel_id, flink_is_admin)

        # =====================================================================
        # REGISTER HANDLERS — Each handler is a closure that captures bot_doc
        # =====================================================================

        # ----- Helper: Check if user is admin -----
        async def is_admin(user_id: int) -> bool:
            return user_id == owner_id or user_id in OWNERS or await worker_db.admin_exist(user_id)

        # ----- Helper: Check force subscription -----
        async def check_force_sub(client: Client, user_id: int) -> bool:
            """Check if user has joined all force-sub channels."""
            if user_id == owner_id or user_id in OWNERS:
                return True

            channel_ids = await worker_db.show_channels()
            if not channel_ids:
                return True

            from pyrogram.enums import ChatMemberStatus
            from pyrogram.errors.exceptions.bad_request_400 import UserNotParticipant

            for cid in channel_ids:
                try:
                    member = await client.get_chat_member(cid, user_id)
                    if member.status not in {
                        ChatMemberStatus.OWNER,
                        ChatMemberStatus.ADMINISTRATOR,
                        ChatMemberStatus.MEMBER,
                    }:
                        return False
                except UserNotParticipant:
                    mode = await worker_db.get_channel_mode(cid)
                    if mode == "on":
                        exists = await worker_db.req_user_exist(cid, user_id)
                        if not exists:
                            return False
                    else:
                        return False
                except Exception as e:
                    log.error(f"Force-sub check error for {cid}: {e}")
                    return False
            return True

        # ----- Helper: Build force-sub buttons -----
        async def build_fsub_buttons(client: Client, user_id: int, start_param: str = None):
            """Build the force-subscribe channel buttons."""
            from datetime import datetime, timedelta

            buttons = []
            channel_ids = await worker_db.show_channels()

            for ch_id in channel_ids:
                try:
                    mode = await worker_db.get_channel_mode(ch_id)
                    name = f"📢 Join Channel"
                    link = None

                    try:
                        chat = await client.get_chat(ch_id)
                        name = f"📢 {chat.title or str(ch_id)}"
                        if chat.username and mode != "on":
                            link = f"https://t.me/{chat.username}"
                    except Exception as e:
                        log.warning(f"Could not fetch chat title for {ch_id}: {e}")

                    if not link:
                        try:
                            invite = await client.create_chat_invite_link(
                                chat_id=ch_id,
                                creates_join_request=(mode == "on")
                            )
                            link = invite.invite_link
                        except Exception as e:
                            log.error(f"Cannot create invite link for {ch_id}: {e}")

                    if link:
                        buttons.append([InlineKeyboardButton(name, url=link)])
                except Exception as e:
                    log.error(f"Error building fsub button for {ch_id}: {e}")

            if start_param:
                me = getattr(client, "me", None) or await client.get_me()
                buttons.append([
                    InlineKeyboardButton(
                        "♻️ Reload",
                        url=f"https://t.me/{me.username}?start={start_param}",
                    )
                ])

            return InlineKeyboardMarkup(buttons) if buttons else None

        # =====================================================================
        # SHARED HELPERS: gate() and deliver() – reused by /start, smart links,
        # paid links, search results and Stars purchases (filestore/worker_bot/extras.py)
        # =====================================================================
        from types import SimpleNamespace
        from filestore.database.extras_db import CloneExtras, media_details
        from filestore.worker_bot import extras as clone_extras

        xdb = CloneExtras(bot_id)

        async def fresh_doc() -> dict:
            return await main_db.get_bot(bot_id) or bot_doc

        async def gate(client: Client, message: Message, start_param: str = None, doc: dict = None) -> bool:
            """Ban / maintenance / force-sub checks. Replies and returns False when the user may not continue."""
            user_id = message.from_user.id
            doc = doc or await fresh_doc()

            if await worker_db.ban_user_exist(user_id):
                await message.reply(
                    "<b>━━━━━━━━━━━━━━━━━━━━━\n"
                    "⛔ 𝗔𝗖𝗖𝗘𝗦𝗦 𝗗𝗘𝗡𝗜𝗘𝗗\n"
                    "━━━━━━━━━━━━━━━━━━━━━</b>\n\n"
                    "<blockquote>ʏᴏᴜ ᴀʀᴇ ʙᴀɴɴᴇᴅ ꜰʀᴏᴍ ᴜsɪɴɢ ᴛʜɪs ʙᴏᴛ.</blockquote>"
                )
                return False

            settings = doc.get("settings", {})
            if settings.get("maintenance_mode") and not await is_admin(user_id):
                await message.reply(settings.get(
                    "maintenance_msg",
                    "<b>🛠 Under Maintenance</b>\n\n"
                    "<blockquote>This bot is temporarily under maintenance.\n"
                    "Please try again later.</blockquote>"
                ))
                return False

            if not await check_force_sub(client, user_id):
                fsub_markup = await build_fsub_buttons(client, user_id, start_param)
                force_pic = settings.get("force_pic", "")
                text = (
                    "<b>━━━━━━━━━━━━━━━━━━━━━\n"
                    "🔒 𝗔𝗖𝗖𝗘𝗦𝗦 𝗥𝗘𝗦𝗧𝗥𝗜𝗖𝗧𝗘𝗗\n"
                    "━━━━━━━━━━━━━━━━━━━━━</b>\n\n"
                    f"<blockquote>ʜᴇʏ {message.from_user.mention},\n\n"
                    f"ᴛᴏ ᴜsᴇ ᴛʜɪs ʙᴏᴛ ʏᴏᴜ ᴍᴜsᴛ ᴊᴏɪɴ ᴛʜᴇ\n"
                    f"ᴄʜᴀɴɴᴇʟs ʙᴇʟᴏᴡ ᴀɴᴅ ᴛᴀᴘ <b>♻️ ʀᴇʟᴏᴀᴅ</b>.</blockquote>"
                )
                if force_pic and force_pic.lower() not in ["none", "ɴᴏɴᴇ", "0"]:
                    await message.reply_photo(photo=force_pic, caption=text, reply_markup=fsub_markup)
                else:
                    await message.reply(text, reply_markup=fsub_markup)
                return False
            return True

        async def shortener_gate(client: Client, message: Message, user_id: int, doc: dict, reload_param: str) -> bool:
            """True → user may receive files now. Admins and clone-premium users skip verification."""
            shortener_cfg = doc.get("shortener", {})
            if not (shortener_cfg.get("enabled") and shortener_cfg.get("domain") and shortener_cfg.get("api_key_encrypted")):
                return True
            expire_secs = shortener_cfg.get("verify_expire", 86400)
            if await is_admin(user_id) or await xdb.is_premium(user_id) or await worker_db.is_verified(user_id, expire_secs):
                return True

            # Build verify URL — shorten the bot's start link so user must visit shortener
            me_ = getattr(client, "me", None) or await client.get_me()
            token = await worker_db.new_verify_token(user_id)
            verify_url = f"https://t.me/{me_.username}?start=verify_{token}"
            from filestore.utils.shortener import shorten_url
            api_key = ""
            try:
                api_key = decrypt_token(shortener_cfg["api_key_encrypted"])
            except Exception:
                # keys saved by older versions were stored in plain text
                api_key = shortener_cfg.get("api_key_encrypted", "")
            shortened = await shorten_url(verify_url, api_key, shortener_cfg.get("domain", ""),
                                          shortener_cfg.get("provider", "adlinkfly"))

            expire_hrs = expire_secs // 3600
            buttons = [[InlineKeyboardButton("🔗 ᴠᴇʀɪꜰʏ", url=shortened)]]
            tut_link = shortener_cfg.get("tutorial_link", "")
            if shortener_cfg.get("tutorial_enabled", False) and tut_link:
                buttons.append([InlineKeyboardButton("📹 ᴛᴜᴛᴏʀɪᴀʟ", url=tut_link)])
            buttons.append([InlineKeyboardButton("✅ ɪ ʜᴀᴠᴇ ᴠᴇʀɪꜰɪᴇᴅ",
                                                 url=f"https://t.me/{me_.username}?start={reload_param}")])
            if (doc.get("settings") or {}).get("premium_stars"):
                buttons.append([InlineKeyboardButton("💎 sᴋɪᴘ ᴡɪᴛʜ ᴘʀᴇᴍɪᴜᴍ",
                                                     url=f"https://t.me/{me_.username}?start=premium")])

            await message.reply(
                "<b>━━━━━━━━━━━━━━━━━━━━━\n"
                "🔗 𝗩𝗘𝗥𝗜𝗙𝗜𝗖𝗔𝗧𝗜𝗢𝗡 𝗥𝗘𝗤𝗨𝗜𝗥𝗘𝗗\n"
                "━━━━━━━━━━━━━━━━━━━━━</b>\n\n"
                f"<blockquote>ʜᴇʏ {message.from_user.mention},\n\n"
                f"ᴛᴀᴘ <b>🔗 ᴠᴇʀɪꜰʏ</b> ᴀɴᴅ ᴄᴏᴍᴘʟᴇᴛᴇ ᴛʜᴇ\n"
                f"sʜᴏʀᴛ ʟɪɴᴋ ᴛᴏ ᴜɴʟᴏᴄᴋ ꜰɪʟᴇs.\n\n"
                f"ᴀꜰᴛᴇʀ ᴠᴇʀɪꜰʏɪɴɢ, ᴛᴀᴘ\n"
                f"<b>✅ ɪ ʜᴀᴠᴇ ᴠᴇʀɪꜰɪᴇᴅ</b>.\n\n"
                f"◈ ᴠᴀʟɪᴅ ꜰᴏʀ: <b>{expire_hrs}h</b></blockquote>",
                reply_markup=InlineKeyboardMarkup(buttons),
            )
            return False

        async def deliver(client: Client, message: Message, base64_string: str, *, user_id: int = None,
                          doc: dict = None, skip_shortener: bool = False, reload_param: str = None) -> int:
            """Decode a share-link payload and send its files. Returns how many files were sent."""
            user_id = user_id or message.from_user.id
            reload_param = reload_param or base64_string
            try:
                string = await decode(base64_string)
            except Exception:
                await message.reply("<b>❌ This link is broken or incomplete.</b>\n"
                                    "<i>Ask the sender for a fresh link.</i>")
                return 0
            argument = string.split("-")

            ids = []
            if len(argument) == 3:
                try:
                    start = int(int(argument[1]) / abs(log_channel_id))
                    end = int(int(argument[2]) / abs(log_channel_id))
                    if abs(end - start) + 1 > MAX_LINK_FILES:   # check BEFORE building the list
                        await message.reply(f"<b>❌ This link covers too many files (max {MAX_LINK_FILES}).</b>")
                        return 0
                    ids = list(range(start, end + 1)) if start <= end else list(range(start, end - 1, -1))
                except Exception as e:
                    log.error(f"Error decoding IDs: {e}")
                    return 0
            elif len(argument) == 2:
                try:
                    ids = [int(int(argument[1]) / abs(log_channel_id))]
                except Exception as e:
                    log.error(f"Error decoding ID: {e}")
                    return 0

            if not ids:
                return 0
            if len(ids) > MAX_LINK_FILES:        # crafted link → don't build/serve a giant range
                await message.reply(f"<b>❌ This link covers too many files (max {MAX_LINK_FILES}).</b>")
                return 0

            doc = doc or await fresh_doc()
            if not skip_shortener and not await shortener_gate(client, message, user_id, doc, reload_param):
                return 0

            # Only show loading for large batches (>5 files)
            temp_msg = None
            if len(ids) > 5:
                temp_msg = await message.reply("<b>⏳ ʟᴏᴀᴅɪɴɢ ʏᴏᴜʀ ꜰɪʟᴇs...</b>")
            try:
                messages = await get_messages(client, log_channel_id, ids)
            except Exception as e:
                await message.reply(
                    "<b>━━━━━━━━━━━━━━━━━━━━━\n"
                    "❌ 𝗘𝗥𝗥𝗢𝗥\n"
                    "━━━━━━━━━━━━━━━━━━━━━</b>\n\n"
                    "<blockquote>sᴏᴍᴇᴛʜɪɴɢ ᴡᴇɴᴛ ᴡʀᴏɴɢ ᴡʜɪʟᴇ ꜰᴇᴛᴄʜɪɴɢ ʏᴏᴜʀ ꜰɪʟᴇs.</blockquote>"
                )
                log.error(f"Error getting messages: {e}")
                return 0
            finally:
                if temp_msg:
                    try:
                        await temp_msg.delete()
                    except Exception:
                        pass

            settings = doc.get("settings", {})
            protect_content = settings.get("protect_content", False)
            custom_caption = settings.get("custom_caption", "")
            file_markup = clone_extras.file_buttons_markup(settings)

            from filestore.utils.caption_logic import get_file_details, format_caption

            sent_msgs = []
            label = ""
            for msg in messages:
                if msg.empty:
                    continue
                if not label:
                    label = (media_details(msg) or {}).get("name", "")

                # Apply custom caption formatting
                original_caption = msg.caption.html if msg.caption else ""
                if custom_caption and getattr(msg, "media", None):
                    formatted_custom = format_caption(custom_caption, get_file_details(msg))
                    caption_text = f"{original_caption}\n\n{formatted_custom}" if original_caption else formatted_custom
                else:
                    caption_text = original_caption

                for attempt in range(3):
                    try:
                        copied = await msg.copy(
                            chat_id=user_id,
                            caption=caption_text if caption_text else None,
                            parse_mode=ParseMode.HTML,
                            protect_content=protect_content,
                            reply_markup=file_markup,
                        )
                        sent_msgs.append(copied)
                        await asyncio.sleep(0)
                        break
                    except FloodWait as e:          # big batches: wait instead of dropping files
                        await asyncio.sleep(min(int(e.value) + 1, 120))
                    except Exception as e:
                        log.error(f"Failed to copy message: {e}")
                        break

            if not sent_msgs:
                await message.reply("<b>❌ These files are no longer available.</b>")
                return 0
            try:
                await xdb.record_delivery(base64_string, len(sent_msgs), label)
            except Exception as e:
                log.warning(f"analytics failed: {e}")

            # Auto-delete
            del_timer = await worker_db.get_del_timer()
            if del_timer > 0:
                notification = await message.reply(
                    f"<b>⏱ These files will be auto-deleted in {get_exp_time(del_timer)}.\n"
                    f"Save or forward them before deletion!</b>"
                )
                me = getattr(client, "me", None) or await client.get_me()      # cached after start()
                reload_url = f"https://t.me/{me.username}?start={reload_param}"
                from core.bg import spawn
                spawn(_schedule_delete(client, sent_msgs, notification, del_timer, reload_url),
                      name="clone-autodelete")
            return len(sent_msgs)

        ctx = SimpleNamespace(
            bot_id=bot_id, owner_id=owner_id, log_channel_id=log_channel_id, worker_db=worker_db, xdb=xdb,
            main_db=main_db, is_admin=is_admin, gate=gate, deliver=deliver, fresh_doc=fresh_doc,
            handle_start=None, tasks=[],
        )
        clone_extras.setup_extras(app, ctx)

        # =====================================================================
        # HANDLER: /start
        # =====================================================================

        @app.on_message(filters.command("start") & filters.private)
        async def worker_start(client: Client, message: Message):
            user_id = message.from_user.id
            current_bot_doc = await fresh_doc()

            # Track user
            if not await worker_db.present_user(user_id):
                await worker_db.add_user(user_id)
                try:
                    await xdb.record_new_user()
                except Exception:
                    pass

                if log_channel_id:
                    log_text = (
                        f"<b>#NewUser</b>\n\n"
                        f"<b>Iᴅ</b> - <code>{user_id}</code>\n"
                        f"<b>Nᴀᴍᴇ</b> - {_html.escape(message.from_user.first_name or '')}\n"
                        f"<b>username</b> - @{message.from_user.username or 'N/A'}"
                    )
                    try:
                        await client.send_message(chat_id=log_channel_id, text=log_text)
                    except Exception as e:
                        log.error(f"Failed to send #NewUser log to {log_channel_id}: {e}")

            # deep-link payload is case-sensitive base64 → take it from the raw text
            parts = (message.text or "").split(None, 1)
            param = parts[1].strip() if len(parts) > 1 else ""

            if not await gate(client, message, param or None, current_bot_doc):
                return

            # Handle /start verify — mark user as verified via shortener
            if param == "verify":
                # old static link (or typed by hand) – never grants access
                await message.reply("<b>⌛ This verification link is invalid or expired.</b>\n"
                                    "<i>Tap your file link again to get a fresh one.</i>")
                return
            if param.startswith("verify_"):
                if not await worker_db.consume_verify_token(user_id, param[7:]):
                    await message.reply("<b>⌛ This verification link is invalid or expired.</b>\n"
                                        "<i>Tap your file link again to get a fresh one.</i>")
                    return
                await message.reply(
                    "<b>━━━━━━━━━━━━━━━━━━━━━\n"
                    "✅ 𝗩𝗘𝗥𝗜𝗙𝗜𝗘𝗗\n"
                    "━━━━━━━━━━━━━━━━━━━━━</b>\n\n"
                    "<blockquote>ʏᴏᴜ ᴀʀᴇ ɴᴏᴡ ᴠᴇʀɪꜰɪᴇᴅ!\n"
                    "ʏᴏᴜ ᴄᴀɴ ɴᴏᴡ ᴀᴄᴄᴇss ꜰɪʟᴇs.\n\n"
                    "ᴛᴀᴘ ʏᴏᴜʀ ᴏʀɪɢɪɴᴀʟ ʟɪɴᴋ ᴀɢᴀɪɴ.</blockquote>"
                )
                return

            # smart links, premium, help … (extras.py)
            if param and ctx.handle_start and await ctx.handle_start(client, message, param, current_bot_doc):
                return

            if param:
                await deliver(client, message, param, doc=current_bot_doc)
                return

            # Normal /start - welcome message
            settings = current_bot_doc.get("settings", {})
            start_pic = settings.get("start_pic", "")
            start_message = settings.get("start_message", "")

            if not start_message:
                start_message = (
                    f"<blockquote>ᴡᴇʟᴄᴏᴍᴇ {message.from_user.mention}!\n\n"
                    f"ɪ ᴄᴀɴ sᴛᴏʀᴇ ꜰɪʟᴇs ᴀɴᴅ sʜᴀʀᴇ ᴛʜᴇᴍ\n"
                    f"ᴠɪᴀ sᴘᴇᴄɪᴀʟ ʟɪɴᴋs.</blockquote>"
                )
            else:
                try:
                    me_ = getattr(client, "me", None) or await client.get_me()
                    start_message = start_message.format(
                        mention=message.from_user.mention,
                        first=message.from_user.first_name,
                        last=message.from_user.last_name or "",
                        id=user_id,
                        bot_mention=f"@{me_.username}",
                        username=message.from_user.username or "",
                    )
                except (KeyError, IndexError, ValueError):
                    # If custom message has unknown placeholders, just send it raw
                    pass

            markup = clone_extras.start_markup(settings)
            if start_pic and start_pic.lower() not in ["none", "ɴᴏɴᴇ", "0"]:
                await message.reply_photo(photo=start_pic, caption=start_message, reply_markup=markup)
            else:
                await message.reply(start_message, reply_markup=markup)

        # =====================================================================
        # HANDLER: Chat join request (request-based force-sub)
        # =====================================================================

        @app.on_chat_join_request()
        async def handle_join_request(client: Client, request: ChatJoinRequest):
            """Track join requests for request-based force-sub."""
            channel_id = request.chat.id
            user_id = request.from_user.id

            channel_ids = await worker_db.show_channels()
            if channel_id in channel_ids:
                mode = await worker_db.get_channel_mode(channel_id)
                if mode == "on":
                    # Just record that they requested to join so the bot grants access.
                    # We DO NOT auto-approve them so the owner can do it manually.
                    await worker_db.req_user(channel_id, user_id)

        # =====================================================================
        # HANDLER: /ban & /unban (admin only)
        # =====================================================================

        @app.on_message(filters.command("ban") & filters.private)
        async def handle_ban(client: Client, message: Message):
            if not await is_admin(message.from_user.id):
                return
            if len(message.command) < 2:
                await message.reply("<b>Usage:</b> <code>/ban [user_id]</code>")
                return
            try:
                target_id = int(message.command[1])
                await worker_db.add_ban_user(target_id)
                await message.reply(f"<b>✅ User {target_id} has been banned from this bot!</b>")
            except ValueError:
                await message.reply("<b>❌ Invalid User ID.</b>")

        @app.on_message(filters.command("unban") & filters.private)
        async def handle_unban(client: Client, message: Message):
            if not await is_admin(message.from_user.id):
                return
            if len(message.command) < 2:
                await message.reply("<b>Usage:</b> <code>/unban [user_id]</code>")
                return
            try:
                target_id = int(message.command[1])
                await worker_db.del_ban_user(target_id)
                await message.reply(f"<b>✅ User {target_id} has been unbanned from this bot!</b>")
            except ValueError:
                await message.reply("<b>❌ Invalid User ID.</b>")

        # =====================================================================
        # NEW: /ping, /id, /users (admin tools)
        # =====================================================================

        @app.on_message(filters.command("ping") & filters.private)
        async def handle_ping(client: Client, message: Message):
            import time
            start = time.perf_counter()
            msg = await message.reply("🏓 <b>Pong!</b>")
            latency = (time.perf_counter() - start) * 1000
            await msg.edit_text(
                f"🏓 <b>Pong!</b>\n\n"
                f"<blockquote>◈ Latency: <code>{latency:.2f} ms</code>\n"
                f"◈ Bot: @{me.username}</blockquote>"
            )

        @app.on_message(filters.command("id") & filters.private)
        async def handle_id(client: Client, message: Message):
            user = message.from_user
            safe_name = _html.escape(user.first_name or "")
            text = (
                f"<b>🆔 Your Info</b>\n\n"
                f"<blockquote>"
                f"◈ <b>User ID:</b> <code>{user.id}</code>\n"
                f"◈ <b>Name:</b> {safe_name}\n"
                f"◈ <b>Username:</b> @{user.username or 'N/A'}\n"
                f"◈ <b>Bot:</b> @{me.username}"
                f"</blockquote>"
            )
            await message.reply(text)

        @app.on_message(filters.command("users") & filters.private)
        async def handle_users_count(client: Client, message: Message):
            if not await is_admin(message.from_user.id):
                return
            total = await worker_db.total_users()
            banned = await worker_db.get_ban_users()
            admins = await worker_db.get_all_admins()
            await message.reply(
                f"<b>👥 Bot Users</b>\n\n"
                f"<blockquote>"
                f"◈ <b>Total Users:</b> <code>{total}</code>\n"
                f"◈ <b>Banned:</b> <code>{len(banned)}</code>\n"
                f"◈ <b>Admins:</b> <code>{len(admins)}</code>"
                f"</blockquote>"
            )


        # =====================================================================
        # START THE CLIENT
        # =====================================================================

        try:
            await app.start()
            app.set_parse_mode(ParseMode.HTML)

            me = getattr(app, "me", None) or await app.get_me()
            # command menus (users / admins) + scheduled-broadcast loop
            await clone_extras.after_start(app, ctx)
            app._videl_ctx = ctx

            log.info(f"Worker started: @{me.username} (ID: {bot_id})")

            async with self._lock:
                self.workers[bot_id] = app

        except Exception:
            for task in getattr(ctx, "tasks", []):
                task.cancel()
            if _client_still_running(app):
                try:
                    await asyncio.wait_for(app.stop(block=True), timeout=3.0)
                except Exception:
                    self._uncertain_stops[bot_id] = app
                if _client_still_running(app):
                    self._uncertain_stops[bot_id] = app
            # Telegram/client exceptions may include token-bearing URLs.
            log.error(f"Failed to start worker {bot_id}.")
            raise

    async def _start_manager_worker_locked(self, bot_doc: dict):
        bot_id = bot_doc["_id"]
        async with self._lock:
            if bot_id in self.workers:
                log.warning("Worker %s already running, skipping", bot_id)
                return

        try:
            token = decrypt_token(bot_doc["bot_token_encrypted"])
        except Exception:
            raise RuntimeError("Clone credential unavailable") from None

        import config as host_config
        source_root = Path(__file__).resolve().parents[2] / "nobara_worker"
        runtime_root = Path(os.environ.get("NOBARA_RUNTIME_ROOT", "/tmp/videl-nobara"))
        workdir = runtime_root / str(bot_id)
        workdir.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            workdir.chmod(0o700)
        except OSError:
            pass
        # Upstream code reads these assets relative to cwd; keep mutable state
        # and downloads clone-local while sharing immutable package assets.
        clone_package_data = workdir / "Nobara"
        clone_package_data.mkdir(exist_ok=True)
        for asset in ("resources", "fonts"):
            link = clone_package_data / asset
            if not link.exists() and not link.is_symlink():
                link.symlink_to(source_root / "Nobara" / asset, target_is_directory=True)
        (clone_package_data / "downloads").mkdir(exist_ok=True)
        (workdir / "tmp").mkdir(exist_ok=True)
        import shutil
        for filename in ("trivia.json", "sudoers.json"):
            source = source_root / filename
            target = workdir / filename
            if not target.exists() and source.is_file():
                shutil.copy2(source, target)
        clone_db_name = f"VidelNobaraClone_{bot_id}"
        worker_settings = bot_doc.get("settings")
        worker_settings = worker_settings if isinstance(worker_settings, dict) else {}
        encrypted_music_session = str(worker_settings.get("nobara_music_session_encrypted") or "").strip()
        music_session = ""
        if encrypted_music_session:
            if not encrypted_music_session.startswith("enc:"):
                raise RuntimeError("Manager music session is not stored encrypted")
            try:
                music_session = decrypt_token(encrypted_music_session)
            except Exception:
                raise RuntimeError("Manager music session cannot be decrypted; verify ENCRYPTION_KEY") from None
        else:
            # Backward-compatible operator secret for existing deployments only.
            music_session_key = f"NOBARA_MUSIC_SESSION_{bot_id}"
            music_session = os.environ.get(music_session_key, "").strip()
        support_link = str(worker_settings.get("nobara_support_link") or "").strip()
        environment = {
            "PATH": os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin"),
            "HOME": str(workdir),
            "TMPDIR": str(workdir / "tmp"),
            "TMP": str(workdir / "tmp"),
            "TEMP": str(workdir / "tmp"),
            "LANG": os.environ.get("LANG", "C.UTF-8"),
            "LC_ALL": os.environ.get("LC_ALL", "C.UTF-8"),
            "TZ": os.environ.get("TZ", "Asia/Kolkata"),
            "PYTHONUNBUFFERED": "1",
            "PYTHONPATH": str(source_root),
            "NOBARA_API_ID": str(API_ID),
            "NOBARA_API_HASH": str(API_HASH),
            "NOBARA_BOT_TOKEN": token,
            "NOBARA_BOT_ID": str(bot_id),
            "NOBARA_BOT_NAME": f"videl_clone_{bot_id}",
            "NOBARA_BOT_USERNAME": str(bot_doc.get("bot_username", "")),
            "NOBARA_OWNER_ID": str(bot_doc["owner_id"]),
            "NOBARA_LOG_CHANNEL": str(bot_doc.get("log_channel_id", 0) or 0),
            "NOBARA_MONGODB_URI": str(host_config.MONGO_URI),
            "NOBARA_DATABASE_NAME": clone_db_name,
            "NOBARA_REGISTRY_DATABASE": str(getattr(host_config, "FS_DB_NAME", "")),
            "NOBARA_RUNTIME_ID": str(bot_id),
        }
        # Per-clone private dashboard settings are preferred. Never forward a
        # shared session to every worker or inherit arbitrary host environment.
        if music_session:
            environment["NOBARA_MUSIC_SESSION"] = music_session
        if support_link:
            environment["NOBARA_SUPPORT_CHAT_LINK"] = support_link
        redacted_values = [token, str(host_config.MONGO_URI), str(API_HASH)]
        if music_session:
            redacted_values.append(music_session)
        if support_link:
            redacted_values.append(support_link)

        # Optional operator-managed upstream API credentials are allow-listed;
        # arbitrary host environment variables are never inherited by a clone.
        for optional_key in ("NOBARA_ARQ_API_KEY", "NOBARA_BRAINSHOP_KEY",
                             "NOBARA_OPENAI_KEY", "NOBARA_LYRICS_GENIUS_TOKEN"):
            if os.environ.get(optional_key):
                environment[optional_key] = os.environ[optional_key]

        worker_logger = logging.getLogger(f"nobara.clone.{bot_id}")
        worker_logger.setLevel(logging.INFO)
        worker_logger.propagate = False
        worker_log_handler = RotatingFileHandler(
            workdir / "supervisor.log", maxBytes=5 * 1024 * 1024, backupCount=2,
            encoding="utf-8",
        )
        worker_log_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        worker_logger.addHandler(worker_log_handler)
        try:
            (workdir / "supervisor.log").chmod(0o600)
        except OSError:
            pass
        redacted_values.extend(environment[key] for key in (
            "NOBARA_ARQ_API_KEY", "NOBARA_BRAINSHOP_KEY", "NOBARA_OPENAI_KEY",
            "NOBARA_LYRICS_GENIUS_TOKEN"
        ) if key in environment)

        def close_worker_log():
            if worker_log_handler in worker_logger.handlers:
                worker_logger.removeHandler(worker_log_handler)
            worker_log_handler.close()

        def redacted_log_line(line):
            for secret in redacted_values:
                if secret:
                    line = line.replace(secret, "[redacted]")
            return line[:4000]

        process = None
        pump_task = None
        ready = asyncio.get_running_loop().create_future()
        try:
            process = await asyncio.create_subprocess_exec(
                os.environ.get("NOBARA_PYTHON", sys.executable), str(source_root / "run_clone.py"),
                cwd=str(workdir), env=environment,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )

            async def drain_output():
                try:
                    while line := await process.stdout.readline():
                        text = redacted_log_line(line.decode("utf-8", "replace").strip())
                        if text:
                            worker_logger.info("%s", text)
                        if text.startswith("VIDEL_CLONE_ERROR:"):
                            await self._report_runtime_failure(bot_doc, text.split(":", 1)[1])
                        if text.startswith("NOBARA_READY:") and not ready.done():
                            try:
                                _, raw_id, username = text.split(":", 2)
                                ready.set_result(SimpleNamespace(id=int(raw_id), username=username))
                            except (ValueError, TypeError):
                                ready.set_exception(RuntimeError("Invalid Manager readiness response"))
                        elif text.startswith("NOBARA_START_ERROR") and not ready.done():
                            ready.set_exception(RuntimeError("Manager clone startup failed"))
                finally:
                    close_worker_log()
                    if not ready.done():
                        ready.set_exception(RuntimeError("Manager clone exited before startup completed"))

            pump_task = asyncio.create_task(drain_output(), name=f"nobara-output-{bot_id}")
            try:
                identity = await asyncio.wait_for(ready, timeout=180)
            except asyncio.TimeoutError:
                raise RuntimeError("Manager clone startup timed out") from None
            if identity.id != bot_id or process.returncode is not None:
                raise RuntimeError("Manager clone identity could not be confirmed")
            worker = _ManagerWorkerProcess(bot_id, process, identity, pump_task, bot_doc)
            async with self._lock:
                if process.returncode is not None:
                    raise RuntimeError("Manager clone exited during startup")
                self.workers[bot_id] = worker
            worker._monitor_task = asyncio.create_task(
                self._monitor_manager_exit(worker), name=f"manager-exit-{bot_id}")
            log.info("Manager clone started: @%s (ID: %s; profile=Manager)", identity.username, bot_id)
        except Exception:
            if process is not None and process.returncode is None:
                try:
                    os.killpg(process.pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError, AttributeError):
                    process.terminate()
                try:
                    await asyncio.wait_for(process.wait(), timeout=5)
                except asyncio.TimeoutError:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError, AttributeError):
                        process.kill()
                    await process.wait()
            if pump_task and not pump_task.done():
                pump_task.cancel()
                await asyncio.gather(pump_task, return_exceptions=True)
            close_worker_log()
            log.error("Manager clone start failed for %s.", bot_id)
            raise

    async def _stop_worker_locked(self, bot_id: int) -> bool:
        """Stop a worker while the caller holds that bot's operation lock."""
        async with self._lock:
            app = self.workers.pop(bot_id, None) or self._uncertain_stops.pop(bot_id, None)
        if app:
            for task in getattr(getattr(app, "_videl_ctx", None), "tasks", []):
                task.cancel()
            stop_timeout = 20.0 if isinstance(app, _ManagerWorkerProcess) else 3.0
            try:
                await asyncio.wait_for(app.stop(block=True), timeout=stop_timeout)
                if _client_still_running(app):
                    self._uncertain_stops[bot_id] = app
                    log.warning("Worker stop could not be confirmed: %s.", bot_id)
                else:
                    log.info("Worker stopped: %s", bot_id)
            except Exception:
                self._uncertain_stops[bot_id] = app
                log.error("Error stopping worker %s.", bot_id)
        return bot_id not in self._uncertain_stops

    async def stop_worker(self, bot_id: int):
        """Stop a worker; block profile changes when stopping is uncertain."""
        async with self._operation_lock(bot_id):
            return await self._stop_worker_locked(bot_id)

    async def restart_worker(self, bot_id: int):
        """Atomically restart one running clone from its latest saved registry settings."""
        bot_doc = None
        try:
            async with self._operation_lock(bot_id):
                bot_doc = await main_db.get_bot(bot_id)
                if not bot_doc or bot_doc.get("is_deleted"):
                    raise RuntimeError("Clone record is unavailable")
                if bot_doc.get("clone_profile", "filestore") not in {"filestore", "nobara"}:
                    raise RuntimeError("Unsupported clone profile")
                if self.get_worker(bot_id) is None:
                    raise RuntimeError("Clone is not running")
                if not await self._stop_worker_locked(bot_id):
                    raise RuntimeError("Previous clone stop could not be confirmed")
                # Re-read after shutdown so settings changed during the stop are
                # applied, while rejecting deletion/profile changes mid-restart.
                fresh = await main_db.get_bot(bot_id)
                if (not fresh or fresh.get("is_deleted")
                        or fresh.get("clone_profile", "filestore") != bot_doc.get("clone_profile", "filestore")):
                    raise RuntimeError("Clone record changed during restart")
                bot_doc = fresh
                await self._start_worker_locked(bot_doc)
        except Exception as exc:
            if bot_doc:
                await self._report_start_failure(bot_doc, exc)
            raise

    async def stop_all_workers(self):
        """Stop all running worker bots."""
        async with self._lock:
            bot_ids = list(set(self.workers) | set(self._uncertain_stops))

        for bot_id in bot_ids:
            await self.stop_worker(bot_id)

        if self._uncertain_stops:
            log.warning("Some worker stops could not be confirmed.")
        else:
            log.info("All workers stopped")

    def get_worker(self, bot_id: int) -> Client | _ManagerWorkerProcess | None:
        """Get a locally observed live worker; reap exited Manager processes."""
        worker = self.workers.get(bot_id)
        if isinstance(worker, _ManagerWorkerProcess) and not worker.is_connected:
            # Let the exit monitor drain the final output and emit diagnostics first.
            if not worker._monitor_task or worker._monitor_task.done():
                if self.workers.get(bot_id) is worker:
                    self.workers.pop(bot_id, None)
            return None
        if worker is not None and not isinstance(worker, _ManagerWorkerProcess):
            # Only reap a Pyrogram client when its lifecycle state explicitly
            # confirms disconnection. Test doubles and alternate client types
            # may not expose these properties; absence is not proof of death.
            if (getattr(worker, "is_connected", None) is False
                    and getattr(worker, "is_initialized", None) is False):
                if self.workers.get(bot_id) is worker:
                    self.workers.pop(bot_id, None)
                return None
        return worker

    def get_worker_profile(self, bot_id: int) -> str | None:
        """Report the runtime type actually held by this process for one clone."""
        worker = self.get_worker(bot_id)
        if worker is None:
            return None
        return "nobara" if isinstance(worker, _ManagerWorkerProcess) else "filestore"

    @property
    def active_count(self) -> int:
        """Number of locally observed live workers."""
        for bot_id in list(self.workers):
            self.get_worker(bot_id)
        return len(self.workers)

# =============================================================================
# AUTO-DELETE HELPER
# =============================================================================
async def _schedule_delete(
    client: Client,
    messages: list,
    notification: Message,
    delay: int,
    reload_url: str | None,
):
    """Schedule auto-deletion of messages after a delay."""
    await asyncio.sleep(delay)

    for msg in messages:
        try:
            await msg.delete()
        except Exception as e:
            log.error(f"Error deleting message {msg.id}: {e}")

    try:
        keyboard = None
        if reload_url:
            keyboard = InlineKeyboardMarkup([
                [InlineKeyboardButton("📥 Get File Again", url=reload_url)]
            ])

        await notification.edit(
            "<b>🗑 Your files have been auto-deleted.</b>\n\n"
            "<blockquote>Click below to retrieve them again.</blockquote>",
            reply_markup=keyboard,
        )
    except Exception as e:
        log.error(f"Error updating deletion notification: {e}")


# =============================================================================
# GLOBAL WORKER ENGINE SINGLETON
# =============================================================================

worker_engine = WorkerEngine()
