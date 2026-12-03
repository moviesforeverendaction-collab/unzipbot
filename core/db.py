"""Upload logging. Optional: with no MONGO_URI configured the bot just skips it."""
import logging
from datetime import datetime, timezone
from typing import Any

from config import DB_NAME, MONGO_URI

logger = logging.getLogger(__name__)

_client = None
_db = None
_disabled = not MONGO_URI


def _get_db():
    global _client, _db
    if _db is None:
        from motor.motor_asyncio import AsyncIOMotorClient

        _client = AsyncIOMotorClient(MONGO_URI, serverSelectionTimeoutMS=5000)
        _db = _client[DB_NAME]
    return _db


async def log_uploads(rows: list[dict[str, Any]]) -> bool:
    """Write a round's rows in one call.

    Inserting per file used to put a database round-trip on the upload path for
    every single file in a batch; a 100-file round now costs one.
    """
    if _disabled or not rows:
        return False
    now = datetime.now(timezone.utc)
    for row in rows:
        row["timestamp"] = now
    try:
        # Unordered so one bad row does not stop the rest from being written.
        await _get_db().upload_logs.insert_many(rows, ordered=False)
        return True
    except Exception as exc:  # noqa: BLE001 - logging must never break an upload
        logger.warning("Could not log uploads: %s", exc)
        return False


async def close_db() -> None:
    global _client, _db
    if _client is not None:
        _client.close()
        _client = None
        _db = None
