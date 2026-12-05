"""Aperçu animé du style de sous-titres : un court clip rendu par le vrai moteur (identique à l'export)."""
from __future__ import annotations

import hashlib
import json
import threading
from pathlib import Path

import numpy as np

from . import captions as cap
from . import config
from .media import VideoWriter, iter_frames, probe

SIZE = (540, 960)
FPS = 30
DIR = config.DATA / "previews"
_lock = threading.Lock()

SAMPLE = [
    ("Regarde", 0.30), ("bien", 0.22), ("ça,", 0.40), ("c'est", 0.22), ("vraiment", 0.32), ("incroyable", 0.55),
    ("tu", 0.15), ("vas", 0.18), ("gagner", 0.38), ("du", 0.12), ("temps", 0.45), ("et", 0.15), ("de", 0.12),
    ("l'argent", 0.6),
]
KEYWORDS = ["incroyable", "argent"]


def _background() -> np.ndarray:
    """Une image d'un projet existant (plus parlant), sinon un dégradé."""
    W, H = SIZE
    try:
        jobs = sorted(config.JOBS.glob("*/job.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for jf in jobs:
            src = json.loads(jf.read_text(encoding="utf-8")).get("source")
            if not src or not Path(src).exists():
                continue
            m = probe(src)
            fh = H
            fw = int(m["width"] * fh / m["height"]) // 2 * 2
            fr = next(iter_frames(src, m["duration"] * 0.37, 0.1, 10, (fw, fh), (m["width"], m["height"])))
            x0 = max(0, (fw - W) // 2)
            img = fr[:, x0: x0 + W]
            if img.shape[1] == W:
                return (img.astype(np.float32) * 0.8).astype(np.uint8)
    except Exception:  # noqa: BLE001
        pass
    y = np.linspace(0, 1, H)[:, None, None]
    top, bot = np.array([60, 40, 110], np.float32), np.array([15, 20, 45], np.float32)
    return np.broadcast_to(top * (1 - y) + bot * y, (H, W, 3)).astype(np.uint8)


_BG: np.ndarray | None = None


def render_preview(style_dict: dict) -> Path:
    global _BG
    style = cap.CaptionStyle.from_dict(style_dict)
    key = hashlib.sha1(json.dumps(style.to_dict(), sort_keys=True).encode()).hexdigest()[:16]
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"{key}.mp4"
    if out.exists():
        return out
    with _lock:
        if _BG is None:
            _BG = _background()
        words, t = [], 0.25
        for w, d in SAMPLE:
            words.append({"w": w, "s": t, "e": t + d * 0.92})
            t += d
        total = t + 0.6
        chunks = cap.build_chunks(words, style, KEYWORDS, {})
        renderer = cap.CaptionRenderer(style, SIZE, chunks)
        hook = cap.render_hook("Le secret que personne ne dit", style, SIZE)
        tmp = DIR / f"{key}.tmp.mp4"
        writer = VideoWriter(tmp, SIZE, FPS)
        try:
            for i in range(int(total * FPS)):
                tt = i / FPS
                frame = _BG.copy()
                renderer.draw(frame, tt)
                if hook is not None:
                    cap.draw_hook(frame, hook, tt, 2.2, cap.hook_y(style))
                writer.write(frame)
        finally:
            writer.close()
        tmp.replace(out)
        # ménage : on garde les 30 derniers aperçus
        olds = sorted(DIR.glob("*.mp4"), key=lambda p: p.stat().st_mtime, reverse=True)[30:]
        for p in olds:
            p.unlink(missing_ok=True)
    return out


def font_sample(font_id: str) -> Path:
    """Petite image du nom de la police écrit avec elle-même (pour la liste de choix)."""
    DIR.mkdir(parents=True, exist_ok=True)
    out = DIR / f"font_{hashlib.sha1(font_id.encode()).hexdigest()[:10]}.png"
    if out.exists():
        return out
    from PIL import Image, ImageDraw
    path, var = cap.resolve_font(font_id)
    f = cap._font(path, 44, var)
    label = next((x["label"] for x in cap.available_fonts() if x["id"] == font_id), font_id)
    text = label.split(" (")[0].upper()
    l, t, r, b = f.getbbox(text, stroke_width=3)
    im = Image.new("RGBA", (int(r - l) + 16, int(b - t) + 16), (0, 0, 0, 0))
    ImageDraw.Draw(im).text((8 - l, 8 - t), text, font=f, fill=(255, 255, 255, 255), stroke_width=3, stroke_fill=(0, 0, 0, 255))
    im.save(out)
    return out
