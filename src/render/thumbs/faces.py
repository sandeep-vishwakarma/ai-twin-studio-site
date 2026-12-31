"""Your thumbnail faces: the HD expression sheets you made per channel (data/twin/presenter/thumbnail_sheet,
3×3 photos each) split into single photos, background removed with macOS Vision (cutout.swift), and tagged
with an expression so a thumbnail can ask for "shocked" on Cyber Kavach and get one of that sheet's shocked
photos.  Split once with `split_sheets`; `pick` chooses per video."""

import json
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

POSES = ("smile", "serious", "shocked", "pointing", "thinking", "worried")
SWIFT = Path(__file__).with_name("cutout.swift")

# sheet file (without .png) → channel slugs that use it
SHEET_CHANNELS = {
    "Cyber_Kavach": ["cyber_kavach"],
    "Cinema_Decode_&_Daily_Stories": ["cinema_decode", "main-en"],
    "Paisa_Gyan_&_Vyapar_Pulse": ["paisa_gyan", "vyapar_pulse"],
    "Tech_Jugad_India_&_Auto_Junction": ["techjugad-in", "auto_junction"],
    "Vigyan_Rahasya": ["vigyan_rahasya"],
    "Yojana_Mitra_&_Daily_News_World": ["yojana_mitra", "aiguru-hi"],
}
# expression of each photo, left→right, top→bottom (looked at one by one, 1 Jan 2027)
TAGS = {
    "Cyber_Kavach": ["pointing", "pointing", "shocked", "serious", "pointing", "worried", "serious", "serious", "smile"],
    "Cinema_Decode_&_Daily_Stories": ["smile", "shocked", "shocked", "smile", "thinking", "worried", "smile", "smile",
                                      "smile"],
    "Paisa_Gyan_&_Vyapar_Pulse": ["smile", "thinking", "smile", "pointing", "smile", "smile", "smile", "smile",
                                  "secret"],
    "Tech_Jugad_India_&_Auto_Junction": ["pointing", "smile", "shocked", "smile", "smile", "thinking", "smile",
                                         "thinking", "pointing"],
    "Vigyan_Rahasya": ["shocked", "serious", "shocked", "thinking", "smile", "smile", "pointing", "shocked", "thinking"],
    "Yojana_Mitra_&_Daily_News_World": ["serious", "smile", "pointing", "serious", "smile", "smile", "smile", "serious",
                                        "pointing"],
}  # fmt: skip
# "secret" (finger on lips) is only used when asked for by name
# when a sheet has no photo of the asked-for expression
NEAREST = {"worried": ["thinking", "serious"], "shocked": ["pointing", "serious"], "pointing": ["serious", "smile"],
           "thinking": ["serious", "smile"], "serious": ["thinking", "smile"], "smile": ["thinking"]}  # fmt: skip


def _runs(flags: np.ndarray, min_len: int = 200) -> list[tuple[int, int]]:
    out, start = [], None
    for i, f in enumerate(flags):
        if f and start is None:
            start = i
        if not f and start is not None:
            out.append((start, i))
            start = None
    if start is not None:
        out.append((start, len(flags)))
    return [r for r in out if r[1] - r[0] >= min_len]


def split_sheet(sheet: Path) -> list[Image.Image]:
    """The photos of a sheet, in reading order (photos are separated by white margins)."""
    im = Image.open(sheet).convert("RGB")
    white = np.asarray(im).min(axis=2) > 245
    cols, rows = _runs(white.mean(axis=0) < 0.97), _runs(white.mean(axis=1) < 0.97)
    return [im.crop((c0, r0, c1, r1)) for r0, r1 in rows for c0, c1 in cols]


def cutout_binary(work: Path) -> Path:
    exe = work / "cutout"
    if not exe.exists():
        subprocess.run(
            ["swiftc", "-O", str(SWIFT), "-o", str(exe)], check=True, capture_output=True, timeout=300
        )
    return exe


def split_sheets(src: Path, out: Path) -> dict:
    """Splits and cuts out every known sheet in `src` into `out` and writes out/faces.json:
    {slug: {pose: [png, ...]}}. Photos whose cut-out fails are left out."""
    out.mkdir(parents=True, exist_ok=True)
    exe = cutout_binary(out)
    index: dict[str, dict[str, list[str]]] = {}
    for name, slugs in SHEET_CHANNELS.items():
        sheet = src / f"{name}.png"
        if not sheet.exists():
            continue
        for k, (photo, pose) in enumerate(zip(split_sheet(sheet), TAGS[name], strict=False), 1):
            raw, cut = out / f"{name}_{k}_src.png", out / f"{name}_{k}.png"
            photo.save(raw)
            done = subprocess.run(
                [str(exe), str(raw), str(cut)], capture_output=True, timeout=120, check=False
            )
            raw.unlink(missing_ok=True)
            if done.returncode or not cut.exists():
                continue
            for slug in slugs:
                index.setdefault(slug, {}).setdefault(pose, []).append(cut.name)
    (out / "faces.json").write_text(json.dumps(index, indent=1))
    return index


def pick(faces_dir: Path, slug: str, pose: str, seed: int) -> Path | None:
    """One of the channel's photos with this expression (or the nearest one); `seed` (the video id) rotates
    between photos so neighbouring videos don't share a face."""
    try:
        index = json.loads((faces_dir / "faces.json").read_text()).get(slug) or {}
    except (OSError, ValueError):
        return None
    for p in [pose, *NEAREST.get(pose, []), *POSES]:
        if index.get(p):
            return faces_dir / index[p][seed % len(index[p])]
    return None
