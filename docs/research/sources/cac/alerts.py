"""Audio alert cues using generated WAV files and QSoundEffect (with beep fallback)."""

from __future__ import annotations

import logging
import math
import os
import struct
import wave
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QUrl
from PySide6.QtWidgets import QApplication

from dash.applog import appdata_dir

try:
    from PySide6.QtMultimedia import QSoundEffect as _QSoundEffect
except Exception:  # pragma: no cover - optional QtMultimedia plugin
    _QSoundEffect = None

_LOG = logging.getLogger(__name__)
_SAMPLE_RATE = 22050

# Each cue is a sequence of (freq_hz, duration_s, amplitude_0_to_1) segments.
# freq_hz == 0 produces silence.
CUE_PATTERNS: dict[str, tuple[tuple[float, float, float], ...]] = {
    "link_lost": ((880.0, 0.14, 0.45), (0.0, 0.04, 0.0), (440.0, 0.22, 0.45)),
    "kill": (
        (1200.0, 0.10, 0.55),
        (0.0, 0.05, 0.0),
        (1200.0, 0.10, 0.55),
        (0.0, 0.05, 0.0),
        (1200.0, 0.12, 0.55),
    ),
    "mode_mismatch": (
        (660.0, 0.12, 0.45),
        (880.0, 0.12, 0.45),
        (660.0, 0.14, 0.45),
    ),
    "stall": ((330.0, 0.16, 0.5), (0.0, 0.06, 0.0), (330.0, 0.16, 0.5)),
    # Critical hardware fault (STM fault bits or Pi >= 82 C): rising, hard to miss.
    "critical": (
        (700.0, 0.12, 0.55),
        (0.0, 0.04, 0.0),
        (900.0, 0.12, 0.55),
        (0.0, 0.04, 0.0),
        (1100.0, 0.18, 0.55),
    ),
    "one_minute_left": ((1000.0, 0.22, 0.45),),
    "must_move": ((520.0, 0.12, 0.45), (0.0, 0.04, 0.0), (780.0, 0.18, 0.45)),
}


def default_sounds_dir() -> Path:
    """Return ``%APPDATA%\\CAC2027Dashboard\\sounds`` with a home fallback."""
    return appdata_dir("sounds")


def _write_cue_wav(path: Path, segments: tuple[tuple[float, float, float], ...]) -> None:
    """Generate a short 16-bit mono PCM WAV file for the given tone segments."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frames: bytearray = bytearray()
    fade_samples = int(0.008 * _SAMPLE_RATE)

    for freq_hz, duration_s, amp in segments:
        count = max(1, int(round(duration_s * _SAMPLE_RATE)))
        for i in range(count):
            if freq_hz <= 0.0 or amp <= 0.0:
                sample = 0
            else:
                env = 1.0
                if fade_samples > 0:
                    if i < fade_samples:
                        env = i / fade_samples
                    elif i >= count - fade_samples:
                        env = max(0.0, (count - 1 - i) / fade_samples)
                val = math.sin(2.0 * math.pi * freq_hz * (i / _SAMPLE_RATE))
                sample = int(max(-32767, min(32767, round(val * amp * env * 32767))))
            frames.extend(struct.pack("<h", sample))

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(_SAMPLE_RATE)
        wf.writeframes(bytes(frames))


def ensure_cue_wavs(sounds_dir: str | Path | None = None) -> dict[str, Path]:
    """Ensure all cue WAV files exist in ``sounds_dir`` and return their paths."""
    target = Path(sounds_dir) if sounds_dir is not None else default_sounds_dir()
    paths: dict[str, Path] = {}
    for cue, segments in CUE_PATTERNS.items():
        wav_path = target / f"{cue}.wav"
        if not wav_path.is_file():
            try:
                _write_cue_wav(wav_path, segments)
            except OSError as exc:
                _LOG.warning("Could not write sound file %s: %s", wav_path, exc)
                continue
        paths[cue] = wav_path
    return paths


def _is_env_muted() -> bool:
    """Return True when audio alerts must stay silent due to environment flags."""
    return (
        os.environ.get("CAC_DASH_MUTE") == "1"
        or bool(os.environ.get("PYTEST_CURRENT_TEST"))
        or os.environ.get("QT_QPA_PLATFORM", "").strip().lower() == "offscreen"
    )


class AlertManager(QObject):
    """Plays short WAV audio cues via QSoundEffect, falling back to QApplication.beep."""

    def __init__(
        self,
        *,
        enabled: bool = True,
        sounds_dir: str | Path | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._enabled = bool(enabled)
        self._env_muted = _is_env_muted()
        self._sounds_dir = (
            Path(sounds_dir) if sounds_dir is not None else default_sounds_dir()
        )
        self._effects: dict[str, Any] = {}
        self._init_effects()

    def _init_effects(self) -> None:
        wav_paths = ensure_cue_wavs(self._sounds_dir)
        if _QSoundEffect is None:
            return
        for cue, wav_path in wav_paths.items():
            try:
                eff = _QSoundEffect(self)
                eff.setSource(QUrl.fromLocalFile(str(wav_path)))
                eff.setVolume(0.75)
                self._effects[cue] = eff
            except Exception:
                pass

    @property
    def enabled(self) -> bool:
        """True when audio alerts are unmuted."""
        return self._enabled

    def set_enabled(self, enabled: bool) -> None:
        """Enable or mute audio alerts."""
        self._enabled = bool(enabled)

    def play(self, cue: str) -> None:
        """Play a named cue if enabled, falling back silently to QApplication.beep."""
        if self._env_muted or not self._enabled:
            return
        eff = self._effects.get(cue)
        if eff is not None:
            try:
                eff.play()
                return
            except Exception:
                pass
        try:
            QApplication.beep()
        except Exception:
            pass
