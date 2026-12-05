import asyncio
import logging
import os
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from cbgram import Client, enums, filters
from cbgram.errors import FloodWait, MessageNotModified
from cbgram.types import CallbackQuery, Message

from config import (
    API_HASH,
    API_ID,
    BANNER_URL,
    BOT_TOKEN,
    MAX_ARCHIVE_SIZE,
    MAX_FLOOD_WAIT,
    MAX_FILES_PER_BATCH,
    MAX_TOTAL_EXTRACTED,
    PAGE_SIZE,
    PROGRESS_MIN_SIZE,
    SLEEP_THRESHOLD,
    STATUS_EDIT_INTERVAL,
    TRANSFER_CONCURRENCY,
    WORKERS,
)
from core import rich, session as sessions, transfer_gate
from core.db import log_uploads
from core.extractor import (
    ArchiveError,
    BackendMissing,
    detect_archive_type,
    extract,
    list_entries,
    needs_password,
    probe,
)
from core.session import Session
from core.uploader import forget as forget_pacing, send_file
from core.validator import check_file
from core.volumes import assemble, detect_volume, missing_volumes
from utils import views
from utils.callback_data import make_callback, parse_callback
from utils.helpers import (
    base_name,
    cleanup_user,
    format_size,
    parent_dir,
    sanitize_filename,
    user_archive_dir,
    user_extracted_dir,
)
from utils.keyboards import (
    ButtonStyle,
    Keyboard,
    action_menu,
    batch_done_menu,
    file_list_keyboard,
    password_menu,
    to_bot_api,
    to_pyrogram,
)

logger = logging.getLogger(__name__)

# A screen is (rich_html, plain_html) — see utils.views.
Screen = tuple[str, str]

# Files probed in parallel before a round starts. Each check is a short ffprobe
# process, so this is about hiding their latency, not using many cores.
_PROBE_WORKERS = 8
_document_locks: dict[int, asyncio.Lock] = {}
_download_slots = asyncio.Semaphore(1)


def _document_lock(user_id: int) -> asyncio.Lock:
    lock = _document_locks.get(user_id)
    if lock is None:
        lock = asyncio.Lock()
        _document_locks[user_id] = lock
    return lock


def create_bot_client() -> Client:
    """Build the client. Called from inside the running loop to bind it correctly."""
    client = Client(
        "unzip_bot",
        api_id=API_ID,
        api_hash=API_HASH,
        bot_token=BOT_TOKEN,
        # Chunking and connection pooling belong to cbgram's Rust transfer
        # engine; this only bounds how many transfers may run concurrently.
        max_concurrent_transmissions=TRANSFER_CONCURRENCY,
        workers=WORKERS,
        sleep_threshold=SLEEP_THRESHOLD,
    )
    # Registration order is significant: within a handler group only the first
    # matching handler runs, so commands must be checked before the catch-all
    # text handler.
    client.on_message(filters.private & filters.command(["start", "help", "cancel"]))(on_command)
    client.on_message(filters.private & filters.document)(on_document)
    client.on_message(filters.private & filters.text)(on_text)
    client.on_callback_query()(on_callback)
    return client


# --------------------------------------------------------------------------- #
# Rendering
# --------------------------------------------------------------------------- #

async def _reply(
    client: Client,
    chat_id: int,
    screen: Screen,
    keyboard: Optional[Keyboard] = None,
    photo: Optional[str] = None,
) -> Optional[int]:
    """Send a new message, preferring a rich one. Returns its message_id.

    A rich message embeds `photo` via <img>, so it is only sent separately on the
    plain-text path.
    """
    rich_html, plain_html = screen
    message_id = await rich.send(chat_id, rich_html, to_bot_api(keyboard))
    if message_id is not None:
        return message_id

    if photo:
        try:
            message = await client.send_photo(
                chat_id,
                photo=photo,
                caption=plain_html,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=to_pyrogram(keyboard),
            )
            return message.id
        except Exception as exc:  # noqa: BLE001 - fall back to text if the URL fails
            logger.warning("Banner failed, sending text instead: %s", exc)

    message = await client.send_message(
        chat_id,
        plain_html,
        parse_mode=enums.ParseMode.HTML,
        reply_markup=to_pyrogram(keyboard),
    )
    return message.id


