"""Sous-titres dynamiques rendus image par image.

Chaque mot est un « sprite » (texte + contour + ombre portée, éventuellement halo) dessiné une seule fois avec Pillow,
puis animé à chaque image (échelle, saut, fondu, rotation) et incrusté avec OpenCV/numpy : rapide et fluide.

Animations (preset) :
- karaoke : la phrase entre en rebondissant, le mot prononcé se colore et grossit ;
- pop     : les mots apparaissent un par un au moment où ils sont dits, avec un effet ressort ;
- box     : un bloc de couleur glisse de mot en mot derrière le mot prononcé ;
- neon    : le mot prononcé s'allume avec un halo lumineux ;
- bounce  : la phrase arrive par le bas, le mot prononcé saute ;
- minimal : fondu discret, sans effet.
L'emoji lié au texte surgit au moment où son mot est prononcé, puis oscille doucement au-dessus de la phrase.
"""
from __future__ import annotations

import bisect
import math
import os
import re
from dataclasses import asdict, dataclass, fields
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from . import config
from . import emojis as emoji_lex

PRESETS = {
    "karaoke": "Karaoké : le mot prononcé se colore et grossit",
    "pop": "Mot à mot : chaque mot surgit quand il est dit",
    "box": "Bloc glissant : un fond coloré suit le mot prononcé",
    "neon": "Néon : le mot prononcé s'illumine",
    "bounce": "Rebond : la phrase arrive par le bas, le mot saute",
    "minimal": "Minimal : fondu discret",
}

# --------------------------------------------------------------------------- polices

FONT_DIRS = [
    config.ROOT / "fonts",  # dépose ici tes propres .ttf / .otf
    Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts",
    Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "Windows" / "Fonts",
    Path.home() / ".fonts", Path("/usr/share/fonts"), Path("/Library/Fonts"), Path.home() / "Library" / "Fonts",
]
# Sélection de polices « réseaux sociaux » : grasses, lisibles en petit, avec un vrai caractère.
FONT_CATALOG = [
    {"id": "poppins", "label": "Poppins Black", "files": ["Poppins-Black.ttf", "Poppins-ExtraBold.ttf"]},
    {"id": "montserrat", "label": "Montserrat Black", "files": ["Montserrat-Black.ttf", "Montserrat-ExtraBold.ttf"]},
    {"id": "gotham", "label": "Gotham Black", "files": ["Gotham Black.otf", "Gotham-Black.otf"]},
    {"id": "anton", "label": "Anton (condensée)", "files": ["Anton-Regular.ttf"]},
    {"id": "bebas", "label": "Bebas Neue", "files": ["BebasNeue-Regular.ttf"]},
    {"id": "komika", "label": "Komika Axis (BD)", "files": ["KOMIKAX.ttf", "KOMIKAX_.ttf"]},
    {"id": "segoe", "label": "Segoe UI Black", "files": ["seguibl.ttf"]},
    {"id": "bahnschrift", "label": "Bahnschrift condensée", "files": ["bahnschrift.ttf"], "variation": "Bold Condensed"},
    {"id": "impact", "label": "Impact (mème)", "files": ["impact.ttf"]},
    {"id": "arialblack", "label": "Arial Black", "files": ["ariblk.ttf"]},
]
DEFAULT_FONTS = ["poppins", "montserrat", "gotham", "segoe", "arialblack", "impact"]
EMOJI_CANDIDATES = ["seguiemj.ttf", "NotoColorEmoji.ttf", "Apple Color Emoji.ttc"]


def _find_file(names: list[str]) -> str | None:
    for n in names:
        if n and os.path.isfile(n):
            return n
        for d in FONT_DIRS:
            p = d / n
            if p.is_file():
                return str(p)
    return None


