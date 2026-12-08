"""Serveur web local de theShorter : API + interface."""
from __future__ import annotations

import json
import os
import shutil
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import accounts, config, preview, reframe, selector, social, style_presets
from .captions import PRESETS, CaptionStyle, available_fonts, resolve_font
from .jobs import DEFAULT_OPTIONS, JobManager

app = FastAPI(title="theShorter")
jobs = JobManager()
scheduler = social.Scheduler(config.DATA / "schedule.db")
BRAND_FILE = config.DATA / "brand.json"

app.mount("/static", StaticFiles(directory=config.WEB), name="static")
app.mount("/media", StaticFiles(directory=config.JOBS), name="media")


@app.get("/")
def index():
    return FileResponse(config.WEB / "index.html")


@app.get("/api/status")
def status():
    has_key = selector.claude_client() is not None and bool(
        os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
        or (Path.home() / ".config" / "anthropic").exists()
    )
    return {
        "claude": has_key,
        "claude_model": config.CLAUDE_MODEL,
        "whisper_model": config.WHISPER_MODEL,
        "face_detector": reframe.detector_kind(),
        "defaults": DEFAULT_OPTIONS,
        "style_defaults": CaptionStyle().to_dict(),
    }


# --------------------------------------------------------------------------- vidéos & jobs


@app.post("/api/upload")
async def upload(file: UploadFile = File(...)):
    ext = Path(file.filename or "video.mp4").suffix.lower() or ".mp4"
    if ext not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}:
        raise HTTPException(400, "Format vidéo non supporté")
    uid = uuid.uuid4().hex[:10]
    dest = config.UPLOADS / f"{uid}{ext}"
    with dest.open("wb") as fh:
        shutil.copyfileobj(file.file, fh, length=4 * 1024 * 1024)
    return {"upload_id": dest.name, "name": file.filename}


class JobIn(BaseModel):
    upload_id: str | None = None
    path: str | None = None  # chemin local (vidéo déjà sur le disque)
    name: str | None = None
    options: dict = {}


@app.post("/api/jobs")
def create_job(body: JobIn):
    if body.upload_id:
        src = config.UPLOADS / Path(body.upload_id).name
    elif body.path:
        src = Path(body.path.strip().strip('"'))
    else:
        raise HTTPException(400, "Fournir upload_id ou path")
    if not src.is_file():
        raise HTTPException(404, f"Fichier introuvable : {src}")
    opts = dict(body.options)
    if not opts.get("style"):
        # preset de sous-titres choisi dans les options (vide = charte graphique)
        opts["style"] = style_presets.get(opts.get("style_preset") or "", load_brand())
    return jobs.create(src, body.name or src.name, opts)


@app.get("/api/jobs")
def list_jobs():
    return sorted(
        ({k: j[k] for k in ("id", "name", "status", "step", "progress", "created")} | {"n_clips": len(j["clips"]), "resumable": jobs.can_resume(j)}
         for j in jobs.jobs.values()),
        key=lambda j: -j["created"],
    )


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = jobs.jobs.get(job_id)
    if not job:
        raise HTTPException(404)
    ahead, current = jobs.queue_ahead(job_id)
    return {**job, "queue_ahead": ahead, "queue_current": current, "resumable": jobs.can_resume(job)}


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: str):
    jobs.delete(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    if job_id not in jobs.jobs:
        raise HTTPException(404)
    jobs.cancel(job_id)
    return {"ok": True}


@app.post("/api/jobs/{job_id}/resume")
def resume_job(job_id: str):
    if job_id not in jobs.jobs:
        raise HTTPException(404)
    return jobs.resume(job_id)


@app.post("/api/jobs/{job_id}/open")
def open_folder(job_id: str):
    """Ouvre le dossier des clips dans l'explorateur (logiciel local)."""
    folder = config.JOBS / Path(job_id).name / "clips"
    if not folder.is_dir():
        raise HTTPException(404, "Aucun clip rendu pour l'instant")
    if os.name == "nt":
        os.startfile(folder)  # noqa: S606
    else:
        import subprocess

        subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])
    return {"ok": True}


