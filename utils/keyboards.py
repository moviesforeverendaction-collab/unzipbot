"""Keyboard definitions, kept independent of transport.

Rows keep the callback payloads separate from Telegram objects. A button may
also carry a ``ButtonStyle``; the two renderers translate that value at the
transport boundary.
"""
from enum import Enum
from typing import Optional

try:
    from cbgram.enums import ButtonStyle
except ImportError:  # Keeps lightweight callback/keyboard tests independent.
    class ButtonStyle(str, Enum):
        DEFAULT = "default"
        PRIMARY = "primary"
        DANGER = "danger"
        SUCCESS = "success"

from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup

from utils.callback_data import make_callback
from utils.helpers import base_name, format_size

# Two-item buttons remain valid for neutral callers. Styled buttons use a
# third item, so old integrations that build their own keyboards do not break.
Button = tuple[str, str] | tuple[str, str, ButtonStyle]
Row = list[Button]
Keyboard = list[Row]

NOOP = "noop"


def to_pyrogram(keyboard: Optional[Keyboard]) -> Optional[InlineKeyboardMarkup]:
    if not keyboard:
        return None

    def make_button(button: Button) -> InlineKeyboardButton:
        label, data, *style = button
        kwargs = {"callback_data": data}
        if style:
            kwargs["style"] = style[0]
        return InlineKeyboardButton(label, **kwargs)

    return InlineKeyboardMarkup([
        [make_button(button) for button in row]
        for row in keyboard
    ])


def to_bot_api(keyboard: Optional[Keyboard]) -> Optional[dict]:
    if not keyboard:
        return None

    def make_button(button: Button) -> dict:
        label, data, *style = button
        payload = {"text": label, "callback_data": data}
        if style:
            value = style[0].value
            if value != "default":
                payload["style"] = value
        return payload

    return {
        "inline_keyboard": [
            [make_button(button) for button in row]
            for row in keyboard
        ]
    }


def action_menu() -> Keyboard:
    return [
        [("Extract archive", make_callback("act", "extract"), ButtonStyle.PRIMARY)],
        [("Cancel", make_callback("act", "cancel"), ButtonStyle.DANGER)],
    ]


def password_menu() -> Keyboard:
    return [
        [("Yes, it has a password", make_callback("pwd", "yes"), ButtonStyle.PRIMARY)],
        [("No password", make_callback("pwd", "no"))],
        [("Cancel", make_callback("act", "cancel"), ButtonStyle.DANGER)],
    ]


def file_list_keyboard(
    entries: list[tuple[int, dict]],
    page: int,
    page_size: int,
    selected: set[int],
    has_parent: bool,
) -> Keyboard:
    """One folder of the archive. `entries` is (index, item) for that folder.

    Indices point into the session's full item list, so a selection made in one
    folder still counts after browsing into another.
    """
    total_pages = max(1, (len(entries) + page_size - 1) // page_size)
    page = max(0, min(page, total_pages - 1))
    start = page * page_size

    rows: Keyboard = []
    if has_parent:
        rows.append([
            ("Up one level", make_callback("up")),
            ("Root", make_callback("root")),
        ])

    for index, item in entries[start:start + page_size]:
        label = base_name(item["name"])
        if item["is_dir"]:
            rows.append([(f"[Folder] {label}"[:64], make_callback("dir", str(index)))])
        else:
            mark = "[x]" if index in selected else "[ ]"
            rows.append([(f"{mark} {label} ({format_size(item['size'])})"[:64],
                          make_callback("sel", str(index)))])

    nav: Row = []
    if page > 0:
        nav.append(("Previous", make_callback("page", str(page - 1)), ButtonStyle.PRIMARY))
    nav.append((f"{page + 1}/{total_pages}", NOOP))
    if page < total_pages - 1:
        nav.append(("Next", make_callback("page", str(page + 1)), ButtonStyle.PRIMARY))
    rows.append(nav)

    rows.append([
        ("Select all here", make_callback("sel", "all")),
        ("Clear", make_callback("sel", "none"), ButtonStyle.DANGER),
    ])
    rows.append([
        ("Extract everything", make_callback("ext", "all"), ButtonStyle.PRIMARY),
        (f"Extract selected ({len(selected)})", make_callback("ext", "selected"), ButtonStyle.SUCCESS),
    ])
    rows.append([("Close archive", make_callback("act", "cancel"), ButtonStyle.DANGER)])
    return rows


def batch_done_menu() -> Keyboard:
    """Shown after a batch, while the archive is still held on disk."""
    return [
        [("Back to files", make_callback("list"), ButtonStyle.PRIMARY)],
        [("Done", make_callback("act", "done"), ButtonStyle.SUCCESS)],
    ]