async def _set_status(
    client: Client,
    session: Session,
    screen: Screen,
    keyboard: Optional[Keyboard] = None,
    throttle: bool = False,
) -> None:
    """Rewrite the session's status message.

    Everything the user sees lives in this one message, addressed by id. An
    earlier version passed a CallbackQuery to a helper that called `.edit_text()`
    — a method CallbackQuery does not have — and swallowed the AttributeError, so
    no button ever changed anything on screen.

    `throttle=True` marks a progress update: droppable, and dropped whenever the
    previous edit was recent. Edits are rate-limited by Telegram just like sends,
    and a 200-file batch would otherwise emit thousands of them.
    """
    now = time.monotonic()
    if throttle and now - session.last_status_edit < STATUS_EDIT_INTERVAL:
        return
    session.last_status_edit = now

    rich_html, plain_html = screen
    markup = to_bot_api(keyboard)
    if await rich.edit(session.user_id, session.status_message_id, rich_html, markup):
        return

    try:
        await client.edit_message_text(
            chat_id=session.user_id,
            message_id=session.status_message_id,
            text=plain_html,
            parse_mode=enums.ParseMode.HTML,
            reply_markup=to_pyrogram(keyboard),
        )
    except MessageNotModified:
        pass
    except FloodWait as exc:
        # Never wait out a flood just to refresh a status line; skip this frame.
        logger.info("Skipping status edit, FloodWait %ss", getattr(exc, "value", "?"))
    except Exception as exc:  # noqa: BLE001 - a dead status message must not kill the job
        logger.warning("Could not update status for %s: %s", session.user_id, exc)


def _transfer_reporter(
    client: Client,
    session: Session,
    label: str,
    filename: str = "",
) -> Callable:
    """Build a Pyrogram progress callback that reports speed and ETA.

    This must be a coroutine *function*, not an object with an async `__call__`:
    the library decides how to invoke it with `inspect.iscoroutinefunction()`,
    which is False for a callable instance. It then ran the callback on a worker
    thread and discarded the coroutine it returned — "coroutine was never
    awaited", and no progress was ever displayed. cbgram's Rust engine keeps the
    same contract (see `core_transfer._Progress._report`).
    """
    started = time.monotonic()

    async def report(current: int, total: int) -> None:
        if not total:
            return
        elapsed = time.monotonic() - started
        speed = current / elapsed if elapsed > 0.5 else 0.0
        eta = (total - current) / speed if speed > 0 else None
        await _set_status(
            client,
            session,
            views.transfer(label, current, total, speed, eta, filename),
            throttle=True,
        )

    return report


async def _fail(client: Client, session: Session, title: str, detail: str = "") -> None:
    """Report a terminal error and drop the session."""
    await _set_status(client, session, views.error(title, detail))
    forget_pacing(session.user_id)
    sessions.end(session.user_id)


async def _cancel(
    client: Client, session: Session, callback: Optional[CallbackQuery] = None
) -> None:
    """Kill the session unconditionally. If a batch is running the flag tells
    the loop to stop at the next file; either way the user sees "Cancelled" now
    and doesn't have to wait or press again."""
    session.cancelled = True
    if callback:
        await callback.answer("Cancelled")
    await _set_status(client, session, views.cancelled())
    if not session.busy:
        forget_pacing(session.user_id)
        sessions.end(session.user_id)


# --------------------------------------------------------------------------- #
# Handlers
# --------------------------------------------------------------------------- #

async def on_command(client: Client, message: Message) -> None:
    user_id = message.from_user.id
    command = (message.command[0] if message.command else "").lower()

    if command == "cancel":
        session = sessions.get(user_id)
        if session:
            await _cancel(client, session)
        else:
            await message.reply_text("There is no active operation.")
    elif command == "help":
        await _reply(
            client,
            user_id,
            views.help_screen(MAX_ARCHIVE_SIZE, MAX_TOTAL_EXTRACTED, MAX_FILES_PER_BATCH),
        )
    else:
        await _reply(client, user_id, views.welcome(), photo=BANNER_URL)


