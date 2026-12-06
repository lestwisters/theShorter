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
from datetime import datetime, timezone
from pathlib import Path

from . import accounts, config

PLATFORMS = ["youtube", "tiktok", "instagram", "facebook", "linkedin", "x"]
LABELS = {
    "youtube": "YouTube Shorts", "tiktok": "TikTok", "instagram": "Instagram Reels",
    "facebook": "Facebook", "linkedin": "LinkedIn", "x": "X (Twitter)",
}


# --------------------------------------------------------------------------- réglages de publication

SETTINGS = config.DATA / "social_settings.json"


def normalize_tags(raw) -> list[str]:
    """« fyp, #PourToi  gaming » → ["#fyp", "#PourToi", "#gaming"] (sans doublons, caractères valides seulement)."""
    words = raw if isinstance(raw, list) else re.split(r"[\s,;]+", raw or "")
    out, seen = [], set()
    for w in words:
        w = re.sub(r"[^\w]", "", str(w).lstrip("#"), flags=re.UNICODE)[:50]
        if w and w.lower() not in seen:
            seen.add(w.lower())
            out.append("#" + w)
    return out[:30]


def load_settings() -> dict:
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = {}
    return {"tiktok_tags": normalize_tags(data.get("tiktok_tags", []))}


def save_settings(data: dict) -> dict:
    cur = load_settings()
    if "tiktok_tags" in data:
        cur["tiktok_tags"] = normalize_tags(data["tiktok_tags"])
    SETTINGS.write_text(json.dumps(cur, ensure_ascii=False, indent=1), encoding="utf-8")
    return cur


def missing_tags(text: str, tags: list[str]) -> list[str]:
    """Hashtags globaux pas déjà présents dans la légende."""
    present = {t.lower() for t in re.findall(r"#\w+", text or "", flags=re.UNICODE)}
    return [t for t in tags if t.lower() not in present]


# --------------------------------------------------------------------------- connecteurs


class RetryLater(RuntimeError):
    """Échec temporaire (quota, limite d'envoi) : le planificateur réessaie tout seul plus tard.
    `at` : heure du prochain essai ; `waiting` : ce n'est pas un échec, juste trop tôt pour envoyer."""

    def __init__(self, msg: str, at: float | None = None, waiting: bool = False):
        super().__init__(msg)
        self.at = at
        self.waiting = waiting


class Publisher:
    name = ""
    # True : la plateforme sait programmer la mise en ligne elle-même → on envoie la vidéo tout de suite
    schedules_natively = False
    multi = False  # plusieurs comptes possibles (voir app/accounts.py)

    def configured(self, acc_id: str = "") -> bool:
        return False

    def help(self) -> str:
        return ""

    def publish(self, post: dict, progress=None) -> dict:  # pragma: no cover - interface
        raise NotImplementedError


def _account(post: dict, platform: str) -> str:
    acc_id = post.get("account_id") or ""
    if not acc_id or accounts.get(acc_id) is None:
        raise RuntimeError(f"Le compte {LABELS[platform]} de cette publication n'existe plus : reprogrammez-la sur un autre compte.")
    return acc_id


