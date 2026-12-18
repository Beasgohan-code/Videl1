"""Run one isolated Nobara clone instance under the Videl clone supervisor."""
import asyncio
import os
import signal
import sys


async def _run():
    from Nobara import app, log, ptb, scheduler, telebot
    from Nobara.__main__ import load_all_modules
    from Nobara.admin.roleassign import ensure_owner_is_hokage
    from Nobara.database import setup_indexes
    from Nobara.helper import state as nobara_state
    initialize_services = nobara_state.initialize_services
    from config import config
    from motor.motor_asyncio import AsyncIOMotorClient
    from pyrogram import ContinuePropagation, filters
    from pyrogram.handlers import CallbackQueryHandler, MessageHandler
    from datetime import datetime, timezone
    import time

    ensure_owner_is_hokage()
    load_all_modules()
    registry_client = AsyncIOMotorClient(config.MONGODB_URI)
    registry_db = registry_client[os.environ["NOBARA_REGISTRY_DATABASE"]]
    last_activity_write = 0.0

    async def record_activity(_client, _update):
        nonlocal last_activity_write
        now_mono = time.monotonic()
        if now_mono - last_activity_write >= 60:
            last_activity_write = now_mono
            try:
                await registry_db.registered_bots.update_one(
                    {"_id": config.BOT_ID, "clone_profile": "nobara"},
                    {"$set": {"last_active": datetime.now(timezone.utc)}},
                )
            except Exception:
                log.warning("Clone activity heartbeat could not be recorded")
        raise ContinuePropagation

    app.add_handler(MessageHandler(record_activity), group=-1)
    app.add_handler(CallbackQueryHandler(record_activity), group=-1)
    initialize_services()
    await setup_indexes()

    await app.start()
    try:
        await telebot.start(bot_token=config.BOT_TOKEN)
        await ptb.initialize()
        await ptb.start()
        if ptb.updater is not None:
            await ptb.updater.start_polling(drop_pending_updates=True)
        scheduler.start()
        me = await app.get_me()
        print(f"NOBARA_READY:{me.id}:{me.username or ''}", flush=True)

        stopping = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, stopping.set)
            except (NotImplementedError, RuntimeError):
                pass
        await stopping.wait()
    finally:
        try:
            if scheduler.running:
                scheduler.shutdown(wait=False)
        except Exception:
            pass
        try:
            if ptb.updater is not None and ptb.updater.running:
                await ptb.updater.stop()
            if ptb.running:
                await ptb.stop()
            await ptb.shutdown()
        except Exception:
            log.exception("PTB shutdown failed")
        try:
            if telebot.is_connected():
                await telebot.disconnect()
        except Exception:
            pass
        try:
            if app.is_connected:
                await app.stop()
        except Exception:
            pass
        try:
            if nobara_state.state is not None:
                await nobara_state.state.aclose()
        except Exception:
            pass
        registry_client.close()
        try:
            from Nobara.database import client as nobara_mongo, MCL as nobara_sync_mongo
            nobara_mongo.close()
            nobara_sync_mongo.close()
        except Exception:
            pass


def main():
    required = ("NOBARA_BOT_TOKEN", "NOBARA_BOT_ID", "NOBARA_API_ID", "NOBARA_API_HASH",
                "NOBARA_OWNER_ID", "NOBARA_MONGODB_URI", "NOBARA_DATABASE_NAME")
    missing = [key for key in required if not os.environ.get(key)]
    if missing:
        raise SystemExit("Missing required clone runtime configuration")
    import uvloop
    uvloop.install()
    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
