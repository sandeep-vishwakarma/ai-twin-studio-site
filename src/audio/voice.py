"""Phase 2 — voice a script segment by segment with QA, then build the timeline and captions.

Each segment is synthesised on its own and checked with Whisper; if the word error
rate is above `max_wer` it is re-generated with a new seed (best attempt kept). If it still
fails, `rephrase` (when given) rewrites the sentence into something easier to say and that is
voiced instead — the new wording is reported in `VoiceResult.rewritten` so the script can be updated. The
voiced segments are joined with short gaps, and their real durations become the
timeline that the video stage cuts avatar / b-roll shots to.

Outputs in the video's folder: segments/seg_NN.wav, voice.wav, timeline.json,
words.json, captions.ass.
"""

import json
import wave
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from src.audio.align import Word, align_words, wer
from src.audio.captions import write_captions
from src.audio.engines import ASREngine, TTSEngine
from src.audio.fx import VoiceFx
from src.audio.fx import apply as apply_fx
from src.planner.schema import VideoScript

SEGMENT_GAP_S = 0.18


class VoiceQAError(RuntimeError):
    pass


def _slide_kept(seg, text: str) -> bool:
    """A slide stays if the line is unchanged, or reworded in a way that still says what it shows."""
    scene = getattr(seg, "scene", None)
    if not scene:
        return False
    if text == seg.narration:
        return True
    from src.desks import slide_survives

    return slide_survives(scene, text)


@dataclass
class VoiceResult:
    voice: Path
    timeline: Path
    words: Path
    captions: Path
    duration_s: float
    worst_wer: float
    rewritten: dict[int, str] = field(default_factory=dict)  # segment index (0-based) → new narration

    def artifacts(self) -> dict:
        return {
            "voice": str(self.voice),
            "timeline": str(self.timeline),
            "words": str(self.words),
            "captions": str(self.captions),
            "duration_s": round(self.duration_s, 2),
            "worst_wer": round(self.worst_wer, 3),
        }


def trim_silence(audio: np.ndarray, sr: int, threshold: float = 0.01, pad_s: float = 0.04) -> np.ndarray:
    loud = np.flatnonzero(np.abs(audio) > threshold)
    if loud.size == 0:
        return audio[:0]
    pad = int(pad_s * sr)
    return audio[max(0, loud[0] - pad) : loud[-1] + pad + 1]


def write_wav(path: Path, audio: np.ndarray, sr: int) -> None:
    pcm = (np.clip(audio, -1.0, 1.0) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes(pcm.tobytes())


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path)) as f:
        frames = f.readframes(f.getnframes())
        return np.frombuffer(frames, dtype="<i2").astype(np.float32) / 32767, f.getframerate()


def _cached_section(meta_path: Path, wav_path: Path, narration: str, max_wer: float, voice: str = ""):
    """((score, audio, words, attempts), sample_rate) for a section already voiced with this exact text
    in this same voice (switching to your own voice re-voices everything)."""
    try:
        meta = json.loads(meta_path.read_text())
        # a section reworded for the voice is saved under its new text; "source" is the script's line
        if narration not in (meta["narration"], meta.get("source")):
            return None
        if meta.get("voice", "") != voice or not wav_path.exists():
            return None
        audio, sr = _read_wav(wav_path)
        words = [Word(**w) for w in meta["words"]]
        return (meta["wer"], audio, words, meta["attempts"]), sr
    except (OSError, ValueError, KeyError, TypeError):
        return None


