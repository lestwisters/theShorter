"""AI Reframe : passage du 16:9 au 9:16, plan par plan.

1. Découpage en plans : détection des coupes image par image (histogrammes couleur sur vignettes).
   Le cadrage repart de zéro à chaque plan, il ne « traîne » jamais d'un plan à l'autre.
2. Analyse (~6 i/s) de chaque plan :
   - visages (YuNet si models/face_detection_yunet_2023mar.onnx existe, sinon Haar face + profil),
     retenus seulement s'ils sont stables sur plusieurs images et de couleur de peau plausible ;
     le locuteur est repéré au mouvement de la bouche ;
   - sinon, sujet visuel : carte de saillance (résidu spectral) + mouvement, projetée sur l'axe horizontal.
3. Décision par plan :
   - visages fiables → recadrage serré qui suit la personne qui parle (coupe nette au changement) ;
   - sujet compact (la fenêtre 9:16 capte l'essentiel de l'intérêt visuel) → recadrage serré sur le sujet ;
   - action étalée (vue d'ensemble, interface, plusieurs pôles) → plan entier sur fond flou.
"""
from __future__ import annotations

import bisect
from dataclasses import dataclass, field, asdict

import cv2
import numpy as np

from . import config
from .media import iter_frames

SAMPLE_FPS = 6.0
DETECT_W = 640
CUT_W = 160
PROFILE_BINS = 160
MIN_SHOT = 0.4  # s : plus court = flash / fondu, fusionné avec le plan précédent
FILL_COVERAGE = 0.5  # part de l'intérêt visuel que la fenêtre 9:16 doit contenir pour recadrer serré
NO_SUBJECT_PEAK = 1.6  # en dessous, aucune zone ne ressort vraiment : plan entier centré sur fond flou


# --------------------------------------------------------------------------- détection de visages


