"""Upload extracted files with bounded retries and Telegram-aware pacing."""
import asyncio
import logging
import shutil
import time
from pathlib import Path
from typing import Callable, Optional

from cbgram import Client, enums
from cbgram.errors import FloodWait

from config import (
    AUDIO_EXTENSIONS,
    MAX_FILE_SIZE,
    MAX_FLOOD_WAIT,
    STREAMABLE_VIDEO_EXTENSIONS,
    UPLOAD_INTERVAL,
    UPLOAD_INTERVAL_MAX,
)
from core import transfer_gate
from core.splitter import SplitError, split_file

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int], object]

_last_send: dict[int, float] = {}
_cooldown_until: dict[int, float] = {}
_gap: dict[int, float] = {}
_send_locks: dict[int, asyncio.Lock] = {}
_EASE = 0.85
_MAX_ATTEMPTS = 4


def _send_lock(chat_id: int) -> asyncio.Lock:
    lock = _send_locks.get(chat_id)
    if lock is None:
        lock = asyncio.Lock()
        _send_locks[chat_id] = lock
    return lock


async def _pace(chat_id: int) -> None:
    await transfer_gate.wait()
    now = time.monotonic()
    earliest = max(
        _last_send.get(chat_id, 0.0) + _gap.get(chat_id, UPLOAD_INTERVAL),
        _cooldown_until.get(chat_id, 0.0),
    )
    if earliest > now:
        await asyncio.sleep(earliest - now)
    _last_send[chat_id] = time.monotonic()


def forget(chat_id: int) -> None:
    _last_send.pop(chat_id, None)
    _cooldown_until.pop(chat_id, None)
    _gap.pop(chat_id, None)


async def send_file(
    client: Client,
    chat_id: int,
    path: Path,
    caption: str = "",
    progress: Optional[ProgressCallback] = None,
) -> Optional[str]:
    """Upload a file, splitting it when necessary. Return an error on failure."""
    parts: list[Path] = []
    try:
        parts = await asyncio.to_thread(split_file, path, MAX_FILE_SIZE)
        total = len(parts)
        for index, part in enumerate(parts, start=1):
            part_caption = caption
            if total > 1:
                part_caption = f"{caption}\nPart {index}/{total}".strip()
            error = await _send_one(client, chat_id, part, part_caption, progress)
            if error:
                return error
        return None
    except SplitError as exc:
        return str(exc)
    except OSError as exc:
        return f"Could not read file: {exc}"
    finally:
        _remove_generated_parts(path, parts)


def _remove_generated_parts(source: Path, parts: list[Path]) -> None:
    if parts == [source]:
        return
    parts_dir = source.parent / f"{source.stem}_parts"
    if not parts or all(part.parent == parts_dir for part in parts):
        shutil.rmtree(parts_dir, ignore_errors=True)


async def _send_one(
    client: Client,
    chat_id: int,
    path: Path,
    caption: str,
    progress: Optional[ProgressCallback],
) -> Optional[str]:
    suffix = path.suffix.lower()
    kwargs = {
        "chat_id": chat_id,
        "caption": caption,
        "parse_mode": enums.ParseMode.HTML,
        "progress": progress,
    }
    send_as_document = False

    async with _send_lock(chat_id):
        for attempt in range(_MAX_ATTEMPTS):
            await _pace(chat_id)
            try:
                if not send_as_document and suffix in STREAMABLE_VIDEO_EXTENSIONS:
                    await client.send_video(video=str(path), supports_streaming=True, **kwargs)
                elif not send_as_document and suffix in AUDIO_EXTENSIONS:
                    await client.send_audio(audio=str(path), **kwargs)
                else:
                    await client.send_document(document=str(path), force_document=True, **kwargs)
                _recover_gap(chat_id)
                return None
            except FloodWait as exc:
                wait_seconds = int(getattr(exc, "value", 0) or 0)
                if wait_seconds > MAX_FLOOD_WAIT:
                    return f"Telegram requested a {wait_seconds}s pause."
                wait_seconds = max(wait_seconds, 1)
                await transfer_gate.block(wait_seconds)
                _cooldown_until[chat_id] = max(
                    _cooldown_until.get(chat_id, 0.0),
                    time.monotonic() + wait_seconds + 1,
                )
                _gap[chat_id] = min(
                    UPLOAD_INTERVAL_MAX,
                    max(UPLOAD_INTERVAL, _gap.get(chat_id, UPLOAD_INTERVAL) * 2),
                )
                logger.info(
                    "Upload FloodWait %ss for %s (attempt %d)",
                    wait_seconds, path.name, attempt + 1,
                )
            except Exception as exc:  # noqa: BLE001 - retries are bounded below
                logger.warning(
                    "Upload failed for %s (attempt %d): %s",
                    path.name, attempt + 1, exc,
                )
                if (
                    not send_as_document
                    and suffix in STREAMABLE_VIDEO_EXTENSIONS | AUDIO_EXTENSIONS
                    and _is_media_rejection(exc)
                ):
                    send_as_document = True
                    continue
                if attempt == _MAX_ATTEMPTS - 1:
                    return f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(min(2 ** attempt, 8))

    return "Upload failed after retries."


def _recover_gap(chat_id: int) -> None:
    gap = _gap.get(chat_id, UPLOAD_INTERVAL)
    if gap > UPLOAD_INTERVAL:
        _gap[chat_id] = max(UPLOAD_INTERVAL, gap * _EASE)


def _is_media_rejection(error: Exception) -> bool:
    message = str(error).lower()
    return any(
        phrase in message
        for phrase in ("unsupported", "invalid media", "media type", "cannot parse")
    )
