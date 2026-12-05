"""Keyboard definitions, kept independent of transport.

The same keyboard has to reach Telegram two ways: as Pyrogram objects over
MTProto, and as Bot API JSON when a rich message carries it. Rows are therefore
built as plain (label, callback_data) pairs and adapted at the edge.
"""
from typing import Optional

from cbgram.types import InlineKeyboardButton, InlineKeyboardMarkup

from utils.callback_data import make_callback
from utils.helpers import base_name, format_size

# A keyboard is a list of rows; a row is a list of (label, callback_data).
Row = list[tuple[str, str]]
Keyboard = list[Row]

NOOP = "noop"


def to_pyrogram(keyboard: Optional[Keyboard]) -> Optional[InlineKeyboardMarkup]:
    if not keyboard:
        return None
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=data) for label, data in row]
        for row in keyboard
    ])


def to_bot_api(keyboard: Optional[Keyboard]) -> Optional[dict]:
    if not keyboard:
        return None
    return {
        "inline_keyboard": [
            [{"text": label, "callback_data": data} for label, data in row]
            for row in keyboard
        ]
    }


def action_menu() -> Keyboard:
    return [
        [("Extract archive", make_callback("act", "extract"))],
        [("Cancel", make_callback("act", "cancel"))],
    ]


def password_menu() -> Keyboard:
    return [
        [("Yes, it has a password", make_callback("pwd", "yes"))],
        [("No password", make_callback("pwd", "no"))],
        [("Cancel", make_callback("act", "cancel"))],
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
        nav.append(("Previous", make_callback("page", str(page - 1))))
    nav.append((f"{page + 1}/{total_pages}", NOOP))
    if page < total_pages - 1:
        nav.append(("Next", make_callback("page", str(page + 1))))
    rows.append(nav)

    rows.append([
        ("Select all here", make_callback("sel", "all")),
        ("Clear", make_callback("sel", "none")),
    ])
    rows.append([
        ("Extract everything", make_callback("ext", "all")),
        (f"Extract selected ({len(selected)})", make_callback("ext", "selected")),
    ])
    rows.append([("Close archive", make_callback("act", "cancel"))])
    return rows


def batch_done_menu() -> Keyboard:
    """Shown after a batch, while the archive is still held on disk."""
    return [
        [("Back to files", make_callback("list"))],
        [("Done", make_callback("act", "done"))],
    ]
