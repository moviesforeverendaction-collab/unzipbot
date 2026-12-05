"""User-facing screens for the rich and plain Telegram message paths."""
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
        "<h3>UnzipBot</h3>"
        "<p>Send an archive to browse and extract its files.</p>"
        "<p><b>Formats</b>: <code>zip</code>, <code>rar</code>, <code>7z</code>, "
        "<code>tar</code>, <code>gz</code>, <code>bz2</code>, <code>xz</code></p>"
        "<p>Split archives are supported too.</p>"
        "<hr><p><code>/help</code> for limits · <code>/cancel</code> to stop</p>"
    )
    plain = (
        "<b>UnzipBot</b>\n\n"
        "Send an archive to browse and extract its files.\n\n"
        "Formats: zip, rar, 7z, tar, gz, bz2, xz\n"
        "Split archives are supported too.\n\n"
        "<code>/help</code> for limits · <code>/cancel</code> to stop"
    )
    return rich, plain


def help_screen(max_archive: int, max_extracted: int, max_files: int) -> tuple[str, str]:
    rich = (
        "<h3>Help</h3>"
        "<ol>"
        "<li>Send an archive as a document.</li>"
        "<li>Choose <b>Extract archive</b>.</li>"
        "<li>Enter a password if requested.</li>"
        "<li>Browse folders and select files.</li>"
        "<li>Choose what to extract.</li>"
        "<li>Choose <b>Done</b> when finished.</li>"
        "</ol>"
        "<h4>Limits</h4>"
        "<table bordered=''><tbody>"
        "<tr><th>Archive</th><th>Extracted</th><th>Files/round</th></tr>"
        f"<tr><td>{format_size(max_archive)}</td>"
        f"<td>{format_size(max_extracted)}</td><td>{max_files}</td></tr>"
        "</tbody></table>"
        "<hr><p><code>/cancel</code> stops the current operation.</p>"
    )
    plain = (
        "<b>Help</b>\n\n"
        "1. Send an archive.\n"
        "2. Choose <b>Extract archive</b>.\n"
        "3. Enter a password if requested.\n"
        "4. Browse folders and select files.\n"
        "5. Choose what to extract.\n"
        "6. Choose <b>Done</b> when finished.\n\n"
        "<b>Limits</b>\n"
        f"Archive: {format_size(max_archive)}\n"
        f"Extracted: {format_size(max_extracted)}\n"
        f"Files per round: {max_files}\n\n"
        "<code>/cancel</code> stops the current operation."
    )
    return rich, plain


def received(filename: str, size: int) -> tuple[str, str]:
    name = escape(filename)
    return (
        f"<h4>Archive received</h4><p><code>{name}</code> · {format_size(size)}</p>",
        f"<b>Archive received</b>\n<code>{name}</code> · {format_size(size)}",
    )


def password_ask() -> tuple[str, str]:
    return (
        "<h4>Password protected</h4><p>Does this archive have a password?</p>",
        "<b>Password protected</b>\n\nDoes this archive have a password?",
    )


def password_prompt() -> tuple[str, str]:
    return (
        "<h4>Enter password</h4><p>Your message will be deleted after it is read.</p>",
        "<b>Enter password</b>\nYour message will be deleted after it is read.",
    )


def opening() -> tuple[str, str]:
    return "<h4>Opening archive</h4>", "Opening archive"


def extracting(count: int, round_no: int = 1, rounds: int = 1) -> tuple[str, str]:
    suffix = f" · round {round_no}/{rounds}" if rounds > 1 else ""
    text = f"Extracting {count} file(s){suffix}"
    return f"<h4>{text}</h4>", text


def cancelled() -> tuple[str, str]:
    return "<h4>Cancelled</h4><p>You can send another archive.</p>", "<b>Cancelled</b>\nYou can send another archive."


def released() -> tuple[str, str]:
    return "<h4>Done</h4><p>The archive was deleted.</p>", "<b>Done</b>\nThe archive was deleted."


BAR_WIDTH = 14


def _bar(percent: int) -> str:
    filled = round(percent / 100 * BAR_WIDTH)
    return "█" * filled + "░" * (BAR_WIDTH - filled)


