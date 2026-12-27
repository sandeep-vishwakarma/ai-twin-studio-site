"""Live progress of the item an agent is working on, for the portal's production tracker.

Agents write data/videos/NNNNN/progress.json as they go ("writing chapter 3/8", "voicing section
54/162", "rendering clip 90/150"). It is advisory only — nothing depends on it — so writes never
raise.
"""

import contextlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

STAGES = ["planning", "writing", "verifying", "voicing", "rendering", "approval", "uploading"]


def write(folder: Path | None, stage: str, done: int, total: int, detail: str = "") -> None:
    if folder is None:
        return
    with contextlib.suppress(OSError):
        (folder / "progress.json").write_text(
            json.dumps(
                {
                    "stage": stage,
                    "done": done,
                    "total": max(total, 1),
                    "detail": detail,
                    "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "pid": os.getpid(),  # lets the portal tell "working, silently" from "stopped"
                },
                ensure_ascii=False,
            )
        )


def read(folder: Path) -> dict | None:
    try:
        return json.loads((folder / "progress.json").read_text())
    except (OSError, ValueError):
        return None


def process_alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def cycle_running(data_path: Path) -> bool:
    """True while an autopilot / manual cycle holds the manager lock."""
    import fcntl

    lock = data_path / "manager.lock"
    if not lock.exists():
        return False
    with lock.open("r") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(f, fcntl.LOCK_UN)
        return False