class RenderIn(BaseModel):
    start: float | None = None
    end: float | None = None
    title: str | None = None
    hook_text: str | None = None
    keywords: list[str] | None = None
    description: str | None = None
    teaser: bool | None = None
    layout: str | None = None
    style: dict | None = None


@app.post("/api/jobs/{job_id}/clips/{index}/render")
def rerender(job_id: str, index: int, body: RenderIn):
    job = jobs.jobs.get(job_id)
    if not job or index >= len(job["clips"]):
        raise HTTPException(404)
    if body.start is not None and body.end is not None and body.end - body.start < 3:
        raise HTTPException(400, "Clip trop court")
    return jobs.rerender(job_id, index, body.model_dump())


# --------------------------------------------------------------------------- charte graphique


def load_brand() -> dict:
    saved = json.loads(BRAND_FILE.read_text(encoding="utf-8")) if BRAND_FILE.exists() else {}
    return CaptionStyle.from_dict(saved).to_dict()  # complète avec les nouveaux réglages par défaut


@app.get("/api/brand")
def get_brand():
    return load_brand()


@app.put("/api/brand")
def put_brand(style: dict):
    clean = CaptionStyle.from_dict(style).to_dict()
    BRAND_FILE.write_text(json.dumps(clean, indent=1), encoding="utf-8")
    return clean


class PresetIn(BaseModel):
    label: str
    style: dict


@app.get("/api/style-presets")
def get_style_presets():
    return style_presets.list_presets(load_brand())


@app.post("/api/style-presets")
def save_style_preset(body: PresetIn):
    return {"id": style_presets.save(body.label, body.style)}


@app.delete("/api/style-presets/{pid}")
def delete_style_preset(pid: str):
    style_presets.delete(pid)
    return {"ok": True}


@app.post("/api/brand/preview")
def brand_preview(style: dict):
    return FileResponse(preview.render_preview(style), media_type="video/mp4")


@app.get("/api/fonts")
def fonts():
    return {
        "fonts": [{"id": f["id"], "label": f["label"]} for f in available_fonts()],
        "presets": PRESETS,
        "default": next((f["label"] for f in available_fonts() if f["path"] == resolve_font("")[0]), ""),
    }


@app.get("/api/fonts/{font_id}/sample.png")
def font_sample(font_id: str):
    if font_id not in {f["id"] for f in available_fonts()}:
        raise HTTPException(404, "Police inconnue")
    return FileResponse(preview.font_sample(font_id), media_type="image/png")


# --------------------------------------------------------------------------- publication


@app.get("/api/platforms")
def platforms():
    return social.platforms_status()


class SocialSettingsIn(BaseModel):
    youtube_tags: list[str] | str | None = None
    tiktok_tags: list[str] | str | None = None
    instagram_tags: list[str] | str | None = None
    tiktok_music: bool | None = None
    tiktok_music_db: float | None = None


@app.get("/api/social-settings")
def get_social_settings():
    return social.load_settings()


@app.put("/api/social-settings")
def put_social_settings(body: SocialSettingsIn):
    return social.save_settings(body.model_dump(exclude_none=True))


# ---------------------------------------------------------------- comptes (plusieurs chaînes YouTube / comptes TikTok)
_connect_state: dict[str, dict] = {}  # id du compte → {"state": idle|running|done|error, "error": ""}


class AccountIn(BaseModel):
    platform: str
    label: str = ""


class RenameIn(BaseModel):
    label: str