def available_fonts() -> list[dict]:
    """Polices utilisables : celles du catalogue présentes sur la machine + celles déposées dans fonts/."""
    out, seen = [], set()
    for f in FONT_CATALOG:
        p = _find_file(f["files"])
        if p:
            out.append({"id": f["id"], "label": f["label"], "path": p, "variation": f.get("variation")})
            seen.add(os.path.basename(p).lower())
    d = config.ROOT / "fonts"
    if d.is_dir():
        for p in sorted(d.iterdir()):
            if p.suffix.lower() in (".ttf", ".otf") and p.name.lower() not in seen:
                out.append({"id": "file:" + p.name, "label": p.stem.replace("-", " "), "path": str(p), "variation": None})
    return out


def resolve_font(name: str) -> tuple[str | None, str | None]:
    """(chemin, variation) pour un id du catalogue, un nom de fichier ou un chemin ; police par défaut sinon."""
    fonts = {f["id"]: f for f in available_fonts()}
    if name in fonts:
        return fonts[name]["path"], fonts[name]["variation"]
    if name:
        p = _find_file([name])
        if p:
            return p, None
    for fid in DEFAULT_FONTS:
        if fid in fonts:
            return fonts[fid]["path"], fonts[fid]["variation"]
    return _find_file(["arialbd.ttf", "DejaVuSans-Bold.ttf"]), None


@lru_cache(maxsize=64)
def _font(path: str | None, size: int, variation: str | None = None) -> ImageFont.FreeTypeFont:
    if not path:
        return ImageFont.load_default(size)
    f = ImageFont.truetype(path, size)
    if variation:
        try:
            f.set_variation_by_name(variation)
        except Exception:  # noqa: BLE001 — police non variable
            pass
    return f


# --------------------------------------------------------------------------- style


@dataclass
class CaptionStyle:
    preset: str = "karaoke"  # voir PRESETS
    font: str = ""  # id du catalogue (poppins, montserrat…), nom de fichier ou chemin ; vide = automatique
    font_size: int = 88
    text_color: str = "#FFFFFF"
    highlight_color: str = "#FFE600"
    keyword_color: str = "#2BE07A"
    box_color: str = "#7C3AED"
    stroke_color: str = "#000000"
    stroke_width: int = 7
    shadow: bool = True
    position: float = 0.70  # centre vertical de la zone des sous-titres (fraction de la hauteur)
    zone_width: float = 0.86  # largeur de la zone des sous-titres (fraction de la largeur)
    uppercase: bool = True
    max_words: int = 3
    emojis: bool = True
    hook_overlay: bool = True
    hook_bg: str = "#FFFFFF"
    hook_color: str = "#111111"
    enabled: bool = True

    @classmethod
    def from_dict(cls, d: dict | None) -> "CaptionStyle":
        names = {f.name for f in fields(cls)}
        st = cls(**{k: v for k, v in (d or {}).items() if k in names})
        # valeurs aberrantes (formulaire enregistré à moitié chargé…) → valeurs par défaut
        if st.preset not in PRESETS:
            st.preset = "karaoke"
        try:
            st.max_words = int(st.max_words)
        except (TypeError, ValueError):
            st.max_words = 0
        if not 1 <= st.max_words <= 8:
            st.max_words = 3
        try:
            st.font_size = int(st.font_size)
        except (TypeError, ValueError):
            st.font_size = 0
        if not 30 <= st.font_size <= 200:
            st.font_size = 88
        try:
            st.position = float(st.position)
        except (TypeError, ValueError):
            st.position = 0.0
        if not 0.1 <= st.position <= 0.95:
            st.position = 0.70
        try:
            st.zone_width = float(st.zone_width)
        except (TypeError, ValueError):
            st.zone_width = 0.0
        if not 0.3 <= st.zone_width <= 0.98:
            st.zone_width = 0.86
        return st

    def to_dict(self) -> dict:
        return asdict(self)


