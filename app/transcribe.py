"""Transcription horodatée au mot près avec faster-whisper."""
from __future__ import annotations

import json
import subprocess
import threading
from pathlib import Path
from typing import Callable

import numpy as np

from . import config
from .media import FFMPEG

_models: dict[str, object] = {}
_lock = threading.Lock()


def _get_model(size: str):
    from faster_whisper import WhisperModel

    with _lock:
        if size not in _models:
            _models[size] = WhisperModel(size, device=config.WHISPER_DEVICE, compute_type="int8")
        return _models[size]


def load_audio(video: Path, sr: int = 16000) -> np.ndarray:
    """Décode la piste audio en mono 16 kHz float32 (via ffmpeg, sans dépendre de PyAV)."""
    proc = subprocess.run(
        [FFMPEG, "-nostdin", "-hide_banner", "-loglevel", "error", "-i", str(video),
         "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError("Impossible de lire l'audio : " + proc.stderr.decode("utf-8", "replace")[-500:])
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def transcribe(
    video: Path,
    cache: Path,
    model_size: str | None = None,
    language: str | None = None,
    progress: Callable[[float], None] | None = None,
) -> dict:
    """Retourne {language, duration, segments:[{s,e,text,words:[{w,s,e}]}]} (mis en cache sur disque)."""
    if cache.exists():
        return json.loads(cache.read_text(encoding="utf-8"))

    model = _get_model(model_size or config.WHISPER_MODEL)
    segments, info = model.transcribe(
        load_audio(video),
        language=language or None,
        word_timestamps=True,
        vad_filter=True,
        beam_size=5,
    )
    total = max(info.duration, 1e-6)
    out = {"language": info.language, "duration": info.duration, "segments": []}
    for seg in segments:
        words: list[dict] = []
        for w in seg.words or []:
            txt = w.word.strip()
            if not txt:
                continue
            # Whisper découpe « c'est » en « c » + « 'est » : on recolle les fragments sans espace initial
            if words and (txt[0] in "'’-" or (not w.word.startswith(" ") and not words[-1]["w"].endswith((".", ",", "!", "?")))):
                words[-1]["w"] += txt
                words[-1]["e"] = round(w.end, 3)
                continue
            words.append({"w": txt, "s": round(w.start, 3), "e": round(w.end, 3)})
        out["segments"].append(
            {"s": round(seg.start, 3), "e": round(seg.end, 3), "text": seg.text.strip(), "words": words}
        )
        if progress:
            progress(min(1.0, seg.end / total))

    cache.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def all_words(transcript: dict) -> list[dict]:
    return [w for seg in transcript["segments"] for w in seg["words"]]
