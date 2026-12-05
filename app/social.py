"""Planification et publication sociale.

Connecteurs :
- YouTube (Shorts)  : API YouTube Data v3, OAuth « application installée » (client_secret.json fourni par l'utilisateur).
- Facebook (Page)   : Graph API, jeton de Page dans .env (FB_PAGE_ID / FB_PAGE_TOKEN).
- TikTok, Instagram, LinkedIn, X : publication via leurs API soumise à validation d'application par chaque
  plateforme. Tant qu'aucun connecteur n'est branché, le post planifié est déposé à l'heure prévue dans
  data/outbox/<plateforme>/ (vidéo + légende prête à copier) et marqué « à publier manuellement ».
Chaque connecteur implémente `configured()` et `publish(post) -> dict` : en ajouter un se fait ici.
"""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config

PLATFORMS = ["youtube", "tiktok", "instagram", "facebook", "linkedin", "x"]
LABELS = {
    "youtube": "YouTube Shorts", "tiktok": "TikTok", "instagram": "Instagram Reels",
    "facebook": "Facebook", "linkedin": "LinkedIn", "x": "X (Twitter)",
}


# --------------------------------------------------------------------------- connecteurs


class Publisher:
    name = ""

    def configured(self) -> bool:
        return False

    def help(self) -> str:
        return ""

    def publish(self, post: dict) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


