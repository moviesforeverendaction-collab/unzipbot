import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _get_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, "") or default)
    except ValueError:
        return default


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_ID = _get_int("API_ID", 0)
API_HASH = os.getenv("API_HASH", "")

# Optional. When empty the bot runs fine, it just does not log uploads.
MONGO_URI = os.getenv("MONGO_URI", "")
DB_NAME = os.getenv("DB_NAME", "unzip_bot")

# Telegram's MTProto limit for bots is 2000 MiB, not 2 GiB. Anything above
# 2097152000 bytes is rejected by the server, so files are split at that mark.
MAX_FILE_SIZE = _get_int("MAX_FILE_SIZE", 2000 * 1024 * 1024)
MAX_ARCHIVE_SIZE = _get_int("MAX_ARCHIVE_SIZE", 5 * 1024 * 1024 * 1024)
MAX_TOTAL_EXTRACTED = _get_int("MAX_TOTAL_EXTRACTED", 10 * 1024 * 1024 * 1024)

# How long a session and its temp files survive without being touched. A
# finished batch no longer throws the archive away, so this is the only thing
# that reclaims disk from a user who walked off — the session is held until
# they tap Done, cancel, or send another archive.
SESSION_TTL = _get_int("SESSION_TTL", 6 * 3600)

# --- Transfer speed ------------------------------------------------------- #
# Downloads and uploads run inside cbgram's Rust core (cbcrypto), which sizes
# chunks, opens its own connection pool, paces itself and rides out FloodWaits
# without Python involvement. There is therefore no per-chunk knob to tune any
# more — this value only bounds how many transfers may run at once, which
# cbgram uses as the size of its upload/download semaphores. Downloads are
# capped further by CBGRAM_DL_PARALLEL (3 by default, matching the engine's
# 12-connection budget at 4 connections per download), so 8 is plenty of
# headroom without letting a queue of files fight over sockets.
TRANSFER_CONCURRENCY = _get_int("TRANSFER_CONCURRENCY", 8)

# --- Download speed ------------------------------------------------------- #
# Read this before changing a number here.
#
# Two deployment logs settle what the ceiling is. A bot token gets FLOOD_WAIT on
# upload.getFile at about 20 requests/s, and 1 MiB is the largest chunk Telegram
# accepts, so ~20 MiB/s is the hard limit for one bot — no tuning gets past it.
# The engine's stock band starts at 24 req/s and refuses to fall below a floor of
# 20, so it flooded, waited, climbed back into the same wall and flooded again:
# 7 floods, 10 wasted seconds, 16.6 MiB/s.
#
# With the band pinned below the wall (18->20) that became 1 flood and 18.2 MiB/s,
# and the log showed where the last one came from: `pace_end 19 req/s`, so 19 is
# sustainable and 20 is the wall. The ceiling now stops at 19.
os.environ.setdefault("CBGRAM_DL_TARGET_START", "18")   # MiB/s it begins at
os.environ.setdefault("CBGRAM_DL_TARGET_MAX", "19")     # proven-sustainable; 20 floods
os.environ.setdefault("CBGRAM_DL_TARGET_FLOOR", "10")   # headroom to back off into
os.environ.setdefault("CBGRAM_DL_GROWTH", "1.03")       # +3%/s, so a back-off sticks
# Deliberately no CBGRAM_DL_WORKERS_BOT override. That same log ran "4 conn x 3
# in flight" on a 3 ms link and got a "connection reset by peer" at 196 MiB:
# twelve requests outstanding bought nothing the pacer was not already limiting,
# it only made the client look more aggressive. The engine default of one request
# per connection is correct here. Raise it only for a DC that is genuinely far
# away, where throughput is bounded by in-flight/RTT rather than by the pacer.

# Uploads are a different RPC but the same account allowance. The engine starts
# at 32 MiB/s and floods immediately — that is 64 half-megabyte parts per second,
# three times the request rate the download side proves this token survives. Parts
# are 512 KiB, so the same ~20 requests/s is ~10 MiB/s: that is where an upload
# starts now, with a ceiling just above it and a floor it can actually reach.
os.environ.setdefault("CBGRAM_UPLOAD_START_MIBS", "10")
os.environ.setdefault("CBGRAM_TARGET_MAX", "12")
os.environ.setdefault("CBGRAM_TARGET_FLOOR", "4")
# The burst bank is what makes the first second flood: 40 MiB of credit is 80
# parts sent before the pacer is consulted at all. Zero means purely paced.
os.environ.setdefault("CBGRAM_UPLOAD_BURST_MIB", "0")

# Handler concurrency. The library defaults to min(32, cpu_count + 4); this is
# higher so a burst of callbacks does not queue behind one slow handler.
WORKERS = _get_int("WORKERS", 64)

# FloodWaits shorter than this are absorbed by the library itself.
SLEEP_THRESHOLD = _get_int("SLEEP_THRESHOLD", 30)

