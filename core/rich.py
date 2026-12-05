"""Bot API 10.1+ rich messages.

Uploads stay on MTProto (cbgram) because rich-message media only accepts
http(s) URLs, not uploaded files. Only the UI text travels this path, over the
HTTP Bot API, which is where `sendRichMessage` and `editMessageText`'s
`rich_message` parameter live. Bot API and MTProto share one message-id space,
so a message sent here can be edited here later.

Two things about this API are undocumented in the public reference: whether
`reply_markup` may accompany `rich_message`, and the exact error shape when it
may not. Rather than guess, a failure that implicates the API *shape* disables
rich mode for the process. The caller never sends a second message after a
rich request, because a transport error can happen after Telegram accepts it.

What must not disable it is a failure about one particular message — a status
message the user deleted, a chat that is gone, an entity the parser choked on.
Those fail for that call alone. Getting this wrong used to mean a single
deleted message downgraded the UI for every user until the process restarted.
"""
import html
import logging
from typing import Optional

import aiohttp

from config import BOT_TOKEN, RICH_UI

logger = logging.getLogger(__name__)

# Limit reported by builders targeting Bot API 10.2. Treated as a guard rail:
# exceeding it is a client-side error, so the text is trimmed instead.
MAX_RICH_CHARS = 32768

_API = "https://api.telegram.org/bot{token}/{method}"

_session: Optional[aiohttp.ClientSession] = None
# None = untested, True = works, False = fall back permanently.
_supported: Optional[bool] = None if RICH_UI else False


class RichError(Exception):
    """A Bot API call came back with ok=false."""

    def __init__(self, code: Optional[int], description: str):
        super().__init__(f"{code}: {description}")
        self.code = code
        self.description = description


def escape(text: str) -> str:
    """Escape text that goes inside rich HTML. Filenames are user-controlled."""
    return html.escape(str(text), quote=False)


async def _post(method: str, payload: dict) -> Optional[dict]:
    global _session
    if _session is None or _session.closed:
        _session = aiohttp.ClientSession(
            timeout=aiohttp.ClientTimeout(total=30),
        )
    url = _API.format(token=BOT_TOKEN, method=method)
    async with _session.post(url, json=payload) as response:
        body = await response.json(content_type=None)
    if not body.get("ok"):
        raise RichError(body.get("error_code"), body.get("description") or "unknown error")
    return body.get("result")


def _is_api_gap(error: Exception) -> bool:
    """True when the error says the API lacks this, not that this message does.

    Only those two shapes justify giving up on rich messages entirely: a missing
    method (404) or a complaint that names `rich_message` itself. A transport
    error, a rate limit, a deleted message or a bad entity says nothing about
    whether the next rich message would work.
    """
    if not isinstance(error, RichError):
        return False
    if error.code == 404:
        return True
    return "rich" in error.description.lower()


def _disable(method: str, error: Exception) -> None:
    global _supported
    if _supported is not False:
        logger.warning("Disabling rich UI — %s failed: %s", method, error)
        _supported = False


def _trim(rich_html: str) -> str:
    if len(rich_html) <= MAX_RICH_CHARS:
        return rich_html
    logger.warning("Rich message too long (%d chars); trimming", len(rich_html))
    return rich_html[:MAX_RICH_CHARS - 16] + "\n<p>…</p>"


async def send(chat_id: int, rich_html: str, reply_markup: Optional[dict] = None) -> Optional[int]:
    """Send one rich message and return its message_id, if Telegram returns it."""
    global _supported
    if _supported is False:
        return None
    payload: dict = {"chat_id": chat_id, "rich_message": {"html": _trim(rich_html)}}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        result = await _post("sendRichMessage", payload)
    except Exception as exc:  # noqa: BLE001 - any failure means "use plain text"
        if _is_api_gap(exc):
            _disable("sendRichMessage", exc)
        else:
            logger.warning("Rich send failed, using plain text for this message: %s", exc)
        return None
    _supported = True
    return (result or {}).get("message_id")


async def edit(
    chat_id: int,
    message_id: int,
    rich_html: str,
    reply_markup: Optional[dict] = None,
) -> bool:
    """Edit a message's rich content. False means this update was not applied."""
    global _supported
    if _supported is False:
        return False
    payload: dict = {
        "chat_id": chat_id,
        "message_id": message_id,
        "rich_message": {"html": _trim(rich_html)},
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        await _post("editMessageText", payload)
    except Exception as exc:  # noqa: BLE001
        if "not modified" in str(exc).lower():
            return True
        if _is_api_gap(exc):
            _disable("editMessageText(rich_message)", exc)
        else:
            logger.warning("Rich edit failed, using plain text for this message: %s", exc)
        return False
    _supported = True
    return True


async def close() -> None:
    global _session
    if _session and not _session.closed:
        await _session.close()
    _session = None