class YouTubePublisher(Publisher):
    name = "youtube"
    SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
    secret = config.CREDENTIALS / "youtube_client_secret.json"
    token = config.CREDENTIALS / "youtube_token.json"

    def configured(self) -> bool:
        return self.token.exists()

    def help(self) -> str:
        if not self.secret.exists():
            return "Placez votre client OAuth Google (type « Application de bureau ») dans data/credentials/youtube_client_secret.json puis cliquez sur Connecter."
        if not self.token.exists():
            return "Cliquez sur Connecter pour autoriser l'envoi sur votre chaîne."
        return "Connecté."

    def _creds(self, interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if self.token.exists():
            creds = Credentials.from_authorized_user_file(str(self.token), self.SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        if not creds or not creds.valid:
            if not interactive:
                raise RuntimeError("YouTube n'est pas connecté.")
            flow = InstalledAppFlow.from_client_secrets_file(str(self.secret), self.SCOPES)
            creds = flow.run_local_server(port=0)
        self.token.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def connect(self) -> None:
        self._creds(interactive=True)

    def publish(self, post: dict) -> dict:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload

        yt = build("youtube", "v3", credentials=self._creds())
        title = (post["title"] or "Short")[:95]
        if "#shorts" not in (title + post["description"]).lower():
            title = f"{title} #Shorts"[:100]
        body = {
            "snippet": {"title": title, "description": post["description"], "categoryId": "22"},
            "status": {"privacyStatus": post.get("privacy") or "public", "selfDeclaredMadeForKids": False},
        }
        req = yt.videos().insert(
            part="snippet,status", body=body, media_body=MediaFileUpload(post["video_path"], chunksize=-1, resumable=True)
        )
        resp = None
        while resp is None:
            _, resp = req.next_chunk()
        return {"url": f"https://youtube.com/shorts/{resp['id']}"}


class FacebookPublisher(Publisher):
    name = "facebook"

    def configured(self) -> bool:
        return bool(config.FB_PAGE_ID and config.FB_PAGE_TOKEN)

    def help(self) -> str:
        return "Connecté." if self.configured() else "Renseignez FB_PAGE_ID et FB_PAGE_TOKEN dans le fichier .env."

    def publish(self, post: dict) -> dict:
        import httpx

        url = f"https://graph-video.facebook.com/{config.FB_GRAPH_VERSION}/{config.FB_PAGE_ID}/videos"
        with open(post["video_path"], "rb") as fh:
            r = httpx.post(
                url,
                data={"access_token": config.FB_PAGE_TOKEN, "title": post["title"], "description": post["description"]},
                files={"source": (Path(post["video_path"]).name, fh, "video/mp4")},
                timeout=600,
            )
        data = r.json()
        if r.status_code >= 400 or "id" not in data:
            raise RuntimeError(f"Facebook : {data.get('error', data)}")
        return {"url": f"https://facebook.com/{data['id']}"}


class OutboxPublisher(Publisher):
    """Dépose la vidéo + la légende dans data/outbox/<plateforme>/ à l'heure prévue."""

    def __init__(self, name: str):
        self.name = name

    def configured(self) -> bool:
        return True

    def help(self) -> str:
        return "Pas encore de connexion API : le clip sera déposé dans data/outbox à l'heure prévue, prêt à publier."

    def publish(self, post: dict) -> dict:
        d = config.OUTBOX / self.name
        d.mkdir(parents=True, exist_ok=True)
        stem = datetime.now().strftime("%Y%m%d_%H%M") + "_" + (re.sub(r"[^\w-]+", "_", post["title"])[:40] or "clip")
        shutil.copy2(post["video_path"], d / f"{stem}.mp4")
        (d / f"{stem}.txt").write_text(f"{post['title']}\n\n{post['description']}\n", encoding="utf-8")
        return {"manual": True, "path": str(d / f"{stem}.mp4")}


PUBLISHERS: dict[str, Publisher] = {
    "youtube": YouTubePublisher(),
    "facebook": FacebookPublisher(),
    **{p: OutboxPublisher(p) for p in ("tiktok", "instagram", "linkedin", "x")},
}


def platforms_status() -> list[dict]:
    out = []
    for p in PLATFORMS:
        pub = PUBLISHERS[p]
        out.append({
            "id": p, "label": LABELS[p], "configured": pub.configured(),
            "mode": "outbox" if isinstance(pub, OutboxPublisher) else "api", "help": pub.help(),
        })
    return out


# --------------------------------------------------------------------------- planificateur


class Scheduler:
    def __init__(self, db_path: Path) -> None:
        self.db = sqlite3.connect(str(db_path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.execute(
                """CREATE TABLE IF NOT EXISTS posts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT, clip_index INTEGER, video_path TEXT, platform TEXT,
                    title TEXT, description TEXT, privacy TEXT,
                    scheduled_at REAL, status TEXT, result TEXT, error TEXT, created REAL)"""
            )
            self.db.commit()
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, **post) -> dict:
        if post["platform"] not in PUBLISHERS:
            raise ValueError("Plateforme inconnue")
        with self.lock:
            cur = self.db.execute(
                """INSERT INTO posts (job_id, clip_index, video_path, platform, title, description, privacy,
                   scheduled_at, status, result, error, created) VALUES (?,?,?,?,?,?,?,?, 'scheduled', '', '', ?)""",
                (post["job_id"], post["clip_index"], post["video_path"], post["platform"], post["title"],
                 post["description"], post.get("privacy", "public"), post["scheduled_at"], time.time()),
            )
            self.db.commit()
            return self.get(cur.lastrowid)

    def get(self, pid: int) -> dict:
        row = self.db.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else {}

    def list(self) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute("SELECT * FROM posts ORDER BY scheduled_at DESC")]

    def delete(self, pid: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM posts WHERE id=? AND status IN ('scheduled','error')", (pid,))
            self.db.commit()

    def publish_now(self, pid: int) -> None:
        with self.lock:
            self.db.execute("UPDATE posts SET scheduled_at=?, status='scheduled' WHERE id=?", (time.time(), pid))
            self.db.commit()

    def _set(self, pid: int, **kw) -> None:
        with self.lock:
            cols = ", ".join(f"{k}=?" for k in kw)
            self.db.execute(f"UPDATE posts SET {cols} WHERE id=?", (*kw.values(), pid))
            self.db.commit()

    def _loop(self) -> None:
        while True:
            with self.lock:
                due = [dict(r) for r in self.db.execute(
                    "SELECT * FROM posts WHERE status='scheduled' AND scheduled_at<=?", (time.time(),))]
            for post in due:
                self._set(post["id"], status="publishing")
                try:
                    res = PUBLISHERS[post["platform"]].publish(post)
                    self._set(post["id"], status="manual" if res.get("manual") else "published", result=json.dumps(res))
                except Exception as exc:  # noqa: BLE001
                    self._set(post["id"], status="error", error=str(exc)[:500])
            time.sleep(15)