def voice_script(
    script: VideoScript,
    ref_audio: Path | None,
    out_dir: Path,
    tts: TTSEngine,
    asr: ASREngine,
    max_wer: float = 0.15,
    attempts: int = 3,
    language: str = "en",
    on_progress: Callable[[int, int], None] | None = None,
    rephrase: Callable[[str, int], str | None] | None = None,
    rewrites: int = 3,
    fx: VoiceFx | None = None,
) -> VoiceResult:
    voice_id = (
        f"{type(tts).__name__}:{getattr(tts, 'model_id', '')}:{getattr(tts, 'voice', '')}:{ref_audio or ''}"
    )
    seg_dir = out_dir / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)

    pieces: list[np.ndarray] = []
    timeline: list[dict] = []
    all_words: list[Word] = []
    offset = 0.0
    sr = tts.sample_rate
    worst = 0.0

    hard_limit = min(0.45, max_wer * 2)  # a section this bad always fails
    borderline_allowed = max(1, len(script.segments) // 20)  # up to 5% may sit between the two limits
    borderline: list[int] = []
    rewritten: dict[int, str] = {}

    def voice_text(text: str, best):
        for attempt in range(attempts):
            audio = trim_silence(tts.synthesize(text, ref_audio, seed=attempt), tts.sample_rate)
            write_wav(seg_path, audio, tts.sample_rate)
            heard_text, heard_words = asr.transcribe(seg_path)
            score = wer(text, heard_text, language)
            if best is None or score < best[0]:
                best = (score, audio, heard_words, attempt + 1, text)
            if score <= max_wer:
                break
        return best

    for i, seg in enumerate(script.segments, start=1):
        if on_progress:
            on_progress(i - 1, len(script.segments))
        seg_path = seg_dir / f"seg_{i:02d}.wav"
        meta_path = seg_path.with_suffix(".json")
        best: tuple[float, np.ndarray, list[Word], int, str] | None = None
        cached = _cached_section(meta_path, seg_path, seg.narration, max_wer, voice_id)
        if cached:  # voiced and checked on an earlier attempt — reuse instead of re-voicing
            (c_score, c_audio, c_words, c_used), sr = cached
            best = (c_score, c_audio, c_words, c_used, seg.narration)
        else:
            best = voice_text(seg.narration, None)
            sr = tts.sample_rate
        # Still failing: say it differently (split squashed names, drop acronyms, simpler words).
        tried = {seg.narration}
        for r in range(rewrites if rephrase else 0):
            if best[0] <= max_wer:
                break
            new = rephrase(best[4], r)
            if not new or new in tried:
                continue
            tried.add(new)
            best = voice_text(new, best)
            sr = tts.sample_rate
        score, audio, heard_words, used, text = best
        if text != seg.narration:
            rewritten[i - 1] = text
        if score > max_wer:
            borderline.append(i)
            if score > hard_limit or len(borderline) > borderline_allowed:
                raise VoiceQAError(
                    f"segment {i}: word error rate {score:.0%} after {attempts} attempts "
                    f"(limit {max_wer:.0%}; {len(borderline)} borderline section(s)) — text: {text!r}"
                )
        write_wav(seg_path, audio, sr)  # the kept attempt may not be the last one written
        meta_path.write_text(json.dumps({
            "narration": text, "source": seg.narration, "voice": voice_id, "wer": score, "attempts": used, "sample_rate": sr,
            "words": [w.to_dict() for w in heard_words],
        }, ensure_ascii=False))  # fmt: skip
        worst = max(worst, score)

        duration = len(audio) / sr
        timeline.append(
            {
                "index": i,
                "kind": seg.kind,
                "start": round(offset, 3),
                "end": round(offset + duration, 3),
                "narration": text,
                "visual_prompt": seg.visual_prompt,
                "motion_prompt": seg.motion_prompt,
                "stock_query": seg.stock_query,
                # a slide was checked against the written line; if QA reworded it, show footage instead
                "scene": seg.scene.model_dump() if _slide_kept(seg, text) else None,
                "audio": str(seg_path),
                "wer": round(score, 3),
                "attempts": used,
            }
        )
        all_words += [w.shifted(offset) for w in align_words(text, heard_words)]

        pieces.append(audio)
        offset += duration
        if i < len(script.segments):
            pieces.append(np.zeros(int(SEGMENT_GAP_S * sr), dtype=np.float32))
            offset += SEGMENT_GAP_S

    voice_path = out_dir / "voice.wav"
    write_wav(voice_path, np.concatenate(pieces), sr)
    if fx is not None and fx.active:  # the channel's voice character; only tempo moves the timings
        before = len(np.concatenate(pieces))
        apply_fx(voice_path, fx, sr)
        with wave.open(str(voice_path)) as f:
            scale = f.getnframes() / before  # measured, so captions stay locked to the real audio

        def moved(t: float) -> float:
            return round(t * scale, 3)

        offset = moved(offset)
        for row in timeline:
            row["start"], row["end"] = moved(row["start"]), moved(row["end"])
        all_words = [Word(w.text, moved(w.start), moved(w.end)) for w in all_words]
    timeline_path = out_dir / "timeline.json"
    timeline_path.write_text(json.dumps({"duration": round(offset, 3), "segments": timeline}, indent=2))
    words_path = out_dir / "words.json"
    words_path.write_text(json.dumps([w.to_dict() for w in all_words], indent=2))
    captions_path = write_captions(all_words, out_dir / "captions.ass")
    return VoiceResult(voice_path, timeline_path, words_path, captions_path, offset, worst, rewritten)
