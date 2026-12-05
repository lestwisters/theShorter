"""Presets de sous-titres : styles prêts à l'emploi + presets enregistrés par l'utilisateur."""
from __future__ import annotations

import json
import re

from . import config
from .captions import CaptionStyle

USER_FILE = config.DATA / "style_presets.json"

# Styles inspirés des tendances des réseaux courts (pas des copies : couleurs et polices au choix de chacun).
BUILTIN: dict[str, dict] = {
    "impact-jaune": {
        "label": "Impact jaune", "description": "Gros, en majuscules, mot prononcé jaune : le classique des shorts.",
        "style": {"preset": "karaoke", "font": "poppins", "font_size": 92, "text_color": "#FFFFFF",
                  "highlight_color": "#FFE600", "keyword_color": "#2BE07A", "stroke_color": "#000000",
                  "stroke_width": 8, "max_words": 3, "uppercase": True},
    },
    "mot-a-mot": {
        "label": "Mot à mot", "description": "Un ou deux mots à la fois qui surgissent, rythme très rapide.",
        "style": {"preset": "pop", "font": "montserrat", "font_size": 104, "text_color": "#FFFFFF",
                  "highlight_color": "#39FF14", "keyword_color": "#FFE600", "stroke_color": "#000000",
                  "stroke_width": 9, "max_words": 2, "uppercase": True},
    },
    "bloc-violet": {
        "label": "Bloc glissant", "description": "Un bloc de couleur glisse sous le mot prononcé.",
        "style": {"preset": "box", "font": "gotham", "font_size": 84, "text_color": "#FFFFFF",
                  "highlight_color": "#FFFFFF", "keyword_color": "#FFE600", "box_color": "#7C3AED",
                  "stroke_color": "#000000", "stroke_width": 6, "max_words": 3, "uppercase": True},
    },
    "neon": {
        "label": "Néon", "description": "Mot prononcé lumineux cyan, idéal pour le gaming et la tech.",
        "style": {"preset": "neon", "font": "bahnschrift", "font_size": 96, "text_color": "#FFFFFF",
                  "highlight_color": "#00F0FF", "keyword_color": "#FF3DD8", "stroke_color": "#0B0B2B",
                  "stroke_width": 7, "max_words": 3, "uppercase": True},
    },
    "bd": {
        "label": "BD fun", "description": "Police façon bande dessinée, rebonds : humour, mèmes, réactions.",
        "style": {"preset": "bounce", "font": "komika", "font_size": 84, "text_color": "#FFFFFF",
                  "highlight_color": "#FF4FA3", "keyword_color": "#FFD400", "stroke_color": "#000000",
                  "stroke_width": 8, "max_words": 3, "uppercase": True},
    },
    "podcast": {
        "label": "Podcast sobre", "description": "Minuscules, blanc sur ombre douce, pour les interviews.",
        "style": {"preset": "karaoke", "font": "segoe", "font_size": 74, "text_color": "#FFFFFF",
                  "highlight_color": "#FFD27A", "keyword_color": "#FFFFFF", "stroke_color": "#000000",
                  "stroke_width": 3, "max_words": 4, "uppercase": False, "emojis": False},
    },
    "minimal": {
        "label": "Minimal", "description": "Fondu discret, sans couleur ni emoji.",
        "style": {"preset": "minimal", "font": "segoe", "font_size": 70, "text_color": "#FFFFFF",
                  "highlight_color": "#FFFFFF", "keyword_color": "#FFFFFF", "stroke_color": "#000000",
                  "stroke_width": 4, "max_words": 5, "uppercase": False, "emojis": False},
    },
}


def _load_user() -> dict[str, dict]:
    if USER_FILE.exists():
        try:
            return json.loads(USER_FILE.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def _full(style: dict, base: dict | None = None) -> dict:
    """Style complet : les réglages non précisés par le preset viennent de la charte (base) ou des défauts."""
    return CaptionStyle.from_dict({**(base or {}), **style}).to_dict()


def list_presets(brand: dict) -> list[dict]:
    out = [{"id": "", "label": "Ma charte graphique", "description": "Le style enregistré dans l'onglet Charte graphique.",
            "kind": "brand", "style": _full(brand)}]
    for pid, p in BUILTIN.items():
        out.append({"id": pid, "label": p["label"], "description": p["description"], "kind": "builtin",
                    "style": _full(p["style"], brand)})
    for pid, p in _load_user().items():
        out.append({"id": pid, "label": p["label"], "description": "Preset enregistré.", "kind": "user",
                    "style": _full(p["style"])})
    return out


def get(pid: str, brand: dict) -> dict:
    return next((p["style"] for p in list_presets(brand) if p["id"] == pid), _full(brand))


def save(label: str, style: dict) -> str:
    label = label.strip()[:40] or "Mon preset"
    pid = "user-" + (re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "preset")
    data = _load_user()
    data[pid] = {"label": label, "style": _full(style)}
    USER_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    return pid


def delete(pid: str) -> None:
    data = _load_user()
    if data.pop(pid, None) is not None:
        USER_FILE.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
