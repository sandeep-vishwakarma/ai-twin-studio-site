"""Memory status to Telegram (`twin memory-report`, run every 10 minutes by launchd).

Each piece is optional: a value that can't be read is left out, the report is still sent.
"""

from __future__ import annotations

import contextlib
import re
import subprocess

import httpx

from src import db

PORTAL = "http://127.0.0.1:8100"


def _cmd(*args: str) -> str:
    try:
        return subprocess.run(args, capture_output=True, text=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def free_percent() -> int | None:
    m = re.search(r"free percentage:\s*(\d+)%", _cmd("memory_pressure"))
    return int(m.group(1)) if m else None


def swap_used_gb() -> float | None:
    m = re.search(r"used = ([\d.]+)M", _cmd("sysctl", "vm.swapusage"))
    return round(float(m.group(1)) / 1024, 1) if m else None


def _get(url: str) -> dict:
    try:
        return httpx.get(url, timeout=5).json()
    except (httpx.HTTPError, ValueError):
        return {}


def loaded_models() -> list[str] | None:
    data = _get("http://127.0.0.1:11434/api/ps")
    if "models" not in data:
        return None
    return [f"{m['name']} ({(m.get('size') or 0) / 1e9:.1f} GB)" for m in data["models"]]


def ssd_written_bytes() -> int | None:
    """Bytes written to the internal SSD since boot (the busiest storage driver)."""
    out = _cmd("ioreg", "-c", "IOBlockStorageDriver", "-r", "-w0")
    found = [int(n) for n in re.findall(r'"Bytes \(Write\)"=(\d+)', out)]
    return max(found) if found else None


def ssd_written_today(state_file, now_written: int | None, today: str) -> int | None:
    """Bytes written since the first reading today (kept in a small JSON file; resets after a reboot)."""
    import json

    if now_written is None:
        return None
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    if state.get("day") != today or now_written < state.get("start", 0):  # new day, or the Mac rebooted
        carried = state.get("today", 0) if state.get("day") == today else 0
        state = {"day": today, "start": now_written, "carried": carried}
    state["today"] = state.get("carried", 0) + now_written - state["start"]
    with contextlib.suppress(OSError):
        state_file.write_text(json.dumps(state))
    return state["today"]


def blender_running() -> bool:
    return bool(_cmd("pgrep", "-x", "Blender").strip())


def format_report(free, swap, models, run_state: dict, blender: bool, ssd_today: int | None = None) -> str:
    level = "🟢" if free is None or free >= 30 else "🟡" if free >= 15 else "🔴"
    lines = [f"{level} Memory · {db.ist(db.utcnow()):%H:%M} IST"]
    if free is not None:
        lines.append(f"Free: {free}%")
    if swap is not None:
        lines.append(f"Swap used: {swap} GB")
    if ssd_today is not None:
        lines.append(f"SSD written today: {ssd_today / 1e9:.0f} GB")
    if models is not None:
        lines.append("AI model: " + (", ".join(models) if models else "none loaded"))
    if blender:
        lines.append("Blender: rendering")
    if run_state.get("running"):
        what = run_state.get("detail") or run_state.get("stage") or "working"
        vid = f"#{run_state['video_id']} " if run_state.get("video_id") else ""
        lines.append(f"Production: {vid}{what}")
    elif run_state:
        lines.append("Production: between cycles")
    return "\n".join(lines)


def send(settings) -> str:
    from src.services.telegram import Telegram

    text = format_report(
        free_percent(),
        swap_used_gb(),
        loaded_models(),
        _get(PORTAL + "/api/run-state"),
        blender_running(),
        ssd_written_today(
            settings.data_path / "ssd_writes.json", ssd_written_bytes(), f"{db.ist(db.utcnow()):%Y-%m-%d}"
        ),
    )
    Telegram.from_settings(settings).send_text(text)
    return text