async def on_document(client: Client, message: Message) -> None:
    user_id = message.from_user.id
    async with _document_lock(user_id):
        await _handle_document(client, message)


async def _handle_document(client: Client, message: Message) -> None:
    user_id = message.from_user.id
    document = message.document

    existing = sessions.get(user_id)
    if existing and existing.busy:
        await message.reply_text("The previous operation is still running. Use /cancel to stop it.")
        return

    filename = sanitize_filename(document.file_name or "")

    # `movie.zip.001` is a slice of an archive, not an archive. Collect the set
    # first and assemble it once the user says they're done.
    volume = detect_volume(filename)
    if volume:
        await _on_volume(client, message, existing, filename, volume)
        return

    archive_type = detect_archive_type(filename)
    if not archive_type:
        await message.reply_text(
            "Unsupported archive format.\n"
            "Supported: zip, rar, 7z, tar, gz, bz2, xz.\n"
            "Split sets: <code>name.zip.001</code> or <code>name.part1.rar</code>.",
            parse_mode=enums.ParseMode.HTML,
        )
        return

    if document.file_size and document.file_size > MAX_ARCHIVE_SIZE:
        await message.reply_text(
            f"Archive is {format_size(document.file_size)}. "
            f"The limit is {format_size(MAX_ARCHIVE_SIZE)}."
        )
        return

    # A fresh archive replaces whatever came before, including its temp files.
    cleanup_user(user_id)
    forget_pacing(user_id)
    status_id = await _reply(
        client, user_id, views.transfer("Downloading", 0, document.file_size or 1, filename=filename)
    )
    archive_path = user_archive_dir(user_id) / filename
    session = sessions.start(user_id, archive_path, archive_type, status_id)

    downloaded = await _download(client, session, message, archive_path, filename)
    if downloaded is None:
        return

    session.archive_path = downloaded
    await _offer_actions(client, session, filename)


async def _download(
    client: Client,
    session: Session,
    message: Message,
    target: Path,
    label_name: str,
) -> Optional[Path]:
    """Download a document into `target`. None means it failed and was reported."""
    session.busy = True
    result = None
    failure: Optional[str] = None
    try:
        target.unlink(missing_ok=True)
        async with _download_slots:
            for attempt in range(4):
                if session.cancelled:
                    return None
                try:
                    await transfer_gate.wait()
                    result = await client.download_media(
                        message,
                        file_name=str(target),
                        progress=_transfer_reporter(
                            client, session, "Downloading", label_name
                        ),
                    )
                    if result:
                        break
                    failure = "Telegram returned no file."
                    target.unlink(missing_ok=True)
                except FloodWait as exc:
                    wait = int(getattr(exc, "value", 0) or 0)
                    if wait > MAX_FLOOD_WAIT:
                        failure = f"Telegram asked for a {wait}s pause — too long to wait out"
                        break
                    wait = max(wait, 1)
                    await transfer_gate.block(wait)
                    logger.info(
                        "Download FloodWait %ss for %s (attempt %d)",
                        wait, session.user_id, attempt + 1,
                    )
                    target.unlink(missing_ok=True)
                    await asyncio.sleep(wait + 1)
                except Exception as exc:  # noqa: BLE001 - bounded retry for transport errors
                    failure = f"{type(exc).__name__}: {exc}"
                    logger.warning(
                        "Download failed for %s (attempt %d): %s",
                        session.user_id, attempt + 1, exc,
                    )
                    target.unlink(missing_ok=True)
                    if attempt < 3:
                        await asyncio.sleep(min(2 ** attempt, 8))
            else:
                failure = failure or "Download failed after retries."
    finally:
        session.busy = False

    if session.cancelled:
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return None

    if not result:
        await _fail(client, session, "Download failed", failure or "Telegram returned no file.")
        return None
    # download_media may adjust the path (deduplicating names, for instance).
    return Path(result)