def _start_connect(acc: dict) -> dict:
    from . import tiktok

    pub = social.PUBLISHERS[acc["platform"]]
    if not tiktok.installed():
        raise HTTPException(400, "Playwright n'est pas installé : lancez « .venv\\Scripts\\pip install playwright ».")
    st = _connect_state.setdefault(acc["id"], {"state": "idle", "error": ""})
    if st["state"] != "running":
        def run():
            st.update(state="running", error="")
            try:
                pub.connect(acc["id"])
                st.update(state="done")
            except Exception as exc:  # noqa: BLE001
                st.update(state="error", error=str(exc))

        threading.Thread(target=run, daemon=True).start()
    if acc["platform"] == "youtube":
        msg = (f"Une fenêtre Chrome s'ouvre sur YouTube Studio : connectez-vous au compte Google de la chaîne "
               f"« {acc['label']} » (choisissez la bonne chaîne s'il y en a plusieurs). Elle se fermera toute seule.")
    elif acc["platform"] == "instagram":
        msg = (f"Une fenêtre Chrome s'ouvre sur Meta Business Suite : connectez-vous avec le compte Facebook qui gère "
               f"l'Instagram « {acc['label']} ». Elle se fermera toute seule.")
    else:
        msg = f"Une fenêtre Chrome s'ouvre : connectez-vous au compte TikTok « {acc['label']} ». Elle se fermera toute seule."
    return {"ok": True, "account": acc, "message": msg}


@app.post("/api/accounts")
def add_account(body: AccountIn):
    """Ajoute un compte puis lance sa connexion (page Google ou fenêtre Chrome TikTok)."""
    try:
        acc = accounts.add(body.platform, body.label)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    try:
        return _start_connect(acc)
    except HTTPException:
        accounts.remove(acc["id"])
        raise


@app.post("/api/accounts/{acc_id}/connect")
def reconnect_account(acc_id: str):
    acc = accounts.get(acc_id)
    if acc is None:
        raise HTTPException(404)
    return _start_connect(acc)


@app.get("/api/accounts/{acc_id}/connect")
def account_connect_status(acc_id: str):
    return _connect_state.get(acc_id, {"state": "idle", "error": ""})


@app.patch("/api/accounts/{acc_id}")
def rename_account(acc_id: str, body: RenameIn):
    try:
        return accounts.rename(acc_id, body.label)
    except KeyError:
        raise HTTPException(404) from None


@app.delete("/api/accounts/{acc_id}")
def delete_account(acc_id: str):
    """Déconnecte le compte (identifiants locaux supprimés). Ses publications en attente passent en erreur."""
    if accounts.get(acc_id) is None:
        raise HTTPException(404)
    if _connect_state.get(acc_id, {}).get("state") == "running":
        raise HTTPException(409, "Connexion en cours sur ce compte : attendez la fin.")
    accounts.remove(acc_id)
    scheduler.orphan(acc_id)
    return {"ok": True}


_tiktok_test: dict = {"state": "idle", "step": "", "result": None, "error": ""}


class TikTokTestIn(BaseModel):
    job_id: str
    account_id: str
    clip_index: int = 0
    when: str | None = None  # ISO local ; vide = demain 18:00


@app.post("/api/platforms/tiktok/test")
def tiktok_dry_run(body: TikTokTestIn):
    """Essai à blanc : remplit tout sur TikTok Studio (vidéo, légende, date) sans cliquer sur le bouton final."""
    from datetime import timedelta

    from . import tiktok

    job = jobs.jobs.get(body.job_id)
    if not job or body.clip_index >= len(job["clips"]) or job["clips"][body.clip_index].get("status") != "done":
        raise HTTPException(400, "Clip introuvable ou pas encore rendu")
    if (accounts.get(body.account_id) or {}).get("platform") != "tiktok":
        raise HTTPException(400, "Compte TikTok inconnu")
    if _tiktok_test["state"] == "running":
        raise HTTPException(409, "Un essai est déjà en cours")
    clip = job["clips"][body.clip_index]
    when = datetime.fromisoformat(body.when) if body.when else (datetime.now() + timedelta(days=1)).replace(hour=18, minute=0, second=0, microsecond=0)
    st = social.load_settings()
    post = {"music_db": st["tiktok_music_db"] if st["tiktok_music"] else None,
            "title": clip.get("title", ""), "description": social.caption(social.short_text(clip.get("description", "")), _platform_tags(clip)["tiktok"]),
            "scheduled_at": when.timestamp(),
            "account_id": body.account_id, "video_path": str(config.JOBS / job["id"] / "clips" / clip["video"])}

    def step(p: float, s: str) -> None:
        _tiktok_test["step"] = s

    def run():
        _tiktok_test.update(state="running", step="Démarrage…", result=None, error="")
        try:
            _tiktok_test.update(state="done", result=tiktok.publish(post, step, dry_run=True))
        except Exception as exc:  # noqa: BLE001
            _tiktok_test.update(state="error", error=str(exc))

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True}


