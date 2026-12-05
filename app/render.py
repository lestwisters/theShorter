"""Rendu d'un clip vertical : recadrage dynamique (ou fond flouté), sous-titres, bandeau d'accroche, audio."""
from __future__ import annotations

from pathlib import Path
from typing import Callable

import cv2
import numpy as np

from . import captions as cap
from .media import VideoWriter, iter_frames, mux_audio
from .reframe import CropPath

HOOK_DURATION = 3.0




def _fit_frame(frame: np.ndarray, W: int, H: int) -> np.ndarray:
    """Image entière centrée, en plus petit, sur un fond qui reprend la même vidéo agrandie
    et floutée (flou gaussien) : pas de bandes noires, l'image reste entière."""
    h, w = frame.shape[:2]
    # fond : la vidéo agrandie pour remplir le 9:16, flou gaussien (calculé en petit pour la vitesse)
    s = max(W / w, H / h)
    small = cv2.resize(frame, (max(1, int(w * s / 8)), max(1, int(h * s / 8))), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), 5)
    bg = cv2.resize(small, (max(W, int(np.ceil(w * s))), max(H, int(np.ceil(h * s)))), interpolation=cv2.INTER_LINEAR)
    bg = cv2.GaussianBlur(bg, (0, 0), 6)  # adoucit les blocs de l'agrandissement
    y0, x0 = (bg.shape[0] - H) // 2, (bg.shape[1] - W) // 2
    # légèrement assombri pour détacher la vidéo du fond et garder les sous-titres lisibles
    out = (bg[y0 : y0 + H, x0 : x0 + W].astype(np.float32) * 0.7).astype(np.uint8)
    # premier plan : toute l'image, à la largeur du cadre (ou à sa hauteur si la source est très verticale)
    f = min(W / w, H / h)
    fw, fh = max(2, int(w * f)), max(2, int(h * f))
    fg = cv2.resize(frame, (fw, fh), interpolation=cv2.INTER_AREA)
    top = min(max(0, int(H * 0.5 - fh / 2)), H - fh)  # au milieu de l'écran
    left = (W - fw) // 2
    out[top : top + fh, left : left + fw] = fg
    return out


def render_clip(
    video: Path,
    meta: dict,
    clip: dict,
    words: list[dict],
    path: CropPath,
    style: cap.CaptionStyle,
    out_dir: Path,
    name: str,
    layout: str = "auto",
    out_size: tuple[int, int] = (1080, 1920),
    translations: list[str] | None = None,
    progress: Callable[[float], None] | None = None,
) -> dict:
    W, H = out_size
    fps = min(30.0, meta["fps"])
    pieces: list[tuple[float, float]] = []
    if clip.get("teaser"):
        pieces.append((clip["teaser"]["start"], clip["teaser"]["end"]))
    pieces.append((clip["start"], clip["end"]))

    # sous-titres : mots compris dans le clip (le teaser est inclus dans le clip)
    clip_words = [w for w in words if w["s"] >= clip["start"] - 0.05 and w["e"] <= clip["end"] + 0.05]
    chunks = cap.build_chunks(clip_words, style, clip.get("keywords", []), clip.get("emojis", {}))
    if translations:
        chunks = cap.retime_translated(chunks, translations)
    renderer = cap.CaptionRenderer(style, out_size, chunks)
    hook_img = cap.render_hook(clip.get("hook_text", ""), style, out_size)

    # le mode (serré / plan entier) est décidé plan par plan par l'analyse de recadrage
    modes = {s.mode for s in path.shots} or {"fit"}
    mode = "fill" if modes & {"fill", "zoom"} else "fit"  # résolution de décodage nécessaire
    src_w, src_h = meta["width"], meta["height"]
    # Décodage directement à la résolution utile : en 4K, ffmpeg réduit l'image avant de l'envoyer à Python
    # (zone recadrée déjà à 1080×1920, plus de redimensionnement ; ~12x moins de données en « plan entier »).
    if mode == "fill":
        f = min(1.0, H / src_h)  # la zone recadrée fait toute la hauteur source
    else:
        f = min(1.0, W / src_w, H / src_h)  # l'image entière tient dans le cadre ; le fond flou est basse définition
    dec_w, dec_h = max(2, int(src_w * f) // 2 * 2), max(2, int(src_h * f) // 2 * 2)
    f = dec_h / src_h
    crop_w = min(dec_w, int(round(dec_h * W / H)))
    total_frames = sum(int(round((e - s) * fps)) for s, e in pieces) or 1

    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f"{name}.video.mp4"
    final = out_dir / f"{name}.mp4"
    thumb = out_dir / f"{name}.jpg"
    writer = VideoWriter(tmp, out_size, fps)
    n = 0
    thumb_saved = False
    ok = False
    try:
        for s, e in pieces:
            for i, frame in enumerate(iter_frames(video, s, e - s, fps, (dec_w, dec_h), (src_w, src_h))):
                t_src = s + i / fps
                t_out = n / fps
                m = path.mode_at(t_src)
                if m == "fill":
                    cx = path.at(t_src, src_w / 2) * f
                    x0 = int(round(min(max(cx - crop_w / 2, 0), dec_w - crop_w)))
                    crop = frame[:, x0 : x0 + crop_w]
                    out = cv2.resize(crop, (W, H), interpolation=cv2.INTER_AREA if crop_w > W else cv2.INTER_LINEAR)
                elif m == "zoom":
                    ww = min(dec_w, int(round(path.win_at(t_src) * f)))
                    cx = path.at(t_src, src_w / 2) * f
                    x0 = int(round(min(max(cx - ww / 2, 0), dec_w - ww)))
                    out = _fit_frame(np.ascontiguousarray(frame[:, x0 : x0 + ww]), W, H)
                else:
                    out = _fit_frame(frame, W, H)
                out = np.ascontiguousarray(out)
                renderer.draw(out, t_src)
                if hook_img is not None:
                    cap.draw_hook(out, hook_img, t_out, HOOK_DURATION, cap.hook_y(style))
                if not thumb_saved and t_out >= 0.5:
                    cv2.imwrite(str(thumb), cv2.cvtColor(out, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 85])
                    thumb_saved = True
                writer.write(out)
                n += 1
                if progress and n % 15 == 0:
                    progress(min(1.0, n / total_frames))
        ok = True
    finally:
        writer.close()
        if not ok:  # annulation ou erreur : pas de fichier temporaire orphelin
            tmp.unlink(missing_ok=True)

    mux_audio(tmp, video, pieces, final, meta["has_audio"])
    tmp.unlink(missing_ok=True)

    # SRT aligné sur la timeline du clip exporté (pratique pour Premiere / CapCut)
    offsets, acc = [], 0.0
    for s, e in pieces:
        offsets.append((s, e, acc))
        acc += e - s

    def time_map(t: float):
        for s, e, off in reversed(offsets):  # le clip principal prime sur le teaser
            if s - 0.01 <= t <= e + 0.5:
                return off + min(t, e) - s
        return None

    srt = out_dir / f"{name}.srt"
    srt.write_text(cap.to_srt(chunks, time_map), encoding="utf-8")
    return {"video": final.name, "thumb": thumb.name, "srt": srt.name, "layout": path.summary(), "duration": round(acc, 2)}