async def _offer_actions(
    client: Client, session: Session, filename: str, size: Optional[int] = None
) -> None:
    session.state = "WAIT_ACTION"
    # A RAR set is many files; its archive_path is only the first volume, so the
    # caller passes the real total instead of this stat.
    total = size if size is not None else session.archive_path.stat().st_size
    await _set_status(
        client,
        session,
        views.received(filename, total),
        keyboard=action_menu(),
    )


async def _on_volume(
    client: Client,
    message: Message,
    existing: Optional[Session],
    filename: str,
    volume,
) -> None:
    """Collect one volume of a multi-part set."""
    user_id = message.from_user.id
    archive_type = detect_archive_type(volume.base)
    if not archive_type:
        await message.reply_text("I cannot identify the archive type in that split set.")
        return

    # Reuse the session while it is collecting the same set; otherwise start over.
    same_set = (
        existing is not None
        and existing.state == "COLLECTING"
        and existing.archive_path.name == volume.base
    )
    # An old-style RAR set names its first volume `name.rar`, which on its own
    # looks like a finished archive — so it is already downloaded and sitting in
    # the session. Adopt it instead of wiping it: that file cannot simply be
    # re-sent, because on its own it is handled as a standalone archive again,
    # and the set would never complete.
    adopts_first_volume = (
        not same_set
        and volume.kind == "rar"
        and volume.number > 1
        and existing is not None
        and existing.archive_path.name == volume.base
        and existing.archive_path.exists()
    )

    if same_set:
        session = existing
    elif adopts_first_volume:
        session = existing
        session.volume_kind = "rar"
        session.state = "COLLECTING"
        session.volumes = {1: session.archive_path}
        # Any listing made from that first volume alone is no longer the archive.
        session.items = []
        session.cwd = ""
        session.page = 0
        session.selected.clear()
    else:
        cleanup_user(user_id)
        forget_pacing(user_id)
        status_id = await _reply(
            client, user_id,
            views.transfer("Downloading part", 0, message.document.file_size or 1, filename=filename),
        )
        session = sessions.start(
            user_id, user_archive_dir(user_id) / volume.base, archive_type, status_id
        )
        session.volume_kind = volume.kind
        session.state = "COLLECTING"

    if message.document.file_size:
        collected = sum(p.stat().st_size for p in session.volumes.values() if p.exists())
        if collected + message.document.file_size > MAX_ARCHIVE_SIZE:
            await _fail(
                client, session, "Split set too large",
                f"Combined size would exceed {format_size(MAX_ARCHIVE_SIZE)}.",
            )
            return

    # RAR volumes must keep their own names for rarfile to follow the chain;
    # byte slices can be stored under any name since they get concatenated.
    part_path = user_archive_dir(user_id) / filename
    downloaded = await _download(client, session, message, part_path, filename)
    if downloaded is None:
        return

    session.volumes[volume.number] = downloaded
    await _show_volume_status(client, session)


async def _show_volume_status(client: Client, session: Session) -> None:
    have = set(session.volumes)
    missing = missing_volumes(have)
    keyboard = [
        [("Combine", make_callback("vol", "done"), ButtonStyle.PRIMARY)],
        [("Cancel", make_callback("act", "cancel"), ButtonStyle.DANGER)],
    ]
    await _set_status(
        client,
        session,
        views.volumes_waiting(session.archive_path.name, have, missing),
        keyboard=keyboard,
    )


async def _on_volumes_done(
    client: Client, callback: CallbackQuery, session: Session, value: str
) -> None:
    if not session.volumes:
        await callback.answer("No parts received yet.", show_alert=True)
        return

    missing = missing_volumes(set(session.volumes))
    if missing:
        await callback.answer(
            "Missing part(s): " + ", ".join(f"{n:03d}" for n in missing[:10]) +
            "\nSend the missing parts before combining.",
            show_alert=True,
        )
        return

    await callback.answer()
    session.busy = True
    joined = 0
    try:
        if session.volume_kind == "concat":
            await _set_status(client, session, (
                f"<h4>Combining {len(session.volumes)} parts</h4>",
                f"Combining {len(session.volumes)} parts",
            ))
            session.archive_path = await asyncio.to_thread(
                assemble, dict(session.volumes), session.archive_path
            )
            joined = session.archive_path.stat().st_size
        else:
            # A real RAR set: point at the first volume and let rarfile walk it.
            # Its size is the whole set, not just that first volume.
            joined = sum(p.stat().st_size for p in session.volumes.values() if p.exists())
            session.archive_path = session.volumes[min(session.volumes)]
        session.volumes.clear()
    except OSError as exc:
        if not session.cancelled:
            await _fail(client, session, "Could not join the parts", str(exc))
        return
    finally:
        session.busy = False

    if session.cancelled:
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return

    await _offer_actions(client, session, session.archive_path.name, joined)


