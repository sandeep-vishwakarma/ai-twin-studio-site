"""Per-channel voice character applied to the finished narration (voice.wav), before captions.

tempo  — 1.08 = 8% faster, pitch unchanged
pitch  — semitones (−1.2 = a little deeper), speed unchanged
reverb — 0 = dry, 1 = a soft "mystery" room (the level the Vigyan Rahasya samples used)

Only tempo moves time; voice_script rescales the timings by the measured new length.
"""

from dataclasses import dataclass
from pathlib import Path

from src.media import run


@dataclass(frozen=True)
class VoiceFx:
    tempo: float = 1.0
    pitch: float = 0.0
    reverb: float = 0.0

    @property
    def active(self) -> bool:
        return abs(self.tempo - 1) > 1e-3 or abs(self.pitch) > 1e-3 or self.reverb > 1e-3

    @classmethod
    def of(cls, ch) -> "VoiceFx":
        tempo = min(1.5, max(0.7, float(getattr(ch, "voice_tempo", 1.0) or 1.0)))
        pitch = min(4.0, max(-4.0, float(getattr(ch, "voice_pitch", 0.0) or 0.0)))
        reverb = min(1.5, max(0.0, float(getattr(ch, "voice_reverb", 0.0) or 0.0)))
        return cls(tempo, pitch, reverb)

    def filter(self, sr: int) -> str:
        parts = []
        factor = 2 ** (self.pitch / 12)
        if abs(self.pitch) > 1e-3:  # resample trick shifts pitch and speed; atempo puts the speed back
            parts += [f"asetrate={sr * factor:.3f}", f"aresample={sr}"]
        speed = self.tempo / factor
        while speed > 2.0:  # atempo takes 0.5–2 per stage
            parts.append("atempo=2.0")
            speed /= 2.0
        while speed < 0.5:
            parts.append("atempo=0.5")
            speed /= 0.5
        if abs(speed - 1) > 1e-4:
            parts.append(f"atempo={speed:.5f}")
        if self.pitch < -1e-3:  # a deeper voice gets a little warmth back in the lows
            parts.append("equalizer=f=120:t=q:w=1:g=2.5")
        if self.reverb > 1e-3:
            r = self.reverb
            parts.append(f"aecho=0.8:0.55:70|140:{0.22 * r:.3f}|{0.12 * r:.3f}")
        return ",".join(parts) or "anull"


def apply(path: Path, fx: VoiceFx, sr: int) -> None:
    """Rewrite the wav in place with the channel's voice character."""
    if not fx.active:
        return
    tmp = path.with_name(path.stem + ".fx.wav")
    run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(path),
         "-af", fx.filter(sr), "-ar", str(sr), "-ac", "1", str(tmp)])  # fmt: skip
    tmp.replace(path)