@app.get("/api/platforms/tiktok/test")
def tiktok_dry_run_status():
    return _tiktok_test


class ScheduleIn(BaseModel):
    job_id: str
    clip_index: int
    platforms: list[str]  # cibles : « youtube:<compte> », « tiktok:<compte> », « tiktok » (à la main), « instagram »…
    when: str | None = None  # ISO local ; vide = maintenant
    title: str = ""
    description: str = ""
    privacy: str = "public"
    # hashtags complets par plateforme (champ de la fenêtre) ; absent = ceux du clip + ceux mémorisés
    youtube_tags: list[str] | None = None
    tiktok_tags: list[str] | None = None
    instagram_tags: list[str] | None = None


def _caption(clip: dict) -> str:
    """Description courte (deux phrases) + hashtags du clip."""
    return social.caption(social.short_text(clip.get("description", "")), clip.get("hashtags") or [])


def _platform_tags(clip: dict, extra: dict | None = None, clip_tags: bool = True) -> dict[str, list[str]]:
    """Hashtags par plateforme : ceux du clip (option) + ceux choisis pour YouTube / TikTok."""
    extra = extra if extra is not None else social.load_settings()
    own = list(clip.get("hashtags") or []) if clip_tags else []
    return {p: own + list(extra.get(f"{p}_tags") or []) for p in ("youtube", "tiktok", "instagram")} | {"": own}


MAX_TAGS = {"youtube": 15}  # au-delà de 15, YouTube ignore tous les hashtags de la description


def _targets(targets: list[str]) -> list[tuple[str, str]]:
    out = []
    for t in dict.fromkeys(targets):  # sans doublons, dans l'ordre
        try:
            out.append(social.parse_target(t))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None
    return out


def _schedule_clip(job: dict, index: int, targets: list[str], ts: float, title: str, description: str | None,
                   privacy: str, tags: dict[str, list[str]] | None = None) -> list[dict]:
    """description : texte sans hashtags (None = description courte du clip) ; tags : hashtags par plateforme."""
    if index >= len(job["clips"]):
        raise HTTPException(404)
    clip = job["clips"][index]
    if clip.get("status") != "done":
        raise HTTPException(400, f"Le clip {index + 1} n'est pas encore rendu")
    video = config.JOBS / job["id"] / "clips" / clip["video"]
    text = social.short_text(clip.get("description", "")) if description is None else description
    tags = tags or _platform_tags(clip)
    return [
        scheduler.add(
            job_id=job["id"], clip_index=index, video_path=str(video), platform=platform, account_id=acc_id,
            title=title or clip.get("title", ""), privacy=privacy, scheduled_at=ts,
            description=social.caption(text, tags.get(platform, tags[""]), MAX_TAGS.get(platform, 30)),
        )
        for platform, acc_id in _targets(targets)
    ]


@app.post("/api/schedule")
def schedule(body: ScheduleIn):
    job = jobs.jobs.get(body.job_id)
    if not job:
        raise HTTPException(404)
    ts = datetime.fromisoformat(body.when).timestamp() if body.when else datetime.now().timestamp()
    if body.clip_index >= len(job["clips"]):
        raise HTTPException(404)
    tags = _platform_tags(job["clips"][body.clip_index])
    if body.youtube_tags is not None:
        tags["youtube"] = body.youtube_tags
    if body.tiktok_tags is not None:
        tags["tiktok"] = body.tiktok_tags
    if body.instagram_tags is not None:
        tags["instagram"] = body.instagram_tags
    return _schedule_clip(job, body.clip_index, body.platforms, ts, body.title, body.description, body.privacy, tags)


class BatchItem(BaseModel):
    clip_index: int
    when: str  # ISO local
    job_id: str = ""  # projet du clip (programmation de plusieurs projets d'un coup)