async def on_text(client: Client, message: Message) -> None:
    """A plain message is the password when we're waiting for one."""
    user_id = message.from_user.id
    session = sessions.get(user_id)

    if not session or session.state != "WAIT_PASSWORD_REPLY":
        await message.reply_text("Send an archive file. Use /help for details.")
        return

    session.password = message.text
    try:
        # Don't leave the password sitting in the chat history.
        await message.delete()
    except Exception:  # noqa: BLE001 - deletion needs rights we may not have
        pass

    await _open_archive(client, session)


async def on_callback(client: Client, callback: CallbackQuery) -> None:
    action, value = parse_callback(callback.data or "")

    if action == "noop":
        await callback.answer()
        return

    session = sessions.get(callback.from_user.id)
    if not session:
        await callback.answer("That session expired — send the archive again.", show_alert=True)
        return

    # A cancel has to get through mid-batch. It is handled here rather than
    # falling through, so the live status message keeps being the one that gets
    # edited — the button may have been tapped on an older message.
    if session.busy:
        if action == "act" and value == "cancel":
            await _cancel(client, session, callback)
        else:
            await callback.answer("Still working on it…", show_alert=True)
        return

    # A callback can arrive from an older copy of the menu. Do not move the
    # session's active message back to that old menu; doing so makes the next
    # navigation update appear to stop working.
    if callback.message and callback.message.id != session.status_message_id:
        await callback.answer("This menu is out of date. Use the latest one.", show_alert=True)
        return

    allowed_states = {
        "pwd": {"WAIT_PASSWORD_ASK"},
        "page": {"LISTING"},
        "sel": {"LISTING"},
        "ext": {"LISTING"},
        "vol": {"COLLECTING"},
        "dir": {"LISTING"},
        "up": {"LISTING"},
        "root": {"LISTING"},
        "list": {"LISTING"},
    }
    if action == "act" and value == "cancel":
        expected = None
    elif action == "act":
        expected = {"extract": {"WAIT_ACTION"}, "done": {"LISTING"}}.get(value)
    else:
        expected = allowed_states.get(action)
    if not (action == "act" and value == "cancel"):
        if expected is None or session.state not in expected:
            await callback.answer("That button is no longer active.", show_alert=True)
            return

    handlers = {
        "act": _on_action,
        "pwd": _on_password_choice,
        "page": _on_page,
        "sel": _on_select,
        "ext": _on_extract,
        "vol": _on_volumes_done,
        "dir": _on_dir,
        "up": _on_up,
        "root": _on_root,
        "list": _on_list,
    }
    handler = handlers.get(action)
    if handler is None:
        await callback.answer("Invalid action.", show_alert=True)
        return
    await handler(client, callback, session, value)