class YouTubePublisher(Publisher):
    name = "youtube"
    schedules_natively = True  # envoi immédiat en privé + publishAt : YouTube met en ligne à l'heure prévue
    multi = True
    SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
    secret = config.CREDENTIALS / "youtube_client_secret.json"

    def configured(self, acc_id: str = "") -> bool:
        if acc_id:
            return accounts.youtube_token(acc_id).exists()
        return any(accounts.youtube_token(a["id"]).exists() for a in accounts.of("youtube"))

    def help(self) -> str:
        if not self.secret.exists():
            return "Placez votre client OAuth Google (type « Application de bureau ») dans data/credentials/youtube_client_secret.json, puis ajoutez une chaîne."
        return "Ajoutez une chaîne : Google vous demande de choisir le compte. Une chaîne par compte Google."

    def _creds(self, acc_id: str, interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        token = accounts.youtube_token(acc_id)
        label = (accounts.get(acc_id) or {}).get("label", "")
        creds = None
        if token.exists() and not interactive:
            creds = Credentials.from_authorized_user_file(str(token), self.SCOPES)
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as exc:  # noqa: BLE001  (jeton révoqué ou expiré : 7 jours en mode test Google)
                raise RuntimeError(f"Connexion YouTube « {label} » expirée : cliquez sur « Reconnecter » dans l'onglet Planification.") from exc
        if not creds or not creds.valid:
            if not interactive:
                raise RuntimeError(f"La chaîne YouTube « {label} » n'est pas connectée.")
            if not self.secret.exists():
                raise RuntimeError(self.help())
            flow = InstalledAppFlow.from_client_secrets_file(str(self.secret), self.SCOPES)
            # select_account : Google laisse choisir le compte (indispensable pour plusieurs chaînes)
            creds = flow.run_local_server(port=0, prompt="select_account consent", open_browser=True)
        token.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def connect(self, acc_id: str) -> None:
        self._creds(acc_id, interactive=True)

    def publish(self, post: dict, progress=None) -> dict:
        from googleapiclient.discovery import build
        from googleapiclient.errors import HttpError
        from googleapiclient.http import MediaFileUpload

        acc_id = _account(post, "youtube")
        progress = progress or (lambda p, s: None)
        progress(0.0, "Connexion à YouTube…")
        yt = build("youtube", "v3", credentials=self._creds(acc_id), cache_discovery=False)
        title = (post["title"] or "Short")[:95]
        if "#shorts" not in (title + post["description"]).lower():
            title = f"{title} #Shorts"[:100]
        body = {
            "snippet": {"title": title, "description": post["description"], "categoryId": "22"},
            "status": {"privacyStatus": post.get("privacy") or "public", "selfDeclaredMadeForKids": False},
        }
        publish_at = None
        if post["scheduled_at"] > time.time() + 120 and (post.get("privacy") or "public") == "public":
            # programmation native YouTube : la vidéo reste privée puis passe publique à l'heure dite
            publish_at = datetime.fromtimestamp(post["scheduled_at"], tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            body["status"].update(privacyStatus="private", publishAt=publish_at)
        req = yt.videos().insert(
            part="snippet,status", body=body,
            media_body=MediaFileUpload(post["video_path"], mimetype="video/mp4", chunksize=2 * 1024 * 1024, resumable=True),
        )
        size = Path(post["video_path"]).stat().st_size
        progress(0.01, f"Envoi de la vidéo ({size / 1e6:.1f} Mo)…")
        resp = None
        try:
            while resp is None:
                status, resp = req.next_chunk(num_retries=3)
                if status:
                    progress(status.progress(), f"Envoi de la vidéo : {status.progress() * 100:.0f} % de {size / 1e6:.1f} Mo")
        except HttpError as exc:
            msg, temporary = _youtube_error(exc)
            raise (RetryLater if temporary else RuntimeError)(msg) from None
        progress(1.0, "Vidéo reçue par YouTube (traitement en cours chez YouTube)")
        st = resp.get("status", {})
        privacy = st.get("privacyStatus", "")
        out = {"url": f"https://youtube.com/shorts/{resp['id']}", "id": resp["id"], "privacy": privacy,
               "studio": f"https://studio.youtube.com/video/{resp['id']}/edit"}
        if publish_at:
            out["publish_at"] = post["scheduled_at"]
            if not st.get("publishAt"):
                out["warning"] = ("YouTube a reçu la vidéo mais n'a pas accepté la date de mise en ligne "
                                  "(application Google non validée ?). Programmez-la dans YouTube Studio.")
        elif privacy and privacy != (post.get("privacy") or "public"):
            out["warning"] = (f"YouTube a mis la vidéo en « {privacy} » : les applications Google non validées "
                              "ne peuvent publier qu'en privé. Passez-la en public dans YouTube Studio.")
        return out


def _youtube_error(exc) -> tuple[str, bool]:
    """Message lisible + indique si l'échec est temporaire (on réessaiera tout seul)."""
    try:
        data = json.loads(exc.content.decode("utf-8"))
        err = data["error"]
        reason = (err.get("errors") or [{}])[0].get("reason", "")
        msg = err.get("message", "")
    except Exception:  # noqa: BLE001
        return f"YouTube : {exc}", False
    hints = {
        "quotaExceeded": "quota journalier de l'API YouTube atteint (environ 6 vidéos par jour, toutes chaînes confondues).",
        "uploadLimitExceeded": "limite d'envoi de la chaîne atteinte.",
        "rateLimitExceeded": "trop d'envois rapprochés.",
        "youtubeSignupRequired": "ce compte Google n'a pas de chaîne YouTube : créez-la sur youtube.com.",
        "forbidden": "accès refusé : reconnectez la chaîne.",
        "invalidPublishAt": "date de mise en ligne refusée (trop proche ou passée).",
    }
    temporary = reason in ("quotaExceeded", "uploadLimitExceeded", "rateLimitExceeded")
    return "YouTube : " + hints.get(reason, f"{msg} ({reason})" if reason else msg), temporary


class FacebookPublisher(Publisher):
    name = "facebook"

    def configured(self, acc_id: str = "") -> bool:
        return bool(config.FB_PAGE_ID and config.FB_PAGE_TOKEN)

    def help(self) -> str:
        return "Connecté." if self.configured() else "Renseignez FB_PAGE_ID et FB_PAGE_TOKEN dans le fichier .env."

    def publish(self, post: dict, progress=None) -> dict:
        import httpx

        if progress:
            progress(0.05, "Envoi de la vidéo à Facebook…")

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


class TikTokPublisher(Publisher):
    """Publication via la page TikTok Studio pilotée par Playwright (voir app/tiktok.py).
    Sans compte (account_id vide) : le clip est déposé dans data/outbox/tiktok à l'heure prévue."""
    name = "tiktok"
    schedules_natively = True  # avec un compte : envoi à la chaîne et option « Programmer » de TikTok
    multi = True

    def configured(self, acc_id: str = "") -> bool:
        from . import tiktok
        if not tiktok.installed():
            return False
        if acc_id:
            return accounts.tiktok_marker(acc_id).exists()
        return any(accounts.tiktok_marker(a["id"]).exists() for a in accounts.of("tiktok"))

    def help(self) -> str:
        from . import tiktok
        if not tiktok.installed():
            return "Installez Playwright (pip install playwright) pour publier automatiquement ; sinon le clip est déposé dans data/outbox."
        return "Ajoutez un compte : une fenêtre Chrome s'ouvre, connectez-vous, elle se ferme toute seule. Un profil Chrome séparé par compte."

    def connect(self, acc_id: str) -> None:
        from . import tiktok
        tiktok.connect(acc_id)

    def publish(self, post: dict, progress=None) -> dict:
        from . import tiktok
        progress = progress or (lambda p, s: None)
        # hashtags globaux TikTok (onglet Planification), lus au moment de l'envoi
        post = {**post, "extra_tags": missing_tags(f"{post.get('title', '')} {post.get('description', '')}",
                                                   load_settings()["tiktok_tags"])}
        if not post.get("account_id"):  # « TikTok (à la main) » : dépôt dans le dossier outbox
            if post["extra_tags"]:
                post["description"] = "\n\n".join(x for x in ((post.get("description") or "").strip(), " ".join(post["extra_tags"])) if x)
            return OutboxPublisher("tiktok").publish(post, progress)
        acc_id = _account(post, "tiktok")
        if not tiktok.installed():
            raise RuntimeError("Playwright n'est pas installé : TikTok ne peut pas être publié automatiquement.")
        start = tiktok.upload_window(post["scheduled_at"])
        if start > time.time():  # TikTok ne programme qu'à 10 jours maximum
            raise RetryLater(f"En attente : TikTok n'accepte la programmation qu'à 10 jours ; envoi automatique le "
                             f"{datetime.fromtimestamp(start):%d/%m à %H:%M}.", at=start, waiting=True)
        if not self.configured(acc_id):
            raise RuntimeError(f"Le compte TikTok « {accounts.get(acc_id)['label']} » n'est pas connecté : cliquez sur « Reconnecter ».")
        return tiktok.publish(post, progress)


class OutboxPublisher(Publisher):
    """Dépose la vidéo + la légende dans data/outbox/<plateforme>/ à l'heure prévue."""

    def __init__(self, name: str):
        self.name = name

    def configured(self, acc_id: str = "") -> bool:
        return True

    def help(self) -> str:
        return "Pas encore de connexion API : le clip sera déposé dans data/outbox à l'heure prévue, prêt à publier."

    def publish(self, post: dict, progress=None) -> dict:
        if progress:
            progress(0.2, "Copie dans le dossier à publier…")
        d = config.OUTBOX / self.name
        d.mkdir(parents=True, exist_ok=True)
        stem = datetime.now().strftime("%Y%m%d_%H%M") + "_" + (re.sub(r"[^\w-]+", "_", post["title"])[:40] or "clip")
        shutil.copy2(post["video_path"], d / f"{stem}.mp4")
        desc, title = (post["description"] or "").strip(), (post["title"] or "").strip()
        text = desc if title and desc.lower().startswith(title.lower()) else "\n\n".join(x for x in (title, desc) if x)
        (d / f"{stem}.txt").write_text(text + "\n", encoding="utf-8")
        return {"manual": True, "path": str(d / f"{stem}.mp4")}


PUBLISHERS: dict[str, Publisher] = {
    "youtube": YouTubePublisher(),
    "facebook": FacebookPublisher(),
    "tiktok": TikTokPublisher(),
    **{p: OutboxPublisher(p) for p in ("instagram", "linkedin", "x")},
}
NATIVE = [p for p, pub in PUBLISHERS.items() if pub.schedules_natively]


def platforms_status() -> list[dict]:
    out = []
    for p in PLATFORMS:
        pub = PUBLISHERS[p]
        item = {
            "id": p, "label": LABELS[p], "configured": pub.configured(),
            "mode": "outbox" if isinstance(pub, OutboxPublisher) else "api", "help": pub.help(),
            "native": bool(pub.schedules_natively), "multi": pub.multi,
        }
        if pub.multi:
            item["accounts"] = [{**a, "configured": pub.configured(a["id"])} for a in accounts.of(p)]
        out.append(item)
    return out


def parse_target(target: str) -> tuple[str, str]:
    """« youtube:yt1a2b3c » → ("youtube", "yt1a2b3c") ; « instagram » → ("instagram", "")."""
    platform, _, acc_id = (target or "").partition(":")
    if platform not in PUBLISHERS:
        raise ValueError(f"Plateforme inconnue : {platform}")
    if acc_id:
        acc = accounts.get(acc_id)
        if acc is None or acc["platform"] != platform:
            raise ValueError("Compte inconnu (supprimé ?)")
    elif platform == "youtube":
        raise ValueError("Choisissez une chaîne YouTube")
    return platform, acc_id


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
            cols = {r[1] for r in self.db.execute("PRAGMA table_info(posts)")}
            if "retry_at" not in cols:
                self.db.execute("ALTER TABLE posts ADD COLUMN retry_at REAL DEFAULT 0")
            if "account_id" not in cols:
                self.db.execute("ALTER TABLE posts ADD COLUMN account_id TEXT DEFAULT ''")
            yt = accounts.of("youtube")  # publications d'avant les comptes multiples : première chaîne
            if yt:
                self.db.execute("UPDATE posts SET account_id=? WHERE platform='youtube' AND COALESCE(account_id,'')=''",
                                (yt[0]["id"],))
            self.db.commit()
        self.live: dict[int, dict] = {}  # progression des envois en cours
        self.wake = threading.Event()
        threading.Thread(target=self._loop, daemon=True).start()

    def add(self, **post) -> dict:
        if post["platform"] not in PUBLISHERS:
            raise ValueError("Plateforme inconnue")
        with self.lock:
            cur = self.db.execute(
                """INSERT INTO posts (job_id, clip_index, video_path, platform, account_id, title, description, privacy,
                   scheduled_at, status, result, error, created) VALUES (?,?,?,?,?,?,?,?,?, 'scheduled', '', '', ?)""",
                (post["job_id"], post["clip_index"], post["video_path"], post["platform"], post.get("account_id", ""),
                 post["title"], post["description"], post.get("privacy", "public"), post["scheduled_at"], time.time()),
            )
            self.db.commit()
            post = self.get(cur.lastrowid)
        self.wake.set()
        return post

    def get(self, pid: int) -> dict:
        row = self.db.execute("SELECT * FROM posts WHERE id=?", (pid,)).fetchone()
        return dict(row) if row else {}

    def list(self) -> list[dict]:
        with self.lock:
            rows = [dict(r) for r in self.db.execute("SELECT * FROM posts ORDER BY scheduled_at DESC")]
        for r in rows:
            r.update(self.live.get(r["id"], {}))
        return rows

    def delete(self, pid: int) -> None:
        with self.lock:
            self.db.execute("DELETE FROM posts WHERE id=? AND status IN ('scheduled','error')", (pid,))
            self.db.commit()

    def publish_now(self, pid: int) -> None:
        self.publish_many([pid])

    def publish_many(self, ids: list[int]) -> None:
        """Envoi immédiat (ou nouvel essai) : les posts passent en tête de file, dans l'ordre donné."""
        now = time.time()
        with self.lock:
            for k, pid in enumerate(ids):
                self.db.execute(
                    "UPDATE posts SET scheduled_at=?, status='scheduled', error='', retry_at=0 WHERE id=? AND status IN ('scheduled','error')",
                    (now + k * 0.001, pid))
            self.db.commit()
        self.wake.set()

    def retry(self, ids: list[int]) -> None:
        """Nouvel essai sans toucher à la date prévue (YouTube garde sa mise en ligne programmée)."""
        with self.lock:
            for pid in ids:
                self.db.execute(
                    "UPDATE posts SET status='scheduled', error='', retry_at=0 WHERE id=? AND status IN ('scheduled','error')",
                    (pid,))
            self.db.commit()
        self.wake.set()

    def orphan(self, acc_id: str) -> None:
        """Compte supprimé : ses publications pas encore envoyées passent en erreur (rien n'est perdu)."""
        with self.lock:
            self.db.execute(
                "UPDATE posts SET status='error', error='Compte supprimé : supprimez ou reprogrammez cette publication.' "
                "WHERE account_id=? AND status='scheduled'", (acc_id,))
            self.db.commit()

    def _set(self, pid: int, **kw) -> None:
        with self.lock:
            cols = ", ".join(f"{k}=?" for k in kw)
            self.db.execute(f"UPDATE posts SET {cols} WHERE id=?", (*kw.values(), pid))
            self.db.commit()

    def _loop(self) -> None:
        with self.lock:  # envois coupés par une fermeture du logiciel : on les relance
            self.db.execute("UPDATE posts SET status='scheduled' WHERE status='publishing'")
            self.db.commit()
        while True:
            self.wake.clear()
            now = time.time()
            with self.lock:
                # dû maintenant, ou à envoyer tout de suite vers un compte qui programme lui-même (YouTube, TikTok)
                row = self.db.execute(
                    f"""SELECT * FROM posts WHERE status='scheduled' AND COALESCE(retry_at,0)<=?
                        AND (scheduled_at<=? OR (platform IN ({",".join("?" * len(NATIVE))})
                                                 AND COALESCE(account_id,'')<>''))
                        ORDER BY scheduled_at, id LIMIT 1""",
                    (now, now, *NATIVE)).fetchone()
            if row is None:
                self.wake.wait(10)
                continue
            post = dict(row)
            pid = post["id"]
            self._set(pid, status="publishing", error="")
            self.live[pid] = {"progress": 0.0, "step": "Préparation…"}

            def progress(p: float, step: str, pid=pid) -> None:
                self.live[pid] = {"progress": max(0.0, min(1.0, p)), "step": step}

            try:
                if not Path(post["video_path"]).exists():
                    raise RuntimeError("Fichier vidéo introuvable (clip supprimé ou re-généré ?).")
                res = PUBLISHERS[post["platform"]].publish(post, progress)
                self._set(pid, status="manual" if res.get("manual") else "published", error="",
                          result=json.dumps(res, ensure_ascii=False))
            except RetryLater as exc:
                retry = exc.at or time.time() + 3600
                msg = str(exc) if exc.waiting else f"{exc} Nouvel essai automatique à {datetime.fromtimestamp(retry):%H:%M}."
                self._set(pid, status="scheduled", retry_at=retry, error=msg)
            except Exception as exc:  # noqa: BLE001
                self._set(pid, status="error", error=str(exc)[:500])
            finally:
                self.live.pop(pid, None)