# --- Rate limiting -------------------------------------------------------- #
# The engine paces bytes; what still needs pacing is the stream of *messages* a
# batch produces. A fixed delay was the wrong shape: half a second between
# files added 50 s of dead time to a 100-file batch, while doing nothing for
# files that already take longer than that to upload. The gap therefore starts
# small and adapts (see core/uploader.py): a clean batch runs unpaced, and a
# batch that does trip a FloodWait widens its own gap instead of tripping it
# again on the next file.
UPLOAD_INTERVAL = float(os.getenv("UPLOAD_INTERVAL", "0.1"))

# Ceiling the adaptive gap backs off to after repeated FloodWaits.
UPLOAD_INTERVAL_MAX = float(os.getenv("UPLOAD_INTERVAL_MAX", "2.0"))

STATUS_EDIT_INTERVAL = float(os.getenv("STATUS_EDIT_INTERVAL", "4"))

# Below this size a file uploads fast enough that per-byte progress is just
# wasted edits; only the "n of m" counter is shown.
PROGRESS_MIN_SIZE = _get_int("PROGRESS_MIN_SIZE", 25 * 1024 * 1024)

# A FloodWait longer than this means waiting it out would outlive the dyno.
MAX_FLOOD_WAIT = _get_int("MAX_FLOOD_WAIT", 600)

# Uploads go out in rounds of this many files. A selection larger than this is
# no longer refused — it is split into rounds automatically and each round is
# extracted and sent before the next begins, so one bad file or a FloodWait
# never throws away the whole job.
MAX_FILES_PER_BATCH = _get_int("MAX_FILES_PER_BATCH", 100)

# Rich messages need the HTTP Bot API (uploads still go over MTProto).
# Set RICH_UI=0 to force the plain-text UI.
RICH_UI = os.getenv("RICH_UI", "1") not in ("0", "false", "False", "")

# Banner shown with /start.
BANNER_URL = os.getenv(
    "BANNER_URL",
    "https://4kwallpapers.com/images/walls/thumbs_3t/23149.png",
)

# rarfile shells out to an external tool. Candidates are tried in order; set
# UNRAR_TOOL to pin one. Without any of these installed, RAR is unavailable —
# see the deployment notes in README.md.
UNRAR_TOOL = os.getenv("UNRAR_TOOL", "")
RAR_TOOL_CANDIDATES = ("unrar", "unar", "bsdtar", "7z", "7za", "7zz")

TEMP_ROOT = Path(os.getenv("TEMP_ROOT", "./temp"))
ARCHIVE_DIR = TEMP_ROOT / "archives"
EXTRACTED_DIR = TEMP_ROOT / "extracted"

PAGE_SIZE = 10

# Longest extensions first: detection walks this list in order so that
# ".tar.gz" wins over ".gz".
ARCHIVE_EXTENSIONS = (
    ".tar.gz", ".tar.bz2", ".tar.xz",
    ".tgz", ".tbz2", ".txz",
    ".zip", ".rar", ".7z", ".tar",
    ".gz", ".bz2", ".xz",
)

# Multi-volume sets, as (regex, kind, number offset). Two schemes exist and they
# must be handled differently:
#
#  - "concat": 7-Zip/WinRAR "split to volumes" output — archive.zip.001,
#    archive.7z.002, … Each part is a raw byte slice, so the original file is
#    recovered by concatenating them in order.
#  - "rar": genuine RAR multi-volume — archive.part1.rar, archive.r00. These are
#    self-describing volumes; rarfile follows the chain itself given the first
#    one, and concatenating them would corrupt the set.
#
# The offset normalises each scheme onto 1-based numbering: `.r00` is the second
# physical volume because the plain `.rar` is the first.
VOLUME_PATTERNS = (
    (r"^(?P<base>.+\.(?:zip|7z|rar|tar|tar\.gz|tar\.bz2|tar\.xz|tgz|gz|bz2|xz))\.(?P<num>\d{2,4})$", "concat", 0),
    (r"^(?P<base>.+)\.part(?P<num>\d{1,4})\.rar$", "rar", 0),
    (r"^(?P<base>.+)\.r(?P<num>\d{2,3})$", "rar", 2),
)

# Archive types handled by the tarfile module.
TAR_TYPES = frozenset({"tar", "tar.gz", "tar.bz2", "tar.xz", "tgz", "tbz2", "txz"})

# Single-stream compressors: one payload, no directory listing.
SOLO_COMPRESSED_TYPES = frozenset({"gz", "bz2", "xz"})

VIDEO_EXTENSIONS = frozenset({".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".flv", ".ts"})
AUDIO_EXTENSIONS = frozenset({".mp3", ".flac", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".wma"})
MEDIA_EXTENSIONS = VIDEO_EXTENSIONS | AUDIO_EXTENSIONS

# Containers Telegram can actually stream in-app. The rest upload as documents,
# which is what clients fall back to anyway — sending an .mkv as a video just
# gives the user a preview that will not play.
STREAMABLE_VIDEO_EXTENSIONS = frozenset({".mp4", ".mov", ".m4v"})


def ensure_dirs() -> None:
    """Create the temp tree. Called at startup, not at import time."""
    ARCHIVE_DIR.mkdir(parents=True, exist_ok=True)
    EXTRACTED_DIR.mkdir(parents=True, exist_ok=True)
