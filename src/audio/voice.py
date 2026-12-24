"""Phase 2 — voice a script segment by segment with QA, then build the timeline and captions.

Each segment is synthesised on its own and checked with Whisper; if the word error
rate is above `max_wer` it is re-generated with a new seed (best attempt kept). The
voiced segments are joined with short gaps, and their real durations become the
timeline that the video stage cuts avatar / b-roll shots to.

Outputs in the video's folder: segments/seg_NN.wav, voice.wav, timeline.json,
words.json, captions.ass.
"""

import json
import wave
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from src.audio.align import Word, align_words, wer
from src.audio.captions import write_captions
from src.audio.engines import ASREngine, TTSEngine
from src.planner.schema import VideoScript

SEGMENT_GAP_S = 0.18


class VoiceQAError(RuntimeError):
    pass


@dataclass
class VoiceResult:
    voice: Path
    timeline: Path
    words: Path
    captions: Path
    duration_s: float
    worst_wer: float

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


def voice_script(
    script: VideoScript,
    ref_audio: Path,
    out_dir: Path,
    tts: TTSEngine,
    asr: ASREngine,
    max_wer: float = 0.15,
    attempts: int = 3,
) -> VoiceResult:
    seg_dir = out_dir / "segments"
    seg_dir.mkdir(parents=True, exist_ok=True)

    pieces: list[np.ndarray] = []
    timeline: list[dict] = []
    all_words: list[Word] = []
    offset = 0.0
    sr = tts.sample_rate
    worst = 0.0

    for i, seg in enumerate(script.segments, start=1):
        seg_path = seg_dir / f"seg_{i:02d}.wav"
        best: tuple[float, np.ndarray, list[Word], int] | None = None
        for attempt in range(attempts):
            audio = trim_silence(tts.synthesize(seg.narration, ref_audio, seed=attempt), tts.sample_rate)
            sr = tts.sample_rate
            write_wav(seg_path, audio, sr)
            heard_text, heard_words = asr.transcribe(seg_path)
            score = wer(seg.narration, heard_text)
            if best is None or score < best[0]:
                best = (score, audio, heard_words, attempt + 1)
            if score <= max_wer:
                break
        score, audio, heard_words, used = best
        if score > max_wer:
            raise VoiceQAError(
                f"segment {i}: word error rate {score:.0%} after {attempts} attempts "
                f"(limit {max_wer:.0%}) — text: {seg.narration!r}"
            )
        write_wav(seg_path, audio, sr)  # the kept attempt may not be the last one written
        worst = max(worst, score)

        duration = len(audio) / sr
        timeline.append(
            {
                "index": i,
                "kind": seg.kind,
                "start": round(offset, 3),
                "end": round(offset + duration, 3),
                "narration": seg.narration,
                "visual_prompt": seg.visual_prompt,
                "motion_prompt": seg.motion_prompt,
                "audio": str(seg_path),
                "wer": round(score, 3),
                "attempts": used,
            }
        )
        all_words += [w.shifted(offset) for w in align_words(seg.narration, heard_words)]

        pieces.append(audio)
        offset += duration
        if i < len(script.segments):
            pieces.append(np.zeros(int(SEGMENT_GAP_S * sr), dtype=np.float32))
            offset += SEGMENT_GAP_S

    voice_path = out_dir / "voice.wav"
    write_wav(voice_path, np.concatenate(pieces), sr)
    timeline_path = out_dir / "timeline.json"
    timeline_path.write_text(json.dumps({"duration": round(offset, 3), "segments": timeline}, indent=2))
    words_path = out_dir / "words.json"
    words_path.write_text(json.dumps([w.to_dict() for w in all_words], indent=2))
    captions_path = write_captions(all_words, out_dir / "captions.ass")
    return VoiceResult(voice_path, timeline_path, words_path, captions_path, offset, worst)