async def _on_action(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    if value == "cancel":
        await _cancel(client, session, callback)
        return

    if value == "done":
        # The explicit "I'm finished" — the only thing besides Cancel that frees
        # the held archive.
        await callback.answer("Closed")
        await _set_status(client, session, views.released())
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return

    if value != "extract":
        await callback.answer("Invalid action.", show_alert=True)
        return

    session.busy = True
    try:
        await callback.answer()
        password_required = await asyncio.to_thread(
            needs_password, session.archive_path, session.archive_type
        )
    except Exception as exc:  # noqa: BLE001 - report an archive probe failure
        session.busy = False
        await _fail(client, session, "Could not inspect the archive", str(exc))
        return

    if session.cancelled:
        session.busy = False
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return

    if not password_required:
        # Nothing to ask about — skip straight to reading the archive.
        session.password = None
        await _open_archive(client, session)
        return

    session.busy = False
    session.state = "WAIT_PASSWORD_ASK"
    await _set_status(client, session, views.password_ask(), keyboard=password_menu())


async def _on_password_choice(
    client: Client, callback: CallbackQuery, session: Session, value: str
) -> None:
    if value == "yes":
        session.state = "WAIT_PASSWORD_REPLY"
        await callback.answer()
        await _set_status(client, session, views.password_prompt())
    elif value == "no":
        session.password = None
        # They have been asked; a failure from here on is not a missing answer.
        session.asked_password = True
        await callback.answer()
        await _open_archive(client, session)
    else:
        await callback.answer("Invalid action.", show_alert=True)


async def _on_page(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    try:
        session.page = int(value)
    except (TypeError, ValueError):
        await callback.answer("Bad page number", show_alert=True)
        return
    if session.page < 0:
        await callback.answer("Bad page number", show_alert=True)
        return
    await callback.answer()
    await _show_file_list(client, session)


async def _on_select(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    if value == "all":
        # Only this folder — that is what "here" means, and it keeps the button
        # from quietly queueing 40,000 files in a big archive. Anything already
        # ticked in other folders stays ticked.
        session.selected |= {
            index for index, item in session.entries() if not item["is_dir"]
        }
        toast = f"{len(session.selected)} file(s) selected"
    elif value == "none":
        session.selected.clear()
        toast = "Selection cleared"
    else:
        try:
            index = int(value)
        except ValueError:
            await callback.answer("Bad selection", show_alert=True)
            return
        if not 0 <= index < len(session.items) or session.items[index]["is_dir"]:
            await callback.answer("That file is no longer in the list.", show_alert=True)
            return
        if index in session.selected:
            session.selected.discard(index)
            toast = f"Removed {base_name(session.items[index]['name'])}"
        else:
            session.selected.add(index)
            toast = f"Added {base_name(session.items[index]['name'])}"

    # Redraw before answering so the checkbox visibly moves.
    await _show_file_list(client, session)
    await callback.answer(toast[:200])


async def _on_dir(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    try:
        index = int(value)
    except (TypeError, ValueError):
        await callback.answer("Bad folder", show_alert=True)
        return
    if not 0 <= index < len(session.items) or not session.items[index]["is_dir"]:
        await callback.answer("That folder is no longer in the list.", show_alert=True)
        return
    folder = session.items[index]["name"]
    if parent_dir(folder) != session.cwd:
        await callback.answer("That folder is not in the current view.", show_alert=True)
        return
    session.cwd = folder
    session.page = 0
    await callback.answer()
    await _show_file_list(client, session)


async def _on_up(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    if not session.cwd:
        await callback.answer("Already at the top.", show_alert=True)
        return
    session.cwd = parent_dir(session.cwd)
    session.page = 0
    await callback.answer()
    await _show_file_list(client, session)


async def _on_root(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    session.cwd = ""
    session.page = 0
    await callback.answer()
    await _show_file_list(client, session)


async def _on_list(client: Client, callback: CallbackQuery, session: Session, value: str) -> None:
    """Return to the listing after a batch, with the archive still held."""
    session.state = "LISTING"
    await callback.answer()
    await _show_file_list(client, session)


# --------------------------------------------------------------------------- #
# Archive workflow
# --------------------------------------------------------------------------- #

async def _open_archive(client: Client, session: Session) -> None:
    """Verify the password, read the listing and show it."""
    session.busy = True
    session.state = "READING"
    try:
        await _set_status(client, session, views.opening())
        try:
            # Archive work is synchronous and can run for minutes; a thread keeps
            # the client responsive to pings and callbacks meanwhile.
            await asyncio.to_thread(
                probe, session.archive_path, session.archive_type, session.password
            )
            items = await asyncio.to_thread(
                list_entries, session.archive_path, session.archive_type, session.password
            )
        except BackendMissing as exc:
            # Not a damaged archive — the server just lacks the tool.
            await _fail(client, session, "Can't open RAR archives here", str(exc))
            return
        except ArchiveError as exc:
            # Encryption is not always detectable up front: a 7z with encrypted
            # headers refuses to open instead of reporting a password flag, so
            # the password was never requested and the archive was simply
            # refused. Ask once; a second failure is treated as final.
            if session.password is None and not session.asked_password:
                session.asked_password = True
                session.state = "WAIT_PASSWORD_ASK"
                await _set_status(
                    client, session, views.password_ask(), keyboard=password_menu()
                )
                return
            title = (
                "Wrong password, or the archive is damaged"
                if session.password
                else "Could not open the archive"
            )
            await _fail(client, session, title, str(exc))
            return

        if not any(not item["is_dir"] for item in items):
            await _fail(client, session, "That archive has no files in it")
            return

        session.items = items
        session.cwd = ""
        session.page = 0
        session.selected.clear()
        session.state = "LISTING"
    finally:
        session.busy = False

    if session.cancelled:
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return

    await _show_file_list(client, session)


async def _show_file_list(client: Client, session: Session) -> None:
    entries = session.entries()
    files = session.files
    total_pages = max(1, (len(entries) + PAGE_SIZE - 1) // PAGE_SIZE)
    session.page = max(0, min(session.page, total_pages - 1))
    selected_size = sum(
        session.items[i]["size"] for i in session.selected if i < len(session.items)
    )
    await _set_status(
        client,
        session,
        views.file_list(
            total_files=len(files),
            total_size=sum(f["size"] for f in files),
            path=session.cwd,
            page=session.page + 1,
            total_pages=total_pages,
            selected_count=len(session.selected),
            selected_size=selected_size,
        ),
        keyboard=file_list_keyboard(
            entries, session.page, PAGE_SIZE, session.selected, bool(session.cwd)
        ),
    )


async def _on_extract(client: Client, callback: CallbackQuery, session: Session, mode: str) -> None:
    if mode == "selected":
        chosen = sorted(session.selected)
        if not chosen:
            await callback.answer("Select at least one file first.", show_alert=True)
            return
        members = [session.items[i]["raw"] for i in chosen]
        declared = sum(session.items[i]["size"] for i in chosen)
    elif mode == "all":
        members = [f["raw"] for f in session.files]
        declared = sum(f["size"] for f in session.files)
    else:
        await callback.answer("Invalid action.", show_alert=True)
        return

    # A stale keyboard from an earlier archive can still be tapped after the
    # session moved on; without this the run "completes" with 0 of 0 files.
    if not members:
        await callback.answer("No files to extract.", show_alert=True)
        return

    # The listing tells us the uncompressed size up front, so an over-limit
    # archive (or a zip bomb) is refused before anything touches the disk.
    if declared > MAX_TOTAL_EXTRACTED:
        await callback.answer(
            f"That would extract to {format_size(declared)}, over the "
            f"{format_size(MAX_TOTAL_EXTRACTED)} limit.",
            show_alert=True,
        )
        return

    # Any number of files is accepted: the selection is split into rounds of
    # MAX_FILES_PER_BATCH, and each round is extracted and sent before the next
    # starts. Disk use stays bounded and a failure in one round doesn't cost
    # the rounds already sent.
    chunks = [
        members[i:i + MAX_FILES_PER_BATCH]
        for i in range(0, len(members), MAX_FILES_PER_BATCH)
    ]
    session.busy = True
    try:
        if len(chunks) > 1:
            await callback.answer(
                f"Sending {len(members)} files in {len(chunks)} rounds.",
                show_alert=True,
            )
        else:
            await callback.answer()
    except Exception:
        session.busy = False
        raise

    try:
        await _extract_and_send(client, session, chunks)
    finally:
        session.busy = False


async def _extract_and_send(
    client: Client,
    session: Session,
    chunks: list[list[str]],
) -> None:
    """Extract and upload the selection, one round at a time."""
    total_files = sum(len(chunk) for chunk in chunks)
    rounds = len(chunks)
    out_dir = user_extracted_dir(session.user_id)

    sent = 0
    done = 0
    extracted_total = 0
    failures: list[str] = []
    skipped_all: list[str] = []

    for round_no, members in enumerate(chunks, start=1):
        if session.cancelled:
            break
        session.state = "EXTRACTING"
        await _set_status(client, session, views.extracting(len(members), round_no, rounds))

        # Each round reuses the same output directory; it is wiped before
        # extraction so a 500-file selection never needs 500 files of disk.
        shutil.rmtree(out_dir, ignore_errors=True)
        try:
            await asyncio.to_thread(
                extract, session.archive_path, out_dir, session.archive_type,
                members, session.password,
            )
        except ArchiveError as exc:
            await _fail(client, session, "Extraction failed", str(exc))
            return

        files, skipped, round_size = await asyncio.to_thread(_collect_files, out_dir)
        skipped_all.extend(skipped)
        extracted_total += round_size

        # The declared size was checked up front, but archives can lie — guard
        # on what actually landed on disk.
        if extracted_total > MAX_TOTAL_EXTRACTED:
            await _fail(
                client, session, "Over the size limit",
                f"Extracted {format_size(extracted_total)} so far, limit is "
                f"{format_size(MAX_TOTAL_EXTRACTED)}.",
            )
            return

        session.state = "UPLOADING"
        logged: list[dict] = []
        for path in files:
            if session.cancelled:
                break
            done += 1
            size = path.stat().st_size
            # Show the batch counter first, then let big files draw their own bar.
            await _set_status(
                client, session,
                views.batch(done, total_files, path.name, sent, len(failures), round_no, rounds),
                throttle=done > 1,
            )
            reporter = None
            if size >= PROGRESS_MIN_SIZE:
                reporter = _transfer_reporter(
                    client, session, f"Sending {done}/{total_files}", path.name
                )

            error = await send_file(
                client, session.user_id, path, caption=f"<code>{rich.escape(path.name)}</code>",
                progress=reporter,
            )
            if error:
                failures.append(f"{path.name}: {error}")
            else:
                sent += 1
            logged.append({
                "user_id": session.user_id,
                "archive": session.archive_path.name,
                "file": path.name,
                "size": size,
                "status": "failed" if error else "success",
            })

        # One write per round instead of one per file — the log is not worth a
        # database round-trip between two uploads. Rows from a round cut short
        # by /cancel still land, because this runs after the inner break.
        await log_uploads(logged)

    if session.cancelled:
        # _cancel already showed "Cancelled" to the user; just clean up.
        forget_pacing(session.user_id)
        sessions.end(session.user_id)
        return

    if done == 0 and skipped_all:
        await _fail(
            client, session,
            "Extraction produced no usable files",
            "; ".join(skipped_all[:5]),
        )
        return

    await _set_status(
        client, session,
        views.summary(sent, total_files, skipped_all, failures),
        keyboard=batch_done_menu(),
    )
    # The archive is held rather than deleted: the user can pick another set of
    # files without uploading it again. Only Done, Cancel or a new archive
    # frees the disk (and the idle sweep, eventually).
    session.state = "LISTING"
    session.selected.clear()
    # Deliberately no forget_pacing() here: the chat may still be under a
    # FloodWait cooldown from this batch, and clearing it would let the next
    # one walk straight back into the flood.


def _collect_files(out_dir: Path) -> tuple[list[Path], list[str], int]:
    """Walk the output tree, separating usable files from unusable ones.

    A file that fails its check is skipped and named in the summary. It used to
    abort the whole batch and delete every sibling, throwing away good files
    because of one bad one.

    The checks shell out to ffprobe, so they run on a small pool: a round of 100
    videos otherwise spends seconds probing them one at a time before the first
    upload can start.
    """
    paths = [
        Path(root) / name
        for root, _, names in os.walk(out_dir)
        for name in sorted(names)
    ]
    with ThreadPoolExecutor(max_workers=_PROBE_WORKERS) as pool:
        problems = list(pool.map(check_file, paths))

    files: list[Path] = []
    skipped: list[str] = []
    total = 0
    for path, problem in zip(paths, problems):
        if problem:
            skipped.append(f"{path.name} ({problem})")
            continue
        total += path.stat().st_size
        files.append(path)
    return files, skipped, total