def _hex(c: str) -> tuple[int, int, int]:
    c = (c or "#FFFFFF").lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    return tuple(int(c[i: i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def _norm(w: str) -> str:
    """Mot normalisé, sans ponctuation ni élision (« l'argent » → « argent », « qu'il » → « il »)."""
    w = re.sub(r"[^\w'’-]", "", w.lower()).replace("’", "'")
    return re.sub(r"^(?:l|d|j|m|n|s|t|c|qu|jusqu|lorsqu|puisqu)'", "", w)


# --------------------------------------------------------------------------- découpage


def build_chunks(words: list[dict], style: CaptionStyle, keywords: list[str], emojis: dict[str, str]) -> list[dict]:
    """Regroupe les mots en courtes phrases affichées ensemble (max_words, coupure sur pause/ponctuation),
    et choisit pour chaque phrase un emoji en rapport avec ce qui est dit."""
    kw = {_norm(part) for phrase in keywords for part in phrase.split()}
    emo = {_norm(k): v for k, v in (emojis or {}).items()}
    chunks, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        brk = (
            len(cur) >= style.max_words
            or nxt is None
            or nxt["s"] - w["e"] > 0.45
            or re.search(r"[.!?,;:…]$", w["w"])
        )
        if brk:
            chunks.append(cur)
            cur = []
    out, last_emoji, since_emoji = [], None, 9
    for i, ch in enumerate(chunks):
        end = ch[-1]["e"] + 0.3
        if i + 1 < len(chunks):
            nxt_s = chunks[i + 1][0]["s"]
            # petit blanc : on garde le texte jusqu'au chunk suivant pour éviter le clignotement
            end = nxt_s if nxt_s - ch[-1]["e"] < 0.6 else min(end, nxt_s)
        items = []
        for w in ch:
            txt = w["w"].strip()
            n = _norm(txt)
            items.append({"w": txt, "s": w["s"], "e": w["e"], "kw": n in kw, "emoji": None})
        if style.emojis:
            # priorité : emoji choisi par l'IA, puis dictionnaire sur les mots-clés, puis sur les autres mots
            cands = [(0, j, emo[_norm(it["w"])]) for j, it in enumerate(items) if _norm(it["w"]) in emo]
            cands += [(1 if it["kw"] else 2, j, e) for j, it in enumerate(items)
                      if (e := emoji_lex.lookup(_norm(it["w"]), it["kw"]))]
            cands = [c for c in sorted(cands) if c[2] != last_emoji]
            # pas d'emoji collé à chaque phrase : un mot ordinaire n'en reçoit que si la phrase précédente n'en avait pas
            if cands and (cands[0][0] < 2 or since_emoji >= 1):
                _, j, e = cands[0]
                items[j]["emoji"] = e
                last_emoji, since_emoji = e, 0
            else:
                since_emoji += 1
        out.append({"s": ch[0]["s"], "e": end, "words": items})
    return out


def retime_translated(chunks: list[dict], translations: list[str]) -> list[dict]:
    """Remplace le texte des chunks par la traduction, en répartissant les mots sur la durée du chunk."""
    out = []
    for ch, text in zip(chunks, translations):
        toks = text.split() or [""]
        s, e = ch["s"], ch["words"][-1]["e"]
        step = (e - s) / len(toks)
        emoji = next((w["emoji"] for w in ch["words"] if w["emoji"]), None)
        any_kw = any(w["kw"] for w in ch["words"])
        words = [
            {"w": t, "s": s + i * step, "e": s + (i + 1) * step, "kw": any_kw and i == 0, "emoji": emoji if i == 0 else None}
            for i, t in enumerate(toks)
        ]
        out.append({"s": ch["s"], "e": ch["e"], "words": words})
    return out


# --------------------------------------------------------------------------- sprites & incrustation


def _ease_out_back(x: float, k: float = 1.9) -> float:
    x = min(1.0, max(0.0, x)) - 1
    return 1 + (k + 1) * x ** 3 + k * x ** 2


def _ease_out(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


@dataclass
class Sprite:
    img: np.ndarray  # RGBA prémultiplié (uint8)
    ox: float  # point d'ancrage (centre du texte) dans l'image
    oy: float


def _to_sprite(im: Image.Image, ox: float, oy: float) -> Sprite:
    a = np.asarray(im).astype(np.uint16)
    rgb = (a[..., :3] * a[..., 3:4] + 127) // 255
    return Sprite(np.dstack([rgb, a[..., 3:4]]).astype(np.uint8), ox, oy)


def _transform(sp: Sprite, scale: float = 1.0, angle: float = 0.0) -> Sprite:
    if abs(scale - 1) < 1e-3 and abs(angle) < 0.05:
        return sp
    h, w = sp.img.shape[:2]
    if abs(angle) < 0.05:
        nw, nh = max(1, int(round(w * scale))), max(1, int(round(h * scale)))
        img = cv2.resize(sp.img, (nw, nh), interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        return Sprite(img, sp.ox * nw / w, sp.oy * nh / h)
    m = cv2.getRotationMatrix2D((sp.ox, sp.oy), angle, scale)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    nw, nh = int(h * sin + w * cos) + 2, int(h * cos + w * sin) + 2
    m[0, 2] += nw / 2 - sp.ox
    m[1, 2] += nh / 2 - sp.oy
    img = cv2.warpAffine(sp.img, m, (nw, nh), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    return Sprite(img, nw / 2, nh / 2)


def blit(frame: np.ndarray, sp: Sprite, x: float, y: float, alpha: float = 1.0) -> None:
    """Incruste le sprite (prémultiplié) dans `frame` (RGB, modifiée sur place), ancre placée en (x, y)."""
    if alpha <= 0.01:
        return
    H, W = frame.shape[:2]
    h, w = sp.img.shape[:2]
    x0, y0 = int(round(x - sp.ox)), int(round(y - sp.oy))
    fx0, fy0, fx1, fy1 = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
    if fx1 <= fx0 or fy1 <= fy0:
        return
    src = sp.img[fy0 - y0: fy1 - y0, fx0 - x0: fx1 - x0].astype(np.uint16)
    if alpha < 0.999:
        src = (src * int(alpha * 256)) >> 8
    region = frame[fy0:fy1, fx0:fx1]
    inv = 255 - src[..., 3:4]
    region[:] = np.minimum(255, (region.astype(np.uint16) * inv + 127) // 255 + src[..., :3]).astype(np.uint8)


class CaptionRenderer:
    SS = 1.3  # sur-échantillonnage des sprites (les mots qui grossissent restent nets)

    def __init__(self, style: CaptionStyle, out_size: tuple[int, int], chunks: list[dict]):
        self.style = style
        self.W, self.H = out_size
        k = self.W / 1080
        self.k = k
        self.font_path, self.font_var = resolve_font(style.font)
        self.emoji_path = _find_file(EMOJI_CANDIDATES)
        self.size = max(16, int(style.font_size * k))
        self.stroke = max(0, int(style.stroke_width * k))
        self.chunks = chunks
        self.starts = [c["s"] for c in chunks]
        self._sprites: dict = {}
        self._layouts: dict = {}

    # ---------------------------------------------------------------- sprites
    def _font(self, mul: float = 1.0) -> ImageFont.FreeTypeFont:
        return _font(self.font_path, max(8, int(self.size * mul * self.SS)), self.font_var)

    def _text_sprite(self, text: str, color: str, glow: str | None = None) -> Sprite:
        key = ("t", text, color, glow)
        if key in self._sprites:
            return self._sprites[key]
        st = self.style
        font = self._font()
        stroke = int(self.stroke * self.SS)
        l, t, r, b = font.getbbox(text, anchor="mm", stroke_width=stroke)
        blur = int(self.size * self.SS * (0.22 if glow else 0.07)) + 1
        pad = blur * 3 + int(self.size * self.SS * 0.08)
        w, h = int(r - l) + 2 * pad, int(b - t) + 2 * pad
        ox, oy = pad - l, pad - t
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        if glow:
            g = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            ImageDraw.Draw(g).text((ox, oy), text, font=font, anchor="mm", fill=_hex(glow) + (255,),
                                   stroke_width=stroke + int(self.size * self.SS * 0.06), stroke_fill=_hex(glow) + (255,))
            g = g.filter(ImageFilter.GaussianBlur(blur))
            im = Image.alpha_composite(im, g)
            im = Image.alpha_composite(im, g)  # halo plus intense
        elif st.shadow:
            sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
            off = int(self.size * self.SS * 0.06)
            ImageDraw.Draw(sh).text((ox, oy + off), text, font=font, anchor="mm", fill=(0, 0, 0, 170),
                                    stroke_width=stroke, stroke_fill=(0, 0, 0, 170))
            im = Image.alpha_composite(im, sh.filter(ImageFilter.GaussianBlur(blur)))
        d = ImageDraw.Draw(im)
        d.text((ox, oy), text, font=font, anchor="mm", fill=_hex(color) + (255,),
               stroke_width=stroke, stroke_fill=_hex(st.stroke_color) + (255,))
        sp = _to_sprite(im, ox, oy)
        self._sprites[key] = sp
        return sp

    def _emoji_sprite(self, e: str) -> Sprite | None:
        key = ("e", e)
        if key in self._sprites:
            return self._sprites[key]
        sp = None
        if self.emoji_path:
            try:
                noto = self.emoji_path.lower().endswith("notocoloremoji.ttf")
                px = 109 if noto else int(self.size * 1.7 * self.SS)
                f = _font(self.emoji_path, px)
                l, t, r, b = f.getbbox(e, anchor="mm")
                pad = 8
                im = Image.new("RGBA", (int(r - l) + 2 * pad, int(b - t) + 2 * pad), (0, 0, 0, 0))
                ImageDraw.Draw(im).text((pad - l, pad - t), e, font=f, anchor="mm", embedded_color=True)
                if noto:
                    target = int(self.size * 1.7 * self.SS)
                    im = im.resize((int(im.width * target / px), int(im.height * target / px)), Image.LANCZOS)
                sp = _to_sprite(im, im.width / 2, im.height / 2)
            except Exception:  # noqa: BLE001 — police emoji non supportée : pas d'emoji
                sp = None
        self._sprites[key] = sp
        return sp

    def _pill(self, w: float, h: float) -> Sprite:
        key = ("p", int(w) // 4, int(h) // 4)
        if key not in self._sprites:
            w4, h4 = max(8, int(w) // 4 * 4), max(8, int(h) // 4 * 4)
            im = Image.new("RGBA", (w4, h4), (0, 0, 0, 0))
            ImageDraw.Draw(im).rounded_rectangle((0, 0, w4 - 1, h4 - 1), radius=int(h4 * 0.28),
                                                 fill=_hex(self.style.box_color) + (255,))
            self._sprites[key] = _to_sprite(im, w4 / 2, h4 / 2)
        return self._sprites[key]

    # ---------------------------------------------------------------- mise en page d'une phrase
    def _layout(self, ci: int) -> dict:
        if ci in self._layouts:
            return self._layouts[ci]
        st = self.style
        ch = self.chunks[ci]
        font = self._font()
        texts = [(w["w"].upper() if st.uppercase else w["w"]) for w in ch["words"]]
        mul = [1.08 if w["kw"] else 1.0 for w in ch["words"]]  # mots-clés un peu plus gros
        widths = [font.getlength(t) / self.SS * m for t, m in zip(texts, mul)]
        space = font.getlength(" ") / self.SS * 1.25
        maxw = self.W * self.style.zone_width
        lines, line, lw = [], [], 0.0
        for i, wd in enumerate(widths):
            if line and lw + space + wd > maxw:
                lines.append(line)
                line, lw = [], 0.0
            line.append(i)
            lw += (space if len(line) > 1 else 0) + wd
        if line:
            lines.append(line)
        fit = min(1.0, maxw / max(sum(widths[i] for i in ln) + space * (len(ln) - 1) for ln in lines))
        asc, desc = font.getmetrics()
        lh = (asc + desc) / self.SS * 0.98
        lay = {"texts": texts, "mul": mul, "fit": fit, "lines": lines, "space": space,
               "widths": [w / m for w, m in zip(widths, mul)], "lh": lh, "block_h": lh * len(lines) * fit}
        self._layouts[ci] = lay
        return lay

    @staticmethod
    def _place(lay: dict, scales: list[float]) -> list[tuple[float, float]]:
        """Position (relative au centre du bloc) de chaque mot, en écartant les voisins d'un mot qui grossit."""
        pos = [(0.0, 0.0)] * len(scales)
        n = len(lay["lines"])
        for li, ln in enumerate(lay["lines"]):
            ws = [lay["widths"][i] * scales[i] for i in ln]
            sp = lay["space"] * lay["fit"]
            x = -(sum(ws) + sp * (len(ln) - 1)) / 2
            cy = (li - (n - 1) / 2) * lay["lh"] * lay["fit"]
            for i, wd in zip(ln, ws):
                pos[i] = (x + wd / 2, cy)
                x += wd + sp
        return pos

    # ---------------------------------------------------------------- rendu d'une image
    def draw(self, frame: np.ndarray, t: float) -> None:
        st = self.style
        if not st.enabled or not self.chunks:
            return
        ci = bisect.bisect_right(self.starts, t) - 1
        if ci < 0:
            return
        ch = self.chunks[ci]
        if t > ch["e"]:
            return
        lay = self._layout(ci)
        words = ch["words"]
        active = 0
        for i, w in enumerate(words):
            if t >= w["s"]:
                active = i
        age = t - ch["s"]
        preset = st.preset
        k = self.k

        # --- entrée / sortie de la phrase
        alpha, cscale, cdy = 1.0, 1.0, 0.0
        if preset == "minimal":
            alpha = _ease_out(age / 0.15)
        elif preset == "bounce":
            p = _ease_out_back(age / 0.32, 2.2)
            cdy = (1 - p) * 70 * k
            alpha = _ease_out(age / 0.12)
        elif preset != "pop":
            cscale = 0.55 + 0.45 * _ease_out_back(age / 0.24, 2.4)
        gap_after = (self.starts[ci + 1] - ch["e"]) if ci + 1 < len(self.chunks) else 1.0
        if gap_after > 0.04:  # vraie pause après la phrase : petite sortie en fondu
            alpha *= min(1.0, max(0.0, (ch["e"] - t) / 0.1))
        if alpha <= 0.01:
            return

        # la zone reste entièrement à l'écran (emoji compris), même placée tout en haut ou tout en bas
        half = lay["block_h"] / 2
        top_room = half + (self.size * 1.9 if any(w.get("emoji") for w in words) else 0) + self.H * 0.03
        cy = min(max(self.H * st.position, top_room), self.H - half - self.H * 0.04)
        cx0, cy0 = self.W / 2, cy + cdy
        inv = 1.0 / self.SS

        # --- échelle / décalage / opacité de chaque mot
        n = len(words)
        scales, place_scales, dys, alphas = [1.0] * n, [1.0] * n, [0.0] * n, [alpha] * n
        for i, w in enumerate(words):
            dt = t - w["s"]
            is_act = i == active
            s = lay["mul"][i] * lay["fit"]
            base = s
            if preset == "pop":
                if dt < -0.02:
                    alphas[i] = 0.0  # pas encore prononcé
                s *= 0.35 + 0.65 * _ease_out_back(dt / 0.18, 2.6)
                alphas[i] *= _ease_out(dt / 0.08)
                if is_act:
                    s *= 1.0 + 0.10 * _ease_out(dt / 0.1)
            elif is_act and preset in ("karaoke", "neon"):
                s *= 1.0 + 0.14 * _ease_out_back(dt / 0.16, 2.0)
            elif is_act and preset == "bounce":
                s *= 1.08
                dys[i] = -22 * k * math.sin(math.pi * min(1.0, max(0.0, dt) / 0.28))
            elif is_act and preset == "box":
                s *= 1.0 + 0.06 * math.sin(math.pi * min(1.0, max(0.0, dt) / 0.2))
            scales[i] = s
            place_scales[i] = max(base, s)  # un mot qui grossit pousse ses voisins (jamais l'inverse)
        pos = self._place(lay, place_scales)

        # --- bloc glissant (preset box), dessiné sous les mots
        if preset == "box":
            def rect(i):
                return pos[i][0], pos[i][1], lay["widths"][i] * scales[i]
            dt = t - words[active]["s"]
            x, y, wd = rect(active)
            if active > 0 and dt < 0.12:
                px, py, pw = rect(active - 1)
                a = _ease_out(dt / 0.12)
                x, y, wd = px + (x - px) * a, py + (y - py) * a, pw + (wd - pw) * a
            pad_x, pill_h = self.size * 0.2, lay["lh"] * lay["fit"] * 0.9
            pop = 1 + 0.06 * math.sin(math.pi * min(1.0, max(0.0, dt) / 0.2))
            pill = _transform(self._pill((wd + pad_x * 2) * cscale, pill_h * cscale * pop), 1.0, -2.0)
            blit(frame, pill, cx0 + x * cscale, cy0 + y * cscale, alpha)

        # --- mots
        for i, w in enumerate(words):
            if alphas[i] <= 0.01:
                continue
            is_act = i == active
            color = st.keyword_color if w["kw"] else st.text_color
            glow = None
            if is_act and preset in ("karaoke", "pop", "bounce", "neon"):
                color = st.highlight_color
            if is_act and preset == "neon":
                glow = st.highlight_color
            if is_act and preset == "box":
                color = st.text_color
            sp = _transform(self._text_sprite(lay["texts"][i], color, glow), round(scales[i] * cscale * inv, 3))
            x, y = pos[i]
            blit(frame, sp, cx0 + x * cscale, cy0 + y * cscale + dys[i], alphas[i])

        # --- emoji : surgit quand son mot est prononcé, puis oscille
        ei = next((i for i, w in enumerate(words) if w.get("emoji")), None)
        if ei is not None:
            te = words[ei]["s"] if preset != "minimal" else ch["s"]
            dt = t - te
            if dt >= -0.02:
                sp = self._emoji_sprite(words[ei]["emoji"])
                if sp is not None:
                    pop = _ease_out_back(dt / 0.32, 3.0)
                    ang = 14 * math.exp(-4 * dt) * math.sin(dt * 18) + 5 * math.sin(dt * 3.2)
                    bob = 7 * k * math.sin(dt * 4.0)
                    esp = _transform(sp, max(0.05, pop) * inv, ang)
                    ey = cy0 - lay["block_h"] * cscale / 2 - self.size * 1.05 + bob
                    blit(frame, esp, cx0, ey, alpha * _ease_out(dt / 0.1))


# --------------------------------------------------------------------------- bandeau d'accroche


def render_hook(text: str, style: CaptionStyle, out_size: tuple[int, int]) -> Sprite | None:
    """Bandeau d'accroche affiché en haut de l'écran pendant les premières secondes."""
    if not text or not style.hook_overlay:
        return None
    W, _ = out_size
    k = W / 1080
    path, var = resolve_font(style.font)
    font = _font(path, int(64 * k), var)
    maxw = W * 0.78
    words, lines, cur = text.split(), [], ""
    for w in words:
        test = (cur + " " + w).strip()
        if font.getlength(test) > maxw and cur:
            lines.append(cur)
            cur = w
        else:
            cur = test
    if cur:
        lines.append(cur)
    asc, desc = font.getmetrics()
    lh = int((asc + desc) * 1.12)
    padx, pady = int(38 * k), int(24 * k)
    bw = int(max(font.getlength(l) for l in lines) + padx * 2)
    bh = lh * len(lines) + pady * 2
    sh = int(18 * k)
    img = Image.new("RGBA", (bw + sh * 4, bh + sh * 4), (0, 0, 0, 0))
    shadow = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((sh * 2, sh * 2 + sh // 2, sh * 2 + bw, sh * 2 + bh + sh // 2),
                                             radius=int(28 * k), fill=(0, 0, 0, 120))
    img = Image.alpha_composite(img, shadow.filter(ImageFilter.GaussianBlur(sh * 0.7)))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((sh * 2, sh * 2, sh * 2 + bw, sh * 2 + bh), radius=int(28 * k), fill=_hex(style.hook_bg) + (250,))
    for i, l in enumerate(lines):
        d.text((sh * 2 + bw / 2, sh * 2 + pady + lh * i + lh / 2), l, font=font, anchor="mm",
               fill=_hex(style.hook_color) + (255,))
    return _to_sprite(img, img.width / 2, img.height / 2)


def hook_y(style: CaptionStyle) -> float:
    """Hauteur du bandeau d'accroche : en haut, sauf si les sous-titres y sont déjà (il passe alors en bas)."""
    return 0.84 if style.position < 0.38 else 0.13


def draw_hook(frame: np.ndarray, hook: Sprite, t: float, duration: float, y: float = 0.13) -> None:
    """Bandeau : arrive avec un rebond légèrement incliné, se redresse, puis disparaît en rétrécissant."""
    if t >= duration:
        return
    H, W = frame.shape[:2]
    p_in = _ease_out_back(t / 0.35, 2.2)
    p_out = _ease_out((duration - t) / 0.25)
    scale = max(0.05, p_in * (0.85 + 0.15 * p_out))
    angle = -3.0 * (1 - _ease_out(t / 0.5)) + 1.0
    blit(frame, _transform(hook, scale, angle), W / 2, H * y, min(1.0, p_out * 1.2))


def composite(frame: np.ndarray, rgba: np.ndarray, y: int, opacity: float = 1.0) -> None:
    """Superpose une image RGBA pleine largeur sur `frame` (RGB, modifiée sur place)."""
    H = frame.shape[0]
    h = rgba.shape[0]
    y0, y1 = max(0, y), min(H, y + h)
    if y1 <= y0:
        return
    ov = rgba[y0 - y: y1 - y]
    a = ov[..., 3:4].astype(np.float32) * (opacity / 255.0)
    region = frame[y0:y1]
    region[:] = (ov[..., :3] * a + region * (1.0 - a)).astype(np.uint8)


def to_srt(chunks: list[dict], time_map) -> str:
    """Exporte les chunks en SRT ; time_map convertit un temps source en temps de sortie (ou None)."""
    def fmt(t: float) -> str:
        ms = int(round(t * 1000))
        h, ms = divmod(ms, 3600000)
        m, ms = divmod(ms, 60000)
        s, ms = divmod(ms, 1000)
        return f"{h:02}:{m:02}:{s:02},{ms:03}"

    out, n = [], 1
    for ch in chunks:
        a, b = time_map(ch["s"]), time_map(ch["e"])
        if a is None or b is None or b <= a:
            continue
        out.append(f"{n}\n{fmt(a)} --> {fmt(b)}\n{' '.join(w['w'] for w in ch['words'])}\n")
        n += 1
    return "\n".join(out)