class BatchIn(BaseModel):
    job_id: str = ""  # projet par défaut des clips
    platforms: list[str]
    items: list[BatchItem]
    privacy: str = "public"
    youtube_tags: list[str] | None = None  # ajoutés à tous les clips (et mémorisés)
    tiktok_tags: list[str] | None = None
    instagram_tags: list[str] | None = None
    clip_tags: bool = True  # garder aussi les hashtags propres à chaque clip


@app.post("/api/schedule/batch")
def schedule_batch(body: BatchIn):
    """Programme plusieurs clips d'un coup, d'un ou de plusieurs projets (dates calculées par l'interface)."""
    if not body.platforms:
        raise HTTPException(400, "Choisissez au moins une plateforme.")
    _targets(body.platforms)
    for it in body.items:  # tout vérifier avant d'enregistrer quoi que ce soit
        job = jobs.jobs.get(it.job_id or body.job_id)
        if not job:
            raise HTTPException(404, "Projet introuvable (supprimé ?)")
        if it.clip_index >= len(job["clips"]) or job["clips"][it.clip_index].get("status") != "done":
            raise HTTPException(400, f"Le clip {it.clip_index + 1} de « {job['name']} » n'est pas encore rendu")
    extra = social.save_settings({"youtube_tags": body.youtube_tags, "tiktok_tags": body.tiktok_tags,
                                  "instagram_tags": body.instagram_tags})
    posts = []
    for it in body.items:
        job = jobs.jobs[it.job_id or body.job_id]
        clip = job["clips"][it.clip_index]
        posts += _schedule_clip(job, it.clip_index, body.platforms, datetime.fromisoformat(it.when).timestamp(),
                                clip.get("title", ""), None, body.privacy, _platform_tags(clip, extra, body.clip_tags))
    return posts


class UploadIn(BaseModel):
    job_id: str
    platforms: list[str]
    clip_indexes: list[int]
    privacy: str = "public"


@app.post("/api/publish-now")
def upload_now(body: UploadIn):
    """Envoi immédiat de plusieurs clips : ils sont publiés un par un, la progression se lit via /api/schedule."""
    job = jobs.jobs.get(body.job_id)
    if not job:
        raise HTTPException(404)
    if not body.platforms or not body.clip_indexes:
        raise HTTPException(400, "Choisissez au moins un clip et une plateforme.")
    _targets(body.platforms)
    for i in body.clip_indexes:
        if i >= len(job["clips"]) or job["clips"][i].get("status") != "done":
            raise HTTPException(400, f"Le clip {i + 1} n'est pas encore rendu")
    now = datetime.now().timestamp()
    posts = []
    for k, i in enumerate(body.clip_indexes):
        clip = job["clips"][i]
        posts += _schedule_clip(job, i, body.platforms, now + k * 0.001, clip.get("title", ""), None, body.privacy)
    return posts


class IdsIn(BaseModel):
    ids: list[int]


@app.post("/api/schedule/publish")
def publish_many(body: IdsIn):
    scheduler.publish_many(body.ids)
    return {"ok": True}


@app.post("/api/schedule/retry")
def retry_posts(body: IdsIn):
    scheduler.retry(body.ids)
    return {"ok": True}


@app.post("/api/outbox/{platform}/open")
def open_outbox(platform: str):
    folder = config.OUTBOX / Path(platform).name
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        os.startfile(folder)  # noqa: S606
    return {"ok": True}


@app.get("/api/schedule")
def list_schedule():
    return scheduler.list()


@app.delete("/api/schedule/{pid}")
def delete_post(pid: int):
    scheduler.delete(pid)
    return {"ok": True}


@app.post("/api/schedule/{pid}/now")
def post_now(pid: int):
    scheduler.publish_now(pid)
    return {"ok": True}


PORT = int(os.environ.get("THESHORTER_PORT", "8765"))


def run() -> None:
    import uvicorn

    # pas de journal d'accès : l'interface interroge le serveur toutes les 1,5 s
    uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning", access_log=False)


if __name__ == "__main__":
    run()
