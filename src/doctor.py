"""Environment check: hardware tier (plan §2), tools, and configuration."""

import importlib.util
import platform
import shutil
import subprocess
import sys

from rich.console import Console

from src.config import get_settings

# Plan §2 — model choice by unified memory (checkpoints verified to have MLX ports).
TIERS = [
    (64, "64 GB+", "Wan 2.2 / LTX-2.3 bf16, FLUX.2 full precision — batch rendering, high-res B-roll"),
    (24, "24–36 GB", "LTX-2.3 int8, FLUX.2 Klein 4B — 704x512 / 720p B-roll"),
    (
        0,
        "16–18 GB",
        "Chatterbox TTS, MuseTalk 1.5 MLX, FLUX.2 Klein 4B (4-bit), LTX-2.3 int4 --low-ram — "
        "512px B-roll, one heavy model loaded at a time",
    ),
]


def _sysctl(key: str) -> str:
    try:
        return subprocess.run(["sysctl", "-n", key], capture_output=True, text=True).stdout.strip()
    except FileNotFoundError:
        return ""


def memory_gb() -> float:
    raw = _sysctl("hw.memsize")
    return int(raw) / 2**30 if raw.isdigit() else 0.0


def tier_for(mem_gb: float) -> tuple[str, str]:
    for floor, label, models in TIERS:
        if mem_gb >= floor:
            return label, models
    return TIERS[-1][1:]


def run_doctor(console: Console) -> int:
    s = get_settings()
    problems = 0

    def line(ok: bool, label: str, detail: str = "", required: bool = True) -> None:
        nonlocal problems
        problems += required and not ok
        mark = "[green]✓[/]" if ok else ("[red]✗[/]" if required else "[dim]·[/]")
        console.print(f"  {mark} {label}{' — ' + detail if detail else ''}")

    mem = memory_gb()
    label, models = tier_for(mem)
    console.print("[bold]Hardware")
    line(
        platform.machine() == "arm64",
        "Apple Silicon",
        _sysctl("machdep.cpu.brand_string") or platform.machine(),
    )
    console.print(f"  • {mem:.0f} GB unified memory → tier [bold]{label}[/]: {models}")

    console.print("[bold]Tools")
    line(sys.version_info[:2] == (3, 12), "Python 3.12", platform.python_version())
    for tool in ("ffmpeg", "ffprobe"):
        line(
            shutil.which(tool) is not None, tool, shutil.which(tool) or "missing — conda activate aitwin_env"
        )
    for mod, extra in (("mlx_audio", "mlx"), ("mlx_whisper", "mlx")):
        line(importlib.util.find_spec(mod) is not None, mod, f"uv sync --extra {extra}")

    console.print("[bold]Project")
    seeds = (
        [p for p in s.seeds_path.glob("*.*") if not p.name.startswith(".")] if s.seeds_path.exists() else []
    )
    line(len(seeds) >= 5, "seed videos", f"{len(seeds)} in {s.seeds_path} (need 5–10)")
    line((s.twin_path / "voice_ref.wav").exists(), "digital twin ingested", "twin ingest")
    console.print(f"  • niche: {s.niche}")

    console.print("[bold]Agents' brain")
    try:
        import ollama

        models = [m.model for m in ollama.Client(host=s.ollama_host, timeout=5).list().models]
        line(
            s.ollama_model in models,
            f"Ollama {s.ollama_model}",
            "ready" if s.ollama_model in models else f"not pulled — ollama pull {s.ollama_model}",
        )
    except Exception:
        line(False, "Ollama", f"not reachable at {s.ollama_host} — start it (scripts/ollama.sh start)")

    console.print("[bold]Accounts")
    line(bool(s.youtube_api_key), "YOUTUBE_API_KEY", "Identification agent (trends)")
    client_file = s.secrets_path / "youtube_client_secret.json"
    line(
        client_file.exists(),
        "OAuth client file",
        str(client_file) if client_file.exists() else "see README › Google setup",
    )
    line(
        (s.secrets_path / "youtube_token.json").exists(),
        f"YouTube sign-in ({s.youtube_account})",
        "twin auth-youtube",
    )
    line(
        bool(s.telegram_bot_token and s.telegram_chat_id),
        "Telegram",
        "phone approvals (optional — or use the portal)",
        required=False,
    )
    return 1 if problems else 0
