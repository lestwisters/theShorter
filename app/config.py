"""Configuration globale de theShorter (chemins, modèles, variables d'environnement)."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Charge un fichier .env minimal (CLE=valeur) sans dépendance externe."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")

DATA = Path(os.environ.get("THESHORTER_DATA", ROOT / "data"))
JOBS = DATA / "jobs"
UPLOADS = DATA / "uploads"
OUTBOX = DATA / "outbox"
CREDENTIALS = DATA / "credentials"
MODELS = ROOT / "models"
WEB = ROOT / "web"

for _p in (JOBS, UPLOADS, OUTBOX, CREDENTIALS, MODELS):
    _p.mkdir(parents=True, exist_ok=True)

CLAUDE_MODEL = os.environ.get("THESHORTER_CLAUDE_MODEL", "claude-opus-5-5")
WHISPER_MODEL = os.environ.get("THESHORTER_WHISPER_MODEL", "small")
WHISPER_DEVICE = os.environ.get("THESHORTER_WHISPER_DEVICE", "auto")

# Publication sociale (renseignées par l'utilisateur dans .env)
FB_PAGE_ID = os.environ.get("FB_PAGE_ID", "")
FB_PAGE_TOKEN = os.environ.get("FB_PAGE_TOKEN", "")
FB_GRAPH_VERSION = os.environ.get("FB_GRAPH_VERSION", "v21.0")

YUNET_MODEL = MODELS / "face_detection_yunet_2023mar.onnx"