def _rate(speed: float) -> str:
    return f"{format_size(speed)}/s" if speed > 0 else "-"


def _eta(seconds: Optional[float]) -> str:
    if seconds is None or seconds < 0 or seconds > 86400:
        return "-"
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

    rich = [f"<h4>{escape(label)}</h4>"]
    if filename:
        rich.append(f"<p><code>{name}</code></p>")
    rich.append(f"<pre><code>{bar}  {percent}%</code></pre>")
    rich.append(f"<p>{moved} · {_rate(speed)} · ETA {_eta(eta)}</p>")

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
    tally = f"Sent: {sent}" + (f" · Failed: {failed}" if failed else "")
    suffix = f" · round {round_no}/{rounds}" if rounds > 1 else ""
    rich = (
        f"<h4>Sending {index}/{total}{suffix}</h4>"
        f"<p><code>{name}</code></p>"
        f"<pre><code>{bar}  {percent}%</code></pre>"
        f"<p>{tally}</p>"
    )
    plain = (
        f"<b>Sending {index}/{total}</b>{suffix}\n"
        f"<code>{name}</code>\n"
        f"<code>{bar}</code>  {percent}%\n{tally}"
    )
    return rich, plain


def volumes_waiting(base: str, have: set[int], missing: list[int]) -> tuple[str, str]:
    name = escape(base)
    got = ", ".join(f"{n:03d}" for n in sorted(have))
    gaps = ", ".join(f"{n:03d}" for n in missing)
    rich = [
        "<h4>Archive parts</h4>",
        f"<p><code>{name}</code> · {len(have)} received: <code>{got}</code></p>",
    ]
    plain = [f"<b>Archive parts</b>\n<code>{name}</code> · {len(have)} received: <code>{got}</code>"]
    if missing:
        rich.append(f"<p>Missing: <code>{gaps}</code></p>")
        plain.append(f"Missing: <code>{gaps}</code>")
    rich.append("<p>Send the remaining parts, then choose <b>Combine</b>.</p>")
    plain.append("Send the remaining parts, then choose <b>Combine</b>.")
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
    selection = (
        f"<b>{selected_count} selected</b> · {format_size(selected_size)}"
        if selected_count
        else "<i>Nothing selected</i>"
    )
    here = f"/{escape(path)}" if path else "/"
    rich = (
        f"<h4>{here}</h4>"
        f"<p>{total_files} file(s) · {format_size(total_size)} · page {page}/{total_pages}</p>"
        f"<p>{selection}</p>"
    )
    plain = (
        f"<code>{here}</code>\n"
        f"{total_files} file(s) · {format_size(total_size)} · page {page}/{total_pages}\n"
        f"{selection}"
    )
    return rich, plain


def summary(sent: int, total: int, skipped: list[str], failures: list[str]) -> tuple[str, str]:
    rich = [f"<h4>Sent {sent}/{total}</h4>"]
    plain = [f"<b>Sent {sent}/{total}</b>"]
    for title, entries in (("Skipped", skipped), ("Failed", failures)):
        if not entries:
            continue
        shown = entries[:10]
        rich.append(f"<p><b>{title} ({len(entries)})</b></p><ul>")
        rich.extend(f"<li>{escape(entry)}</li>" for entry in shown)
        if len(entries) > len(shown):
            rich.append(f"<li>...and {len(entries) - len(shown)} more</li>")
        rich.append("</ul>")
        plain.append(f"\n<b>{title} ({len(entries)})</b>")
        plain.extend(f"- {escape(entry)}" for entry in shown)
        if len(entries) > len(shown):
            plain.append(f"- ...and {len(entries) - len(shown)} more")
    rich.append("<p>Choose more files or choose <b>Done</b>.</p>")
    plain.append("\nChoose more files or choose <b>Done</b>.")
    return "".join(rich), "\n".join(plain)


def error(title: str, detail: str = "") -> tuple[str, str]:
    safe_title = escape(title)
    safe_detail = escape(detail)
    rich = f"<h4>{safe_title}</h4>"
    plain = f"<b>{safe_title}</b>"
    if detail:
        rich += f"<pre><code>{safe_detail}</code></pre>"
        plain += f"\n<code>{safe_detail}</code>"
    return rich, plain
