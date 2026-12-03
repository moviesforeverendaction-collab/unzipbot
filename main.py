import asyncio
import logging

from config import API_HASH, API_ID, BOT_TOKEN, ensure_dirs
from core import bot_client, rich, session as sessions, uploader
from core.db import close_db

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
# The library narrates every connection at INFO level. The logger is still
# named "pyrogram" — cbgram installs under that module name and only aliases it
# as `cbgram`, so renaming this would leave the connection chatter switched on.
logging.getLogger("pyrogram").setLevel(logging.WARNING)
logger = logging.getLogger("unzipbot")

SWEEP_INTERVAL = 300


async def _sweep_sessions() -> None:
    """Reclaim disk from sessions the user walked away from."""
    while True:
        await asyncio.sleep(SWEEP_INTERVAL)
        dropped = sessions.sweep_expired()
        for user_id in dropped:
            uploader.forget(user_id)
        if dropped:
            logger.info("Cleared %d idle session(s)", len(dropped))


async def main() -> None:
    missing = [
        name for name, value in
        (("BOT_TOKEN", BOT_TOKEN), ("API_ID", API_ID), ("API_HASH", API_HASH))
        if not value
    ]
    if missing:
        raise SystemExit(f"Missing required environment variable(s): {', '.join(missing)}")

    ensure_dirs()
    client = bot_client.create_bot_client()
    sweeper = asyncio.create_task(_sweep_sessions())
    started = False

    try:
        await client.start()
        started = True
        me = await client.get_me()
        logger.info("Running as @%s", me.username)
        await asyncio.Event().wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        logger.info("Shutting down")
    finally:
        sweeper.cancel()
        # Await it: cancelling alone leaves the task pending at loop teardown,
        # which prints "Task was destroyed but it is pending" on every shutdown.
        try:
            await sweeper
        except asyncio.CancelledError:
            pass
        # Guard the stop: if start() raised, stopping an unstarted client raises
        # again and buries the error that actually mattered.
        if started:
            try:
                await client.stop()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Error while stopping the client: %s", exc)
        await rich.close()
        await close_db()


if __name__ == "__main__":
    # uvloop is a drop-in, much faster event loop on Linux (where the bot is
    # deployed). It doesn't exist on Windows, so it's optional.
    try:
        import uvloop
        uvloop.install()
    except ImportError:
        pass
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
