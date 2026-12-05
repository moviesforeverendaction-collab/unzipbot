import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _get_int(key: str, default: int) -> int:
    try:
        return int(os.getenv(key, "") or default)
    except ValueError:
        return default


def _get_positive_int(key: str, default: int) -> int:
    value = _get_int(key, default)
    return value if value > 0 else default


def _get_float(key: str, default: float, minimum: float = 0.0) -> float:
    try:
        value = float(os.getenv(key, "") or default)
    except ValueError:
        return default
    return value if value >= minimum else default


BOT_TOKEN = os.getenv("BOT_TOKEN", "")
API_ID = _get_int("API_ID", 0)
API_HASH = os.getenv("API_HASH", "")

# Optional. When empty the bot runs fine, it just does not log uploads.
MONGO_URI = os.getenv("MONGO_URI", "")
DB_NAME = os.getenv("DB_NAME", "unzip_bot")

# Telegram's MTProto limit for bots is 2000 MiB, not 2 GiB. Anything above
# 2097152000 bytes is rejected by the server, so files are split at that mark.
MAX_FILE_SIZE = _get_positive_int("MAX_FILE_SIZE", 2000 * 1024 * 1024)
MAX_ARCHIVE_SIZE = _get_positive_int("MAX_ARCHIVE_SIZE", 5 * 1024 * 1024 * 1024)
MAX_TOTAL_EXTRACTED = _get_positive_int("MAX_TOTAL_EXTRACTED", 10 * 1024 * 1024 * 1024)

# How long a session and its temp files survive without being touched. A
# finished batch no longer throws the archive away, so this is the only thing
# that reclaims disk from a user who walked off — the session is held until
# they tap Done, cancel, or send another archive.
SESSION_TTL = _get_positive_int("SESSION_TTL", 6 * 3600)

# --- Transfer speed ------------------------------------------------------- #
# Downloads and uploads run inside cbgram's Rust core (cbcrypto), which sizes
# chunks, opens its own connection pool, paces itself and rides out FloodWaits
# without Python involvement. There is therefore no per-chunk knob to tune any
# more — this value only bounds how many transfers may run at once, which
# cbgram uses as the size of its upload/download semaphores. Downloads are
# The bot also serializes document downloads in Python. Keeping the engine at
# one download makes that policy explicit instead of letting a second internal
# transfer race the session state or consume the token's FloodWait budget.
TRANSFER_CONCURRENCY = _get_positive_int("TRANSFER_CONCURRENCY", 8)

# --- Download speed ------------------------------------------------------- #
# Three deployment logs on the same bot narrowed the ceiling:
#   Log 1 — stock (24->36): 7 floods, pace_end 20, 16.6 MiB/s
#   Log 2 — 18->20, workers=3: 1 flood + conn reset, pace_end 19, 18.2 MiB/s
#   Log 3 — 18->19, workers=1: 6 floods (burst=3 fires before pacing; sustain=24
#            above ceiling lets the pacer jump back after each flood)
#
# The engine's rate chain: _band(DL_TARGET_START) -> start -> DL_RATE_BOT (default
# round(start)) -> rate. burst = max(DL_BURST_BOT, round(rate * 0.15)). sustain is
# CBGRAM_DL_SUSTAIN_MIBS. All of these must sit below the ~20 req/s wall.
#
# Setting DL_RATE_BOT directly is the only way to guarantee the burst: at rate=13,
# round(13*0.15) = round(1.95) = 2 — the engine minimum. The pacer still creeps to
# DL_TARGET_MAX=19 within a few seconds, so steady-state speed is unchanged.
os.environ.setdefault("CBGRAM_DL_TARGET_START", "18")    # _band start (overridden below)
os.environ.setdefault("CBGRAM_DL_TARGET_MAX", "19")      # ceiling; 20 floods
os.environ.setdefault("CBGRAM_DL_PARALLEL", "1")         # one bot-wide download
# The floor and ceiling are expressed in MiB/s and scaled to req/s by the chunk
# size. Small files use 256 KiB chunks (4× scale), so floor 10 becomes 40 req/s
# — above the wall. 4 MiB/s × 4 = 16 req/s, still safe at every chunk size.
os.environ.setdefault("CBGRAM_DL_TARGET_FLOOR", "4")
os.environ.setdefault("CBGRAM_DL_GROWTH", "1.03")        # +3%/s ramp
os.environ.setdefault("CBGRAM_DL_RATE_BOT", "13")        # initial rate -> burst=2
os.environ.setdefault("CBGRAM_DL_BURST_BOT", "1")        # min the engine will accept
os.environ.setdefault("CBGRAM_DL_SUSTAIN_MIBS", "16")    # was 24 — above the ceiling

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
WORKERS = _get_positive_int("WORKERS", 64)

# FloodWaits shorter than this are absorbed by the library itself.
SLEEP_THRESHOLD = _get_positive_int("SLEEP_THRESHOLD", 30)

# --- Rate limiting -------------------------------------------------------- #
# The engine paces bytes; what still needs pacing is the stream of *messages* a
# batch produces. A fixed delay was the wrong shape: half a second between
# files added 50 s of dead time to a 100-file batch, while doing nothing for
# files that already take longer than that to upload. The gap therefore starts
# small and adapts (see core/uploader.py): a clean batch runs unpaced, and a
# batch that does trip a FloodWait widens its own gap instead of tripping it
# again on the next file.
UPLOAD_INTERVAL = _get_float("UPLOAD_INTERVAL", 0.1)

# Ceiling the adaptive gap backs off to after repeated FloodWaits.
UPLOAD_INTERVAL_MAX = max(UPLOAD_INTERVAL, _get_float("UPLOAD_INTERVAL_MAX", 2.0))

STATUS_EDIT_INTERVAL = _get_float("STATUS_EDIT_INTERVAL", 4.0)

# Below this size a file uploads fast enough that per-byte progress is just
# wasted edits; only the "n of m" counter is shown.
PROGRESS_MIN_SIZE = max(0, _get_int("PROGRESS_MIN_SIZE", 25 * 1024 * 1024))

# A FloodWait longer than this means waiting it out would outlive the dyno.
MAX_FLOOD_WAIT = _get_positive_int("MAX_FLOOD_WAIT", 600)

# Uploads go out in rounds of this many files. A selection larger than this is
# no longer refused — it is split into rounds automatically and each round is
# extracted and sent before the next begins, so one bad file or a FloodWait
# never throws away the whole job.
MAX_FILES_PER_BATCH = _get_positive_int("MAX_FILES_PER_BATCH", 100)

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
