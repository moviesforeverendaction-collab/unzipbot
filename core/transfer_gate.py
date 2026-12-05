"""Shared cooldown for Telegram transfers made by this bot token."""
import asyncio
import time

_cooldown_until = 0.0
_cooldown_lock = asyncio.Lock()


async def wait() -> None:
    """Wait until a FloodWait cooldown affecting the bot has ended."""
    while True:
        async with _cooldown_lock:
            delay = _cooldown_until - time.monotonic()
        if delay <= 0:
            return
        await asyncio.sleep(delay)


async def block(seconds: int) -> None:
    """Extend the shared cooldown after Telegram asks the bot to slow down."""
    global _cooldown_until
    until = time.monotonic() + max(1, seconds) + 1
    async with _cooldown_lock:
        _cooldown_until = max(_cooldown_until, until)
