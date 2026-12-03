"""Per-user session state.

Sessions are deliberately in-memory: every field points at temp files on local
disk, so a session that outlives the process is worthless. Keeping them here
also means the file list (which can be tens of thousands of entries) never has
to fit in a MongoDB document, and a button press costs no database round-trip.
"""
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from config import SESSION_TTL
from utils.helpers import cleanup_user, parent_dir


@dataclass
class Session:
    user_id: int
    archive_path: Path
    archive_type: str
    status_message_id: int
    state: str = "WAIT_ACTION"
    password: Optional[str] = None
    items: list[dict] = field(default_factory=list)
    # Folder the user is browsing inside the archive; "" is the archive root.
    cwd: str = ""
    page: int = 0
    selected: set[int] = field(default_factory=set)
    busy: bool = False
    # Set while a batch is running; the upload loop checks it between files so
    # /cancel stops the job instead of only pretending to.
    cancelled: bool = False
    # Whether the password question has already been asked. Without this, an
    # archive that fails to open for any reason would be re-asked forever.
    asked_password: bool = False
    touched_at: float = field(default_factory=time.monotonic)
    # Timestamp of the last status edit, used to throttle progress updates.
    last_status_edit: float = 0.0

    # Multi-volume collection. `volumes` maps 1-based volume number to its file;
    # `volume_kind` is "concat" (byte slices to join) or "rar" (leave alone).
    volumes: dict[int, Path] = field(default_factory=dict)
    volume_kind: Optional[str] = None

    def touch(self) -> None:
        self.touched_at = time.monotonic()

    @property
    def files(self) -> list[dict]:
        return [item for item in self.items if not item["is_dir"]]

    def entries(self) -> list[tuple[int, dict]]:
        """The entries directly inside `cwd`, folders first, then files.

        Returns (index, item) pairs so the keyboard can address a selection by
        position in `items` — selection therefore survives moving between
        folders instead of being reset by the view.
        """
        pairs = [
            (index, item)
            for index, item in enumerate(self.items)
            if parent_dir(item["name"]) == self.cwd
        ]
        pairs.sort(key=lambda pair: (not pair[1]["is_dir"], pair[1]["name"].lower()))
        return pairs


_sessions: dict[int, Session] = {}


def get(user_id: int) -> Optional[Session]:
    session = _sessions.get(user_id)
    if session:
        session.touch()
    return session


def start(user_id: int, archive_path: Path, archive_type: str, status_message_id: int) -> Session:
    session = Session(
        user_id=user_id,
        archive_path=archive_path,
        archive_type=archive_type,
        status_message_id=status_message_id,
    )
    _sessions[user_id] = session
    return session


def end(user_id: int) -> None:
    _sessions.pop(user_id, None)
    cleanup_user(user_id)


def sweep_expired() -> list[int]:
    """Drop sessions idle for longer than SESSION_TTL, freeing their temp files.

    Returns the ids that were dropped, so the caller can clear the pacing state
    keyed by the same user ids — nothing else does, and a public bot would
    otherwise keep one entry per abandoned user for the life of the process.
    """
    cutoff = time.monotonic() - SESSION_TTL
    stale = [
        user_id for user_id, session in _sessions.items()
        if not session.busy and session.touched_at < cutoff
    ]
    for user_id in stale:
        end(user_id)
    return stale
