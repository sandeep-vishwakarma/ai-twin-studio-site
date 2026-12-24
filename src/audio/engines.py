"""Local Apple Silicon voice clone (mlx-audio) and transcription (mlx-whisper).

Models load lazily on first use and stay resident for the rest of the run.
Tests use fakes that satisfy the same protocols, so they never touch MLX.
"""

from pathlib import Path
from typing import Protocol

import numpy as np

from src.audio.align import Word


class TTSEngine(Protocol):
    sample_rate: int

    def synthesize(self, text: str, ref_audio: Path, seed: int = 0) -> np.ndarray: ...


class ASREngine(Protocol):
    def transcribe(self, audio: Path) -> tuple[str, list[Word]]: ...


class MlxVoiceClone:
    """Chatterbox (or another mlx-audio cloning model) conditioned on voice_ref.wav."""

    def __init__(self, model_id: str, exaggeration: float = 0.35):
        self.model_id = model_id
        self.exaggeration = exaggeration
        self._model = None
        self.sample_rate = 24000

    def _load(self):
        if self._model is None:
            from mlx_audio.tts.utils import load

            self._model = load(self.model_id)
            self.sample_rate = getattr(self._model, "sample_rate", self.sample_rate)
        return self._model

    def synthesize(self, text: str, ref_audio: Path, seed: int = 0) -> np.ndarray:
        import mlx.core as mx

        model = self._load()
        mx.random.seed(seed)
        chunks = []
        for result in model.generate(
            text, ref_audio=str(ref_audio), exaggeration=self.exaggeration, verbose=False
        ):
            chunks.append(np.asarray(result.audio, dtype=np.float32))
            self.sample_rate = result.sample_rate
        if not chunks:
            raise RuntimeError("TTS produced no audio")
        return np.concatenate(chunks)


class MlxWhisper:
    def __init__(self, model_id: str, language: str = "en"):
        self.model_id = model_id
        self.language = language

    def transcribe(self, audio: Path) -> tuple[str, list[Word]]:
        import mlx_whisper

        result = mlx_whisper.transcribe(
            str(audio), path_or_hf_repo=self.model_id, word_timestamps=True, language=self.language
        )
        words = [
            Word(w["word"].strip(), round(float(w["start"]), 3), round(float(w["end"]), 3))
            for seg in result.get("segments", [])
            for w in seg.get("words", [])
            if w["word"].strip()
        ]
        return result.get("text", "").strip(), words