class FaceDetector:
    def __init__(self, size: tuple[int, int]):
        self.kind = "haar"
        if config.YUNET_MODEL.exists() and hasattr(cv2, "FaceDetectorYN"):
            self.det = cv2.FaceDetectorYN.create(str(config.YUNET_MODEL), "", size, 0.8, 0.3, 50)
            self.kind = "yunet"
        else:
            base = cv2.data.haarcascades
            self.front = cv2.CascadeClassifier(base + "haarcascade_frontalface_default.xml")
            self.profile = cv2.CascadeClassifier(base + "haarcascade_profileface.xml")

    def detect(self, rgb: np.ndarray) -> list[tuple[int, int, int, int]]:
        if self.kind == "yunet":
            _, faces = self.det.detect(cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR))
            return [] if faces is None else [tuple(int(v) for v in f[:4]) for f in faces]
        gray = cv2.equalizeHist(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY))
        h, w = gray.shape
        ms = (h // 12, h // 12)
        boxes = [tuple(int(v) for v in f) for f in self.front.detectMultiScale(gray, 1.1, 7, minSize=ms)]
        for flipped in (False, True):
            g = cv2.flip(gray, 1) if flipped else gray
            for x, y, bw, bh in self.profile.detectMultiScale(g, 1.1, 7, minSize=ms):
                x = w - x - bw if flipped else x
                if all(_iou((x, y, bw, bh), b) < 0.3 for b in boxes):
                    boxes.append((int(x), int(y), int(bw), int(bh)))
        return boxes


def detector_kind() -> str:
    return "yunet" if config.YUNET_MODEL.exists() else "haar"


def _iou(a, b) -> float:
    ax, ay, aw, ah = a
    bx, by, bw, bh = b
    ix = max(0, min(ax + aw, bx + bw) - max(ax, bx))
    iy = max(0, min(ay + ah, by + bh) - max(ay, by))
    inter = ix * iy
    return inter / float(aw * ah + bw * bh - inter + 1e-6)


def _skin_ratio(rgb: np.ndarray, box) -> float:
    x, y, w, h = box
    patch = rgb[max(0, y + h // 5): y + h * 4 // 5, max(0, x + w // 5): x + w * 4 // 5]
    if patch.size == 0:
        return 0.0
    ycc = cv2.cvtColor(patch, cv2.COLOR_RGB2YCrCb)
    cr, cb = ycc[..., 1], ycc[..., 2]
    mask = (cr > 133) & (cr < 180) & (cb > 77) & (cb < 135)
    return float(mask.mean())


def _mouth_patch(gray: np.ndarray, box) -> np.ndarray | None:
    x, y, w, h = box
    patch = gray[max(0, y + int(h * 0.6)): y + h, max(0, x + int(w * 0.2)): x + int(w * 0.8)]
    if patch.size < 16:
        return None
    return cv2.resize(patch, (32, 16)).astype(np.float32)


# --------------------------------------------------------------------------- saillance


def _saliency(gray_small: np.ndarray) -> np.ndarray:
    """Résidu spectral (Hou & Zhang 2007) : met en évidence ce qui se détache du fond."""
    f = np.fft.fft2(gray_small.astype(np.float32))
    log_amp = np.log(np.abs(f) + 1e-6)
    residual = log_amp - cv2.blur(log_amp, (3, 3))
    sal = np.abs(np.fft.ifft2(np.exp(residual + 1j * np.angle(f)))) ** 2
    sal = cv2.GaussianBlur(sal.astype(np.float32), (0, 0), 2.5)
    return sal / (sal.max() + 1e-6)


def _interest_map(rgb_small: np.ndarray, gray_small: np.ndarray) -> np.ndarray:
    """Intérêt visuel : contraste de couleur (Achanta 2009, détache les objets du décor)
    + résidu spectral (détails), mis au carré pour faire ressortir les pics plutôt que les textures diffuses."""
    lab = cv2.cvtColor(rgb_small, cv2.COLOR_RGB2LAB).astype(np.float32)
    blur = cv2.GaussianBlur(lab, (0, 0), 1.5)
    # « a priori de bord » : les couleurs qui touchent les bords de l'image sont le décor ;
    # le sujet est ce qui s'en distingue (et non ce qui s'écarte de la couleur moyenne)
    b = 3
    borders = [lab[:b].reshape(-1, 3), lab[-b:].reshape(-1, 3), lab[:, :b].reshape(-1, 3), lab[:, -b:].reshape(-1, 3)]
    bg = [np.median(x, axis=0) for x in borders]
    ft = np.min([np.linalg.norm(blur - c, axis=2) for c in bg], axis=0)
    ft /= ft.max() + 1e-6
    sal = 0.65 * ft + 0.35 * _saliency(gray_small)
    sal = sal * sal
    # bas de l'image (sous-titres incrustés, timelines de logiciels) et tout en haut (barres d'outils) :
    # rarement le sujet, on les atténue
    h = sal.shape[0]
    rows = np.ones(h, np.float32)
    rows[int(h * 0.80):] = 0.25
    rows[: int(h * 0.06)] = 0.4
    return sal * rows[:, None]


def _straight_lines(gray: np.ndarray) -> int:
    """Nombre de longs segments parfaitement horizontaux/verticaux : élevé pour une interface, une page web,
    un logiciel ou une incrustation (fenêtres, panneaux) ; faible pour une scène filmée ou un jeu en 3D."""
    edges = cv2.Canny(gray, 80, 160)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180, 60, minLineLength=gray.shape[1] // 10, maxLineGap=3)
    if lines is None:
        return 0
    return int(sum(1 for x0, y0, x1, y1 in lines[:, 0] if abs(x0 - x1) < 2 or abs(y0 - y1) < 2))


def _profile(arr2d: np.ndarray, bins: int) -> np.ndarray:
    col = arr2d.sum(axis=0)
    return cv2.resize(col.reshape(1, -1).astype(np.float32), (bins, 1), interpolation=cv2.INTER_AREA)[0]


def _best_window(profile: np.ndarray, win: int) -> tuple[int, float]:
    """Position (centre, en bins) de la fenêtre qui capte le plus d'intérêt, et part capturée."""
    total = float(profile.sum()) + 1e-6
    win = max(1, min(win, len(profile)))
    cs = np.concatenate([[0.0], np.cumsum(profile)])
    sums = cs[win:] - cs[:-win]
    i = int(np.argmax(sums))
    return i + win // 2, float(sums[i] / total)


# --------------------------------------------------------------------------- structures


@dataclass
class Shot:
    start: float
    end: float
    mode: str = "fill"  # fill (9:16 plein écran) | zoom (fenêtre 3:4, 1:1 ou 4:3 sur fond flou) | fit (image entière)
    reason: str = ""
    times: list[float] = field(default_factory=list)
    xs: list[float] = field(default_factory=list)  # centre horizontal du cadre, en pixels source
    win: float = 0.0  # largeur de la fenêtre en pixels source (mode zoom)


@dataclass
class CropPath:
    shots: list[Shot] = field(default_factory=list)
    faces_found: bool = False
    jump: float = 1e9  # au-delà, changement de locuteur : coupe nette (pas d'interpolation)

    def _shot(self, t: float) -> Shot | None:
        if not self.shots:
            return None
        i = bisect.bisect_right([s.start for s in self.shots], t) - 1
        return self.shots[max(0, i)]

    def mode_at(self, t: float) -> str:
        s = self._shot(t)
        return s.mode if s else "fit"

    def win_at(self, t: float) -> float:
        s = self._shot(t)
        return s.win if s else 0.0

    def at(self, t: float, default: float) -> float:
        s = self._shot(t)
        if not s or not s.times:
            return default
        i = bisect.bisect_right(s.times, t)
        if i <= 0:
            return s.xs[0]
        if i >= len(s.times):
            return s.xs[-1]
        x0, x1 = s.xs[i - 1], s.xs[i]
        if abs(x1 - x0) > self.jump:
            return x0
        a = (t - s.times[i - 1]) / max(s.times[i] - s.times[i - 1], 1e-6)
        return x0 + (x1 - x0) * a

    def summary(self) -> str:
        modes = {s.mode for s in self.shots}
        return "mixte" if len(modes) > 1 else (modes.pop() if modes else "fit")

    def to_dict(self) -> dict:
        return {"shots": [asdict(s) for s in self.shots], "faces_found": self.faces_found, "jump": self.jump}


# --------------------------------------------------------------------------- 1. découpage en plans


def detect_shots(video, meta: dict, start: float, end: float) -> list[float]:
    """Retourne les instants de début de plan (le premier est `start`)."""
    W, H = meta["width"], meta["height"]
    cw, ch = CUT_W, max(2, int(H * CUT_W / W) // 2 * 2)
    fps = min(30.0, meta["fps"])
    cuts = [start]
    prev_hist, prev_gray = None, None
    for i, fr in enumerate(iter_frames(video, start, end - start, fps, (cw, ch), (W, H))):
        t = start + i / fps
        hsv = cv2.cvtColor(fr, cv2.COLOR_RGB2HSV)
        hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 6], [0, 180, 0, 256, 0, 256])
        cv2.normalize(hist, hist, 1.0, 0.0, cv2.NORM_L1)
        gray = cv2.cvtColor(fr, cv2.COLOR_RGB2GRAY).astype(np.float32)
        if prev_hist is not None:
            hd = cv2.compareHist(prev_hist, hist, cv2.HISTCMP_BHATTACHARYYA)
            gd = float(np.mean(np.abs(gray - prev_gray)))
            if (hd > 0.38 or (hd > 0.22 and gd > 30) or gd > 55) and t - cuts[-1] >= MIN_SHOT:
                cuts.append(t)
        prev_hist, prev_gray = hist, gray
    return cuts


# --------------------------------------------------------------------------- 2. analyse + 3. décision


@dataclass
class _Track:
    box: tuple
    last_i: int
    hits: int = 1
    skin: float = 0.0
    activity: float = 0.0
    mouth: np.ndarray | None = None


def analyze(video, meta: dict, pieces: list[tuple[float, float]], crop_w_src: float, layout: str = "auto") -> CropPath:
    W, H = meta["width"], meta["height"]
    scale = min(1.0, DETECT_W / W)
    dw, dh = int(W * scale) // 2 * 2, int(H * scale) // 2 * 2
    det = FaceDetector((dw, dh))
    crop_w = crop_w_src * scale
    win_bins = int(round(PROFILE_BINS * crop_w_src / W))
    sx, sy = 128, max(16, int(128 * H / W))  # taille pour la saillance
    # légère préférence pour le centre (là où se trouve généralement le sujet)
    prior = (0.8 + 0.2 * np.cos(np.linspace(-np.pi / 2, np.pi / 2, PROFILE_BINS))).astype(np.float32)

    path = CropPath(jump=crop_w_src * 0.3)
    if crop_w_src >= W * 0.98:  # source déjà verticale : rien à recadrer
        path.shots = [Shot(s, e, "fill", "source verticale", [s], [W / 2]) for s, e in pieces]
        return path

    for p_start, p_end in pieces:
        bounds = detect_shots(video, meta, p_start, p_end)
        shot_ends = bounds[1:] + [p_end]
        samples: list[dict] = []
        tracks: list[_Track] = []
        prev_small, prev_shot = None, -1
        for i, fr in enumerate(iter_frames(video, p_start, p_end - p_start, SAMPLE_FPS, (dw, dh), (W, H))):
            t = p_start + i / SAMPLE_FPS
            shot = bisect.bisect_right(bounds, t) - 1
            if shot != prev_shot:
                tracks, prev_small, prev_shot = [], None, shot
            gray = cv2.cvtColor(fr, cv2.COLOR_RGB2GRAY)
            rgb_small = cv2.resize(fr, (sx, sy), interpolation=cv2.INTER_AREA)
            small = cv2.cvtColor(rgb_small, cv2.COLOR_RGB2GRAY).astype(np.float32)
            interest = _interest_map(rgb_small, small)
            diff = None
            if prev_small is not None:
                diff = np.abs(small - prev_small)
                # image presque figée (capture d'écran, tuto, jeu de stratégie) : ce qui change
                # (curseur, texte tapé, unité qui bouge) est le meilleur indice du sujet
                static = float(np.mean(diff < 1.5))
                # mouvement propre au sujet : on retire la part commune due aux mouvements de caméra
                motion = np.clip(cv2.GaussianBlur(diff, (0, 0), 2) - np.median(diff) * 1.5, 0, None)
                if motion.max() > (4 if static > 0.85 else 8):  # ignore le bruit de compression
                    m = motion / (motion.max() + 1e-6)
                    interest = interest + (2.5 if static > 0.85 else 0.8) * m * m
            prev_small = small
            prof = _profile(interest, PROFILE_BINS) * prior

            # visages + suivi
            new_tracks = []
            for box in det.detect(fr):
                cx = box[0] + box[2] / 2
                best = min(
                    (tr for tr in tracks if abs(tr.box[0] + tr.box[2] / 2 - cx) < max(box[2], tr.box[2])),
                    key=lambda tr: abs(tr.box[0] + tr.box[2] / 2 - cx), default=None,
                )
                mouth = _mouth_patch(gray, box)
                skin = _skin_ratio(fr, box)
                if best is not None:
                    tracks.remove(best)
                    motion_m = float(np.mean(np.abs(mouth - best.mouth))) if mouth is not None and best.mouth is not None else 0.0
                    best.activity = 0.6 * best.activity + 0.4 * motion_m
                    best.skin = 0.7 * best.skin + 0.3 * skin
                    best.box, best.last_i, best.mouth, best.hits = box, i, mouth, best.hits + 1
                    new_tracks.append(best)
                else:
                    new_tracks.append(_Track(box=box, last_i=i, skin=skin, mouth=mouth))
            tracks = new_tracks + [tr for tr in tracks if i - tr.last_i <= 3]
            faces = [
                tr for tr in tracks
                if tr.last_i == i and tr.hits >= 3 and (det.kind == "yunet" or tr.skin >= 0.3)
            ]
            hsv = cv2.cvtColor(rgb_small, cv2.COLOR_RGB2HSV)
            hist = cv2.calcHist([hsv], [0, 1, 2], None, [12, 4, 6], [0, 180, 0, 256, 0, 256])
            cv2.normalize(hist, hist, 1.0, 0.0, cv2.NORM_L1)
            samples.append({"t": t, "shot": shot, "prof": prof, "hist": hist, "lines": _straight_lines(gray),
                            "faces": [(tr.box, tr.activity) for tr in faces]})

        for k, (s0, s1) in enumerate(zip(bounds, shot_ends)):
            ss = [s for s in samples if s["shot"] == k]
            # transitions progressives (fondus, travellings rapides) ratées par la détection de coupes :
            # on redécoupe dès que le contenu s'éloigne trop du début du segment
            segs, cur = [], []
            for s in ss:
                if cur and cv2.compareHist(cur[0]["hist"], s["hist"], cv2.HISTCMP_BHATTACHARYYA) > 0.5:
                    segs.append(cur)
                    cur = []
                cur.append(s)
            if cur:
                segs.append(cur)
            # pas de segment minuscule (image de transition) : fusion avec le segment voisin
            merged: list[list[dict]] = []
            for seg in segs:
                if merged and len(seg) < MIN_SHOT * SAMPLE_FPS + 1:
                    merged[-1].extend(seg)
                else:
                    merged.append(seg)
            if len(merged) > 1 and len(merged[0]) < MIN_SHOT * SAMPLE_FPS + 1:
                merged[1] = merged[0] + merged[1]
                merged.pop(0)
            # long plan sans coupure (capture d'écran, plan-séquence) : le contexte peut changer en cours de plan
            # (visage qui apparaît, sujet qui grandit, interface qui s'ouvre) → on redécide par fenêtres
            parts = [pt for seg in merged for pt in _context_parts(seg, W, scale, crop_w, crop_w_src, win_bins, layout)]
            for j, (kind, wins) in enumerate(parts or [(None, [[]])]):
                seg = [x for w in wins for x in w]
                a = s0 if j == 0 else seg[0]["t"]
                b = parts[j + 1][1][0][0]["t"] if j + 1 < len(parts) else s1
                shot = _decide(seg, a, b, W, scale, crop_w, crop_w_src, win_bins, layout)
                if kind is None or _kind(shot) == kind or len(wins) == 1:
                    path.shots.append(shot)
                    continue
                # l'ensemble dilue un sujet qui se déplace : on garde la décision de chaque fenêtre
                for k, w in enumerate(wins):
                    wb = wins[k + 1][0]["t"] if k + 1 < len(wins) else b
                    path.shots.append(_decide(w, a if k == 0 else w[0]["t"], wb, W, scale, crop_w, crop_w_src, win_bins, layout))
            if any(s["faces"] for s in ss):
                path.faces_found = True
    return path


def _decide(ss, s0, s1, W, scale, crop_w, crop_w_src, win_bins, layout) -> Shot:
    half = crop_w_src / 2
    clamp = lambda x: float(min(max(x, half), W - half))  # noqa: E731
    bin_to_src = W / PROFILE_BINS
    if layout == "fit":
        return Shot(s0, s1, "fit", "plan entier demandé", [s0], [W / 2])
    if not ss:
        return Shot(s0, s1, "fit" if layout != "fill" else "fill", "plan trop court", [s0], [W / 2])

    # --- visages fiables sur une bonne partie du plan → suivi de la personne qui parle
    with_faces = [s for s in ss if s["faces"]]
    if len(with_faces) >= max(2, 0.4 * len(ss)):
        raw, current = [], None
        for s in ss:
            if not s["faces"]:
                raw.append(None)
                continue
            boxes = s["faces"]
            left = min(b[0] for b, _ in boxes)
            right = max(b[0] + b[2] for b, _ in boxes)
            if len(boxes) == 1 or right - left <= crop_w * 0.85:
                raw.append((left + right) / 2 / scale)  # tout le monde tient dans le cadre
            else:
                speaker = max(boxes, key=lambda bt: bt[1])
                if current is not None:
                    same = [bt for bt in boxes if abs(bt[0][0] - current) < bt[0][2]]
                    if same and same[0][1] >= speaker[1] * 0.8:
                        speaker = same[0]  # hystérésis
                current = speaker[0][0]
                raw.append((speaker[0][0] + speaker[0][2] / 2) / scale)
        xs = _fill_gaps(raw)
        xs = _follow(xs, crop_w_src, ss)
        return Shot(s0, s1, "fill", "visage", [s["t"] for s in ss], [clamp(x) for x in xs])

    # --- pas de visage : sujet visuel (ce qui se détache du décor + ce qui bouge)
    total = np.sum([s["prof"] for s in ss], axis=0)
    center_bin, coverage = _best_window(total, win_bins)
    # un vrai sujet = un pic net dans la fenêtre, pas juste un peu plus de « bruit » qu'ailleurs
    lo, hi = max(0, center_bin - win_bins // 2), center_bin + win_bins // 2
    peak = float(total[lo:hi].max() / (np.median(total) + 1e-6)) if hi > lo else 0.0
    times = [s["t"] for s in ss]
    if layout == "fill" or (coverage >= FILL_COVERAGE and peak >= 2.0):
        xs = _pan(ss, win_bins, center_bin, crop_w_src, bin_to_src)
        return Shot(s0, s1, "fill", f"sujet ({coverage:.0%} dans le cadre)", times, [clamp(x) for x in xs])
    # aucun élément détecté (pas de visage, pas de zone qui ressort) : on ne coupe pas au hasard,
    # la vidéo entière est centrée en plus petit sur un fond qui la reprend en flou gaussien
    if peak < NO_SUBJECT_PEAK:
        return Shot(s0, s1, "fit", "aucun sujet détecté", [s0], [W / 2])
    # gros plan qui remplit l'image (visage d'animatronique, objet en très gros plan) : cadrage centré
    lab_mid = total[len(total) // 4: 3 * len(total) // 4].sum() / (total.sum() + 1e-6)
    if coverage < FILL_COVERAGE and lab_mid > 0.62 and peak < 2.0:
        return Shot(s0, s1, "fill", "gros plan centré", times, [W / 2] * len(ss))

    # sujet trop large pour le 9:16 : plutôt que l'image entière (bande minuscule au milieu de l'écran),
    # on prend la fenêtre la plus serrée (3:4, 1:1 puis 4:3) qui contient l'essentiel de l'action,
    # affichée en grand sur fond flou. Le seuil est relatif à une image uniforme, pour ne pas zoomer « au hasard ».
    # Scène filmée / jeu 3D (peu de lignes droites d'interface) : le sujet est presque toujours dans la zone
    # la plus intéressante, même s'il est petit dans un grand décor → on recadre quand même, en plein écran
    # si le 9:16 en capte une bonne part, sinon dans la fenêtre élargie la plus pertinente.
    # Interface, page web, logiciel, incrustations : couper au hasard ferait perdre du sens → seuils stricts.
    graphic = float(np.median([s["lines"] for s in ss])) >= 7
    if not graphic and coverage >= 0.38:
        xs = _pan(ss, win_bins, center_bin, crop_w_src, bin_to_src)
        return Shot(s0, s1, "fill", f"scène : zone principale ({coverage:.0%})", times, [clamp(x) for x in xs])
    H = crop_w_src * 16 / 9
    best = None
    for ratio, label in ((0.75, "3:4"), (1.0, "1:1"), (4 / 3, "4:3")):
        ww = H * ratio
        if ww >= W * 0.9:
            break
        wb = int(round(PROFILE_BINS * ww / W))
        c, cov = _best_window(total, wb)
        frac = ww / W
        lift = (cov - frac) / (1 - frac)
        lo, hi = max(0, c - wb // 2), c + wb // 2
        pk = float(total[lo:hi].max() / (np.median(total) + 1e-6))
        ok = lift >= 0.45 and pk >= 1.5 if graphic else lift >= 0.2
        if ok:
            best = (ww, wb, c, cov, label)
            break
        if not graphic and (best is None or lift > best[5]):
            best = (ww, wb, c, cov, label, lift)
    if best is not None and (len(best) == 5 or not graphic):
        ww, wb, c, cov, label = best[:5]
        half_w = ww / 2
        xs = _pan(ss, wb, c, ww, bin_to_src)
        xs = [float(min(max(x, half_w), W - half_w)) for x in xs]
        return Shot(s0, s1, "zoom", f"cadre {label} ({cov:.0%} de l'action)", times, xs, win=ww)
    why = f"interface étalée ({coverage:.0%} dans un cadre 9:16)" if coverage < FILL_COVERAGE else "pas de sujet net"
    return Shot(s0, s1, "fit", why, [s0], [W / 2])


CONTEXT_WIN = 2.0  # s : taille des fenêtres d'analyse dans un long plan
MIN_MODE = 2.0  # s : durée minimale d'un type de cadrage (évite de clignoter entre deux modes)


def _kind(shot: Shot) -> str:
    """Type de cadrage, pour comparer deux fenêtres (le suivi de visage est un type à part)."""
    return "visage" if shot.reason == "visage" else shot.mode


def _context_parts(seg: list[dict], W, scale, crop_w, crop_w_src, win_bins, layout) -> list[list[dict]]:
    """Découpe un segment en parties de cadrage homogène : chaque fenêtre de ~2 s est analysée,
    les fenêtres voisines de même type sont regroupées, les changements trop brefs ignorés."""
    n = int(CONTEXT_WIN * SAMPLE_FPS)
    if layout != "auto" or len(seg) < 2 * n + n // 2:
        return [(None, [seg])]
    wins = [seg[i:i + n] for i in range(0, len(seg), n)]
    if len(wins[-1]) < n // 2:  # petite fin : rattachée à la fenêtre précédente
        wins[-2].extend(wins.pop())
    kinds = [_kind(_decide(w, w[0]["t"], w[-1]["t"], W, scale, crop_w, crop_w_src, win_bins, layout)) for w in wins]
    _kind_cache = {id(w): k for w, k in zip(wins, kinds)}
    # regroupe les fenêtres de même type
    runs: list[list] = []  # [type, [fenêtres]]
    for w, k in zip(wins, kinds):
        if runs and runs[-1][0] == k:
            runs[-1][1].append(w)
        else:
            runs.append([k, [w]])
    # un type qui ne dure pas assez longtemps est absorbé par le précédent (ou le suivant au début)
    min_n = MIN_MODE * SAMPLE_FPS
    i = 0
    while len(runs) > 1 and i < len(runs):
        if sum(len(w) for w in runs[i][1]) < min_n:
            j = i - 1 if i > 0 else i + 1
            lo, hi = sorted((i, j))
            runs[lo][1].extend(runs[hi][1])
            runs.pop(hi)
            # fusion éventuelle avec le voisin devenu identique
            if lo > 0 and runs[lo - 1][0] == runs[lo][0]:
                runs[lo - 1][1].extend(runs.pop(lo)[1])
            i = max(0, lo - 1)
            continue
        i += 1
    for r in runs:
        r[1].sort(key=lambda w: w[0]["t"])
    # un type absorbé n'a plus de vote fiable : seules les parties restées homogènes gardent leur type
    return [(r[0] if all(_kind_cache.get(id(w)) == r[0] for w in r[1]) else None, r[1]) for r in runs]


def _pan(ss: list[dict], win_bins: int, center_bin: int, win_src: float, bin_to_src: float) -> list[float]:
    """Trajectoire horizontale d'une fenêtre : fixe si le sujet bouge peu, sinon suivi lissé."""
    per = [(_best_window(s["prof"], win_bins)[0]) * bin_to_src for s in ss]
    per = np.convolve(np.pad(per, 3, mode="edge"), np.ones(7) / 7, mode="valid")  # moyenne glissante ~1 s
    if np.ptp(per) < win_src * 0.25:
        return [center_bin * bin_to_src] * len(ss)  # sujet quasi immobile : cadre fixe, plus agréable
    return _follow(list(per), win_src, ss, alpha=0.15)


def _fill_gaps(raw: list[float | None]) -> list[float]:
    known = [(i, x) for i, x in enumerate(raw) if x is not None]
    out = []
    for i, x in enumerate(raw):
        if x is not None:
            out.append(x)
        else:
            out.append(min(known, key=lambda kx: abs(kx[0] - i))[1])
    return out


def _follow(xs: list[float], crop_w: float, ss: list[dict], alpha: float = 0.25) -> list[float]:
    """Suivi lissé : zone morte, rattrapage progressif, coupe nette pour un grand déplacement durable."""
    big, dead, hold = crop_w * 0.3, crop_w * 0.06, 0.8
    cur, pending, out = xs[0], None, []
    for s, x in zip(ss, xs):
        t = s["t"]
        if abs(x - cur) > big:
            if pending is None:
                pending = t
            elif t - pending >= hold:
                cur, pending = x, None
        else:
            pending = None
            if abs(x - cur) > dead:
                cur += (x - cur) * alpha
        out.append(cur)
    return out
