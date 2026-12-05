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

from . import config, preview, reframe, selector, social, style_presets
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
        ({k: j[k] for k in ("id", "name", "status", "step", "progress", "created")} | {"n_clips": len(j["clips"])}
         for j in jobs.jobs.values()),
        key=lambda j: -j["created"],
    )


@app.get("/api/jobs/{job_id}")
def get_job(job_id: str):
    job = jobs.jobs.get(job_id)
    if not job:
        raise HTTPException(404)
    ahead, current = jobs.queue_ahead(job_id)
    return {**job, "queue_ahead": ahead, "queue_current": current}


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


@app.post("/api/platforms/youtube/connect")
def connect_youtube():
    pub = social.PUBLISHERS["youtube"]
    if not pub.secret.exists():
        raise HTTPException(400, pub.help())
    threading.Thread(target=pub.connect, daemon=True).start()
    return {"ok": True, "message": "Une fenêtre d'autorisation Google va s'ouvrir dans votre navigateur."}


class ScheduleIn(BaseModel):
    job_id: str
    clip_index: int
    platforms: list[str]
    when: str | None = None  # ISO local ; vide = maintenant
    title: str = ""
    description: str = ""
    privacy: str = "public"


@app.post("/api/schedule")
def schedule(body: ScheduleIn):
    job = jobs.jobs.get(body.job_id)
    if not job or body.clip_index >= len(job["clips"]):
        raise HTTPException(404)
    clip = job["clips"][body.clip_index]
    if clip.get("status") != "done":
        raise HTTPException(400, "Le clip n'est pas encore rendu")
    video = config.JOBS / job["id"] / "clips" / clip["video"]
    ts = datetime.fromisoformat(body.when).timestamp() if body.when else datetime.now().timestamp()
    posts = []
    for p in body.platforms:
        if p not in social.PUBLISHERS:
            raise HTTPException(400, f"Plateforme inconnue : {p}")
        posts.append(scheduler.add(
            job_id=job["id"], clip_index=body.clip_index, video_path=str(video), platform=p,
            title=body.title or clip.get("title", ""), description=body.description, privacy=body.privacy,
            scheduled_at=ts,
        ))
    return posts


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
