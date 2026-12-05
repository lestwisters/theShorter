"""Accès vidéo bas niveau via le binaire ffmpeg fourni par imageio-ffmpeg."""
from __future__ import annotations

import logging
import re
import subprocess
from pathlib import Path
from typing import Iterator

import imageio_ffmpeg
import numpy as np

FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()
# imageio-ffmpeg signale le redimensionnement volontaire (scale=) comme un avertissement : on le masque
logging.getLogger("imageio_ffmpeg").setLevel(logging.ERROR)


def probe(path: str | Path) -> dict:
    """Retourne largeur, hauteur, fps, durée et présence d'audio."""
    gen = imageio_ffmpeg.read_frames(str(path))
    meta = next(gen)
    gen.close()
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    has_audio = bool(re.search(r"Stream #\S+.*Audio:", proc.stderr))
    w, h = meta["size"]
    fps = float(meta.get("fps") or 30.0)
    return {
        "width": int(w),
        "height": int(h),
        "fps": fps if 1 < fps < 121 else 30.0,
        "duration": float(meta.get("duration") or 0.0),
        "has_audio": has_audio,
    }


def iter_frames(
    path: str | Path,
    start: float,
    duration: float,
    fps: float,
    size: tuple[int, int],
    src_size: tuple[int, int],
) -> Iterator[np.ndarray]:
    """Décode [start, start+duration] à `fps`, redimensionné à `size` (w, h), en RGB."""
    w, h = size
    vf = [f"fps={fps:.3f}"]
    if (w, h) != tuple(src_size):
        vf.append(f"scale={w}:{h}")
    gen = imageio_ffmpeg.read_frames(
        str(path),
        input_params=["-ss", f"{max(0.0, start):.3f}"],
        output_params=["-t", f"{duration:.3f}", "-vf", ",".join(vf), "-an"],
    )
    next(gen)  # métadonnées
    frame_bytes = w * h * 3
    try:
        for raw in gen:
            if len(raw) != frame_bytes:
                continue
            yield np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)
    finally:
        gen.close()


class VideoWriter:
    """Encodeur H.264 alimenté frame par frame (RGB)."""

    def __init__(self, path: str | Path, size: tuple[int, int], fps: float):
        self._gen = imageio_ffmpeg.write_frames(
            str(path),
            size,
            fps=fps,
            codec="libx264",
            pix_fmt_in="rgb24",
            pix_fmt_out="yuv420p",
            quality=None,
            macro_block_size=2,
            ffmpeg_log_level="error",
            output_params=["-crf", "20", "-preset", "veryfast"],
        )
        self._gen.send(None)

    def write(self, frame: np.ndarray) -> None:
        self._gen.send(np.ascontiguousarray(frame))

    def close(self) -> None:
        self._gen.close()


def mux_audio(video_tmp: Path, src: Path, pieces: list[tuple[float, float]], out: Path, has_audio: bool) -> None:
    """Ajoute à la vidéo rendue l'audio source des segments `pieces`, concaténés."""
    if not has_audio:
        cmd = [FFMPEG, "-y", "-i", str(video_tmp), "-c", "copy", "-movflags", "+faststart", str(out)]
    else:
        parts = [
            f"[1:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]"
            for i, (s, e) in enumerate(pieces)
        ]
        concat = "".join(f"[a{i}]" for i in range(len(pieces))) + f"concat=n={len(pieces)}:v=0:a=1[aout]"
        cmd = [
            FFMPEG, "-y", "-i", str(video_tmp), "-i", str(src),
            "-filter_complex", ";".join(parts + [concat]),
            "-map", "0:v", "-map", "[aout]",
            "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart", str(out),
        ]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg (mux) a échoué : {proc.stderr[-1500:]}")
