"""Screen text, in a rich variant and a plain fallback.

Every screen returns (rich_html, plain_html). Rich uses Bot API 10.1 blocks
(headings, tables, block quotations, lists, dividers); plain sticks to the
long-standing entity tags that MTProto accepts. Both escape filenames, which
come from the archive and may contain angle brackets.
"""
from typing import Optional

from config import BANNER_URL
from core.rich import escape
from utils.helpers import format_size


def welcome() -> tuple[str, str]:
    rich = (
        "<figure>"
        f"<img src='{BANNER_URL}'>"
        "<figcaption>UnzipBot</figcaption>"
        "</figure>"
        "<h3>📦 UnzipBot</h3>"
        "<p>Send me an archive and I'll let you browse it, pick files and "
        "send them back — up to 2 GB each.</p>"
        "<p><b>Formats</b> — <code>zip</code> <code>rar</code> <code>7z</code> "
        "<code>tar</code> <code>gz</code> <code>bz2</code> <code>xz</code></p>"
        "<p><b>Split sets</b> — <code>.zip.001</code>, <code>.part1.rar</code></p>"
        "<hr>"
        "<p><code>/help</code> — limits &amp; commands · <code>/cancel</code> — stop</p>"
    )
    plain = (
        "<b>📦 UnzipBot</b>\n\n"
        "Send me an archive and I'll let you browse it, pick files and "
        "send them back — up to 2 GB each.\n\n"
        "<b>Formats</b> — zip, rar, 7z, tar, gz, bz2, xz\n"
        "<b>Split sets</b> — <code>.zip.001</code>, <code>.part1.rar</code>\n\n"
        "/help — limits &amp; commands · /cancel — stop"
    )
    return rich, plain


def help_screen(max_archive: int, max_extracted: int, max_files: int) -> tuple[str, str]:
    rich = (
        "<h3>Help</h3>"
        "<ol>"
        "<li>Send an archive as a document</li>"
        "<li>Tap <b>Extract Archive</b></li>"
        "<li>Enter the password if asked</li>"
        "<li>Browse folders, tap files to select them</li>"
        "<li>Tap <b>Extract Selected</b> or <b>Extract Everything</b></li>"
        "<li>When you're done, tap <b>Done</b> to free disk</li>"
        "</ol>"
        "<h4>Limits</h4>"
        "<table bordered=''><tbody>"
        "<tr><th>Archive</th><th>Extracted</th><th>Batch</th></tr>"
        f"<tr><td>{format_size(max_archive)}</td>"
        f"<td>{format_size(max_extracted)}</td><td>{max_files} files</td></tr>"
        "</tbody></table>"
        "<blockquote>Larger selections are sent in rounds automatically.</blockquote>"
        "<hr>"
        "<p><code>/cancel</code> — stop whatever is running</p>"
    )
    plain = (
        "<b>Help</b>\n\n"
        "1. Send an archive as a document\n"
        "2. Tap <b>Extract Archive</b>\n"
        "3. Enter the password if asked\n"
        "4. Browse folders, tap files to select\n"
        "5. <b>Extract Selected</b> or <b>Extract Everything</b>\n"
        "6. <b>Done</b> to free disk\n\n"
        "<b>Limits</b>\n"
        f"Archive {format_size(max_archive)} · "
        f"Extracted {format_size(max_extracted)} · {max_files} files/round\n\n"
        "<code>/cancel</code> — stop whatever is running"
    )
    return rich, plain


def received(filename: str, size: int) -> tuple[str, str]:
    name = escape(filename)
    rich = (
        "<h4>📦 Archive received</h4>"
        f"<p><code>{name}</code> · {format_size(size)}</p>"
    )
    plain = f"📦 <b>Archive received</b>\n<code>{name}</code> · {format_size(size)}"
    return rich, plain


def password_ask() -> tuple[str, str]:
    return (
        "<h4>🔒 Password protected</h4><p>Does this archive have a password?</p>",
        "🔒 <b>Password protected</b>\n\nDoes this archive have a password?",
    )


def password_prompt() -> tuple[str, str]:
    return (
        "<h4>🔑 Send the password</h4>"
        "<blockquote>I'll delete your message straight away.</blockquote>",
        "🔑 <b>Send the password</b>\n<i>I'll delete your message straight away.</i>",
    )


def opening() -> tuple[str, str]:
    return "<h4>🔍 Opening…</h4>", "🔍 Opening…"


def extracting(count: int, round_no: int = 1, rounds: int = 1) -> tuple[str, str]:
    suffix = f" — round {round_no}/{rounds}" if rounds > 1 else ""
    return (
        f"<h4>⏳ Extracting {count} file(s){suffix}</h4>",
        f"⏳ Extracting {count} file(s){suffix}",
    )


def cancelled() -> tuple[str, str]:
    return (
        "<h4>❌ Cancelled</h4><p>Send a new archive whenever you like.</p>",
        "❌ <b>Cancelled</b>\n\nSend a new archive whenever you like.",
    )


def released() -> tuple[str, str]:
    return (
        "<h4>✅ Done</h4><p>Archive deleted. Send another whenever you like.</p>",
        "✅ <b>Done</b> — archive deleted. Send another whenever you like.",
    )


BAR_WIDTH = 14


def _bar(percent: int) -> str:
    filled = round(percent / 100 * BAR_WIDTH)
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def _rate(speed: float) -> str:
    return f"{format_size(speed)}/s" if speed > 0 else "—"


