"""Comptes connectés (plusieurs chaînes YouTube, comptes TikTok et comptes Instagram).

Chaque compte a ses propres identifiants dans data/credentials :
- YouTube : youtube_<id>/ (profil Chrome connecté à YouTube Studio) + youtube_<id>.connected (id de la chaîne)
- TikTok  : tiktok_<id>/ (profil Chrome où la session est gardée) + tiktok_<id>.connected
- Instagram : instagram_<id>/ (profil Chrome connecté à Meta Business Suite) + instagram_<id>.connected
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
import uuid

from . import config

MULTI = ("youtube", "tiktok", "instagram")  # plateformes à comptes multiples
FILE = config.CREDENTIALS / "accounts.json"
_lock = threading.RLock()


def youtube_token(acc_id: str):
    return config.CREDENTIALS / f"youtube_token_{acc_id}.json"


def youtube_profile(acc_id: str):
    return config.CREDENTIALS / f"youtube_{acc_id}"


def youtube_marker(acc_id: str):
    return config.CREDENTIALS / f"youtube_{acc_id}.connected"


def tiktok_profile(acc_id: str):
    return config.CREDENTIALS / f"tiktok_{acc_id}"


def tiktok_marker(acc_id: str):
    return config.CREDENTIALS / f"tiktok_{acc_id}.connected"


def instagram_profile(acc_id: str):
    return config.CREDENTIALS / f"instagram_{acc_id}"


def instagram_marker(acc_id: str):
    return config.CREDENTIALS / f"instagram_{acc_id}.connected"


def _save(items: list[dict]) -> None:
    tmp = FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(FILE)


def _migrate() -> list[dict]:
    """Première version : un seul compte par plateforme, sans fichier de comptes. On les reprend tels quels."""
    items: list[dict] = []
    old_token = config.CREDENTIALS / "youtube_token.json"
    if old_token.exists():
        items.append({"id": "yt1", "platform": "youtube", "label": "Ma chaîne YouTube", "created": time.time()})
        old_token.replace(youtube_token("yt1"))
    old_profile = config.CREDENTIALS / "tiktok_profile"
    if old_profile.is_dir():
        items.append({"id": "tt1", "platform": "tiktok", "label": "Mon compte TikTok", "created": time.time()})
        old_profile.rename(tiktok_profile("tt1"))
        old_marker = config.CREDENTIALS / "tiktok_connected.txt"
        if old_marker.exists():
            old_marker.replace(tiktok_marker("tt1"))
    return items


def all_accounts() -> list[dict]:
    with _lock:
        if not FILE.exists():
            _save(_migrate())
        try:
            return json.loads(FILE.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []


def get(acc_id: str) -> dict | None:
    return next((a for a in all_accounts() if a["id"] == acc_id), None)


def of(platform: str) -> list[dict]:
    return [a for a in all_accounts() if a["platform"] == platform]


def add(platform: str, label: str) -> dict:
    if platform not in MULTI:
        raise ValueError("Plateforme sans comptes multiples")
    label = (label or "").strip()[:60] or f"Compte {len(of(platform)) + 1}"
    prefix = {"youtube": "yt", "tiktok": "tt", "instagram": "ig"}[platform]
    acc = {"id": f"{prefix}{uuid.uuid4().hex[:6]}", "platform": platform, "label": label, "created": time.time()}
    with _lock:
        items = all_accounts()
        items.append(acc)
        _save(items)
    return acc


def rename(acc_id: str, label: str) -> dict:
    with _lock:
        items = all_accounts()
        for a in items:
            if a["id"] == acc_id:
                a["label"] = (label or "").strip()[:60] or a["label"]
                _save(items)
                return a
    raise KeyError(acc_id)


def remove(acc_id: str) -> None:
    """Retire le compte et ses identifiants locaux (la chaîne / le compte en ligne ne sont pas touchés)."""
    if not re.fullmatch(r"[a-z]{2}[0-9a-f]{1,6}|yt1|tt1", acc_id or ""):
        raise KeyError(acc_id)
    with _lock:
        items = all_accounts()
        acc = next((a for a in items if a["id"] == acc_id), None)
        if acc is None:
            raise KeyError(acc_id)
        _save([a for a in items if a["id"] != acc_id])
    youtube_token(acc_id).unlink(missing_ok=True)
    tiktok_marker(acc_id).unlink(missing_ok=True)
    instagram_marker(acc_id).unlink(missing_ok=True)
    youtube_marker(acc_id).unlink(missing_ok=True)
    for prof in (tiktok_profile(acc_id), instagram_profile(acc_id), youtube_profile(acc_id)):
        if prof.is_dir() and prof.parent == config.CREDENTIALS:
            shutil.rmtree(prof, ignore_errors=True)
