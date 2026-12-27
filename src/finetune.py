"""Fine-tuning the writer on your own approved scripts (LoRA, MLX, on this Mac).

Flow (automatic in the Manager, or `twin learn train`):
  1. collect  — every approved/published item's accepted writing steps (training_pairs.jsonl)
  2. export   — chat-format train/valid JSONL (90/10, deterministic split)
  3. train    — `mlx_lm lora` on the 4-bit MLX base, prompt masked, gradient checkpointing (16 GB)
  4. evaluate — base vs tuned on the held-out prompts: valid JSON + guardrails + length
  5. promote  — only if the tuned model beats the base; the writer then uses it for voice-overs /
                community posts (Ollama keeps every other job and is the fallback)

Ollama can no longer load LoRA adapters (removed in 0.34.1), so the tuned model is served with MLX.
"""

import hashlib
import json
import subprocess
import sys
from pathlib import Path

from pydantic import BaseModel, ValidationError
from sqlmodel import col, select

from src import db
from src.config import Settings
from src.db import VideoStatus
from src.planner.guardrails import check_community, check_text
from src.planner.schema import ChapterNarration, CommunityPost, Narration

TRAINED_KINDS: dict[str, type[BaseModel]] = {
    "Narration": Narration,
    "ChapterNarration": ChapterNarration,
    "CommunityPost": CommunityPost,
}
STATE_KEY = "finetune_state"


# --- state -----------------------------------------------------------------------------


def state(s: Settings) -> dict:
    with db.session(s.db_path) as ses:
        return json.loads(db.kv_get(ses, STATE_KEY, "{}") or "{}")


def save_state(s: Settings, st: dict) -> None:
    with db.session(s.db_path) as ses:
        db.kv_set(ses, STATE_KEY, json.dumps(st))


def active_adapter(s: Settings) -> Path | None:
    path = state(s).get("active_adapter")
    return Path(path) if path and Path(path).exists() else None


# --- 1–2: collect & export ----------------------------------------------------------------


def collect(s: Settings) -> list[dict]:
    """Training pairs from items you approved (rejected / failed items never teach the model)."""
    with db.session(s.db_path) as ses:
        good = ses.exec(
            select(db.Video.id).where(col(db.Video.status).in_([VideoStatus.approved, VideoStatus.published]))
        ).all()
    pairs = []
    for vid in good:
        path = s.videos_path / f"{vid:05d}" / "training_pairs.jsonl"
        if not path.exists():
            continue
        for line in path.read_text().splitlines():
            try:
                p = json.loads(line)
            except ValueError:
                continue
            if p.get("kind") in TRAINED_KINDS:
                pairs.append(p)
    return pairs


def _messages(p: dict) -> dict:
    return {"messages": [
        {"role": "system", "content": p["system"]},
        {"role": "user", "content": p["prompt"] + _json_hint(TRAINED_KINDS[p["kind"]])},
        {"role": "assistant", "content": p["output"]},
    ]}  # fmt: skip


def _json_hint(schema: type[BaseModel]) -> str:
    return f"\n\nAnswer with JSON only, matching this schema: {json.dumps(schema.model_json_schema())}"


def export(s: Settings, out_dir: Path) -> tuple[int, int]:
    """Deterministic 90/10 split by content hash, so re-exports keep the same validation set."""
    pairs = collect(s)
    out_dir.mkdir(parents=True, exist_ok=True)
    train, valid = [], []
    for p in pairs:
        bucket = int(hashlib.sha256(p["prompt"].encode()).hexdigest(), 16) % 10
        (valid if bucket == 0 else train).append(_messages(p))
    if not valid and len(train) > 4:
        valid.append(train.pop())
    for name, rows in (("train", train), ("valid", valid)):
        (out_dir / f"{name}.jsonl").write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        )
    return len(train), len(valid)


# --- 3: train ------------------------------------------------------------------------------


def train_command(base: str, data: Path, adapter: Path, iters: int) -> list[str]:
    return [
        sys.executable, "-m", "mlx_lm", "lora",
        "--model", base, "--train", "--data", str(data), "--adapter-path", str(adapter),
        "--iters", str(iters), "--batch-size", "1", "--num-layers", "8",
        "--learning-rate", "1e-5", "--mask-prompt", "--grad-checkpoint", "--max-seq-length", "3072",
    ]  # fmt: skip