def _eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds > 86400:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m {seconds % 60:02d}s"
    return f"{seconds // 3600}h {(seconds % 3600) // 60:02d}m"


def transfer(
    label: str,
    current: int,
    total: int,
    speed: float = 0.0,
    eta: Optional[float] = None,
    filename: str = "",
) -> tuple[str, str]:
    percent = int(current * 100 / total) if total else 0
    bar = _bar(percent)
    moved = f"{format_size(current)} / {format_size(total)}"
    name = escape(filename)

    rich = [f"<h4>{label}</h4>"]
    if filename:
        rich.append(f"<p><code>{name}</code></p>")
    rich.append(f"<pre><code>{bar}  {percent}%</code></pre>")
    rich.append(
        f"<p>{moved} · {_rate(speed)} · ETA {_eta(eta)}</p>"
    )

    plain = [label]
    if filename:
        plain.append(f"<code>{name}</code>")
    plain.append(f"<code>{bar}</code>  {percent}%")
    plain.append(f"{moved} · {_rate(speed)} · ETA {_eta(eta)}")

    return "".join(rich), "\n".join(plain)


def batch(
    index: int,
    total: int,
    filename: str,
    sent: int,
    failed: int,
    round_no: int = 1,
    rounds: int = 1,
) -> tuple[str, str]:
    percent = int((index - 1) * 100 / total) if total else 0
    bar = _bar(percent)
    name = escape(filename)
    tally = f"✅ {sent}" + (f"  ❌ {failed}" if failed else "")
    suffix = f" · round {round_no}/{rounds}" if rounds > 1 else ""

    rich = (
        f"<h4>📤 {index}/{total}</h4>"
        f"<p><code>{name}</code></p>"
        f"<pre><code>{bar}  {percent}%</code></pre>"
        f"<p>{tally}{suffix}</p>"
    )
    plain = (
        f"📤 <b>{index}/{total}</b>{suffix}\n"
        f"<code>{name}</code>\n"
        f"<code>{bar}</code>  {percent}%\n{tally}"
    )
    return rich, plain


def volumes_waiting(base: str, have: set[int], missing: list[int]) -> tuple[str, str]:
    name = escape(base)
    got = ", ".join(f"{n:03d}" for n in sorted(have))
    gaps = ", ".join(f"{n:03d}" for n in missing)

    rich = [
        "<h4>🧩 Multi-volume archive</h4>",
        f"<p><code>{name}</code> · <b>{len(have)}</b> part(s): <code>{got}</code></p>",
    ]
    plain = [
        "🧩 <b>Multi-volume archive</b>",
        f"<code>{name}</code> · <b>{len(have)}</b> part(s): <code>{got}</code>",
    ]
    if missing:
        rich.append(f"<p>⚠️ Missing: <code>{gaps}</code></p>")
        plain.append(f"⚠️ Missing: <code>{gaps}</code>")
    rich.append(
        "<blockquote>Send the remaining parts, then tap <b>Combine &amp; Extract</b>."
        "</blockquote>"
    )
    plain.append("\nSend the remaining parts, then tap <b>Combine &amp; Extract</b>.")
    return "".join(rich), "\n".join(plain)


def file_list(
    total_files: int,
    total_size: int,
    path: str,
    page: int,
    total_pages: int,
    selected_count: int,
    selected_size: int,
) -> tuple[str, str]:
    sel = (
        f"<b>{selected_count} selected</b> · {format_size(selected_size)}"
        if selected_count
        else "<i>nothing selected</i>"
    )
    here = f"/{escape(path)}" if path else "/"
    rich = (
        f"<h4>📂 {here}</h4>"
        f"<p>{total_files} file(s) · {format_size(total_size)} · "
        f"page {page}/{total_pages}</p>"
        f"<p>{sel}</p>"
    )
    plain = (
        f"📂 <code>{here}</code>\n"
        f"{total_files} file(s) · {format_size(total_size)} · "
        f"page {page}/{total_pages}\n"
        f"{sel}"
    )
    return rich, plain


def summary(sent: int, total: int, skipped: list[str], failures: list[str]) -> tuple[str, str]:
    icon = "✅" if sent == total else "⚠️"
    rich = [f"<h4>{icon} Sent {sent}/{total}</h4>"]
    plain = [f"{icon} <b>Sent {sent}/{total}</b>"]

    for title, entries in (("Skipped", skipped), ("Failed", failures)):
        if not entries:
            continue
        shown = entries[:10]
        rich.append(f"<p><b>{title} ({len(entries)})</b></p><ul>")
        rich.extend(f"<li>{escape(entry)}</li>" for entry in shown)
        if len(entries) > len(shown):
            rich.append(f"<li>…and {len(entries) - len(shown)} more</li>")
        rich.append("</ul>")

        plain.append(f"\n<b>{title} ({len(entries)})</b>")
        plain.extend(f"• {escape(entry)}" for entry in shown)
        if len(entries) > len(shown):
            plain.append(f"• …and {len(entries) - len(shown)} more")

    rich.append("<p>Pick more files or tap <b>Done</b>.</p>")
    plain.append("\nPick more files or tap <b>Done</b>.")
    return "".join(rich), "\n".join(plain)


def error(title: str, detail: str = "") -> tuple[str, str]:
    safe = escape(detail)
    rich = f"<h4>❌ {escape(title)}</h4>"
    plain = f"❌ <b>{escape(title)}</b>"
    if detail:
        rich += f"<pre><code>{safe}</code></pre>"
        plain += f"\n<code>{safe}</code>"
    return rich, plain