def train(s: Settings, iters: int | None = None, log=print) -> Path:
    root = s.data_path / "finetune"
    version = f"v{len(state(s).get('history', [])) + 1}"
    data, adapter = root / version / "data", root / version / "adapter"
    n_train, n_valid = export(s, data)
    if n_train < 4:
        raise RuntimeError(f"only {n_train} training examples — approve more videos first")
    iters = iters or min(600, max(100, n_train * 3))
    log(
        f"training {version}: {n_train} examples ({n_valid} held out), {iters} iterations on {s.finetune_base_model}"
    )
    with (root / version / "train.log").open("w") as fh:
        proc = subprocess.run(
            train_command(s.finetune_base_model, data, adapter, iters), stdout=fh, stderr=subprocess.STDOUT
        )
    if proc.returncode != 0:
        raise RuntimeError(f"training failed — see {root / version / 'train.log'}")
    return adapter


# --- 4: evaluate -----------------------------------------------------------------------------


def _score_output(kind: str, text: str) -> float:
    """1.0 = valid JSON that passes the guardrails and is a sensible length; partial credit otherwise."""
    schema = TRAINED_KINDS[kind]
    try:
        obj = schema.model_validate_json(_strip_fences(text))
    except ValidationError:
        return 0.0
    if isinstance(obj, CommunityPost):
        return 1.0 if not check_community(obj.text, obj.poll_question, obj.poll_options) else 0.5
    sentences = obj.sentences
    words = len(" ".join(sentences).split())
    ok_len = 60 <= words <= 400 if kind == "Narration" else 40 <= words <= 500
    return (0.5 if not check_text(" ".join(sentences)) else 0.0) + (0.5 if ok_len else 0.0)


def _strip_fences(text: str) -> str:
    text = text.strip()
    if "</think>" in text:
        text = text.split("</think>", 1)[1].strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0]
    return text


def evaluate(s: Settings, adapter: Path | None, data: Path, limit: int = 12) -> float:
    """Average score of a model (base when adapter is None) on the held-out prompts."""
    from mlx_lm import generate, load

    rows = [json.loads(line) for line in (data / "valid.jsonl").read_text().splitlines()][:limit]
    if not rows:
        return 0.0
    model, tok = load(s.finetune_base_model, adapter_path=str(adapter) if adapter else None)
    total = 0.0
    for r in rows:
        msgs = r["messages"][:2]
        kind = next(
            k for k, sch in TRAINED_KINDS.items() if json.dumps(sch.model_json_schema()) in msgs[1]["content"]
        )
        prompt = tok.apply_chat_template(
            msgs, add_generation_prompt=True, tokenize=False, enable_thinking=False
        )
        total += _score_output(kind, generate(model, tok, prompt=prompt, max_tokens=1500, verbose=False))
    return round(total / len(rows), 3)


# --- 5: the whole run ----------------------------------------------------------------------


def status(s: Settings) -> dict:
    st = state(s)
    n = len(collect(s))
    return {
        "examples": n,
        "needed": s.finetune_min_examples,
        "ready": n >= s.finetune_min_examples,
        "new_since_last": n - st.get("examples_at_last_train", 0),
        "active_adapter": st.get("active_adapter"),
        "history": st.get("history", []),
        "base_model": s.finetune_base_model,
        "enabled": s.finetune_enabled,
    }


def due(s: Settings) -> bool:
    st = status(s)
    return st["enabled"] and st["ready"] and (st["active_adapter"] is None or st["new_since_last"] >= 20)


def run(s: Settings, iters: int | None = None, log=print) -> dict:
    adapter = train(s, iters, log)
    data = adapter.parent / "data"
    log("evaluating base vs tuned on held-out prompts…")
    base_score = evaluate(s, None, data)
    tuned_score = evaluate(s, adapter, data)
    promoted = tuned_score > base_score + 0.05
    st = state(s)
    entry = {"version": adapter.parent.name, "at": db.utcnow().isoformat(), "examples": len(collect(s)),
             "base_score": base_score, "tuned_score": tuned_score, "promoted": promoted}  # fmt: skip
    st.setdefault("history", []).append(entry)
    st["examples_at_last_train"] = entry["examples"]
    if promoted:
        st["active_adapter"] = str(adapter)
    save_state(s, st)
    log(
        f"base {base_score:.2f} vs tuned {tuned_score:.2f} → {'promoted ✅' if promoted else 'kept the current model'}"
    )
    return entry


def use_base(s: Settings) -> None:
    st = state(s)
    st["active_adapter"] = None
    save_state(s, st)
