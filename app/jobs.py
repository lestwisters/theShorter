"""File de traitement : transcription → sélection IA → recadrage → rendu, avec suivi de progression."""
from __future__ import annotations

import json
import queue
import shutil
import threading
import time
import traceback
import uuid
from pathlib import Path

from . import captions as cap
from . import config, reframe, render, selector, transcribe
from .media import probe

DEFAULT_OPTIONS = {
    "n_clips": 5,  # maximum (moins si les passages ne sont pas assez bons) ; 0 = automatique
    "min_score": 0,
    "min_dur": 20,
    "max_dur": 60,
    "language": "",  # vide = détection automatique
    "whisper_model": config.WHISPER_MODEL,
    "use_ai": True,
    "instructions": "",
    "layout": "auto",  # auto | fill | fit
    "teaser": True,
    "resolution": 1080,
    "translate_to": "",
    "style": {},
}


class Cancelled(Exception):
    """Levée quand l'utilisateur annule un projet en cours."""


class JobManager:
    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self.lock = threading.RLock()
        self.q: "queue.Queue[tuple[str, str, dict]]" = queue.Queue()
        self.cancelled: set[str] = set()
        self.active: str | None = None
        self.waiting: set[str] = set()  # projets ayant un traitement complet en file
        pending = []
        for d in config.JOBS.iterdir():
            f = d / "job.json"
            if not f.exists():
                continue
            try:
                job = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            self.jobs[job["id"]] = job
            if job["status"] in ("queued", "running"):
                pending.append(job)
        # projets interrompus par une fermeture du logiciel : on les reprend dans l'ordre
        # (la transcription est en cache, les clips déjà rendus sont conservés)
        for job in sorted(pending, key=lambda j: j["created"]):
            job.update(status="queued", step="En file d'attente (reprise)")
            self._save(job)
            self._enqueue(job["id"], resume=True)
        threading.Thread(target=self._worker, daemon=True).start()

    # ------------------------------------------------------------------ persistance
    def _save(self, job: dict) -> None:
        d = config.JOBS / job["id"]
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(d / "job.json")

    def _update(self, job: dict, **kw) -> None:
        with self.lock:
            job.update(kw)
            job["updated"] = time.time()
            self._save(job)

    # ------------------------------------------------------------------ API
    def create(self, source: Path, name: str, options: dict) -> dict:
        opts = {**DEFAULT_OPTIONS, **{k: v for k, v in options.items() if v is not None}}
        job = {
            "id": uuid.uuid4().hex[:10],
            "name": name,
            "source": str(source),
            "options": opts,
            "status": "queued",
            "step": "En file d'attente",
            "progress": 0.0,
            "note": "",
            "error": "",
            "clips": [],
            "created": time.time(),
        }
        with self.lock:
            self.jobs[job["id"]] = job
            self._save(job)
        self._enqueue(job["id"])
        return job

    def _enqueue(self, job_id: str, resume: bool = False) -> None:
        self.waiting.add(job_id)
        self.q.put(("process", job_id, {"resume": resume}))

    def is_stalled(self, job: dict) -> bool:
        """Projet marqué en cours/en file mais que plus rien ne traite."""
        return job["status"] in ("queued", "running") and self.active != job["id"] and job["id"] not in self.waiting

    def can_resume(self, job: dict) -> bool:
        return job["status"] in ("error", "cancelled") or self.is_stalled(job)

    def resume(self, job_id: str) -> dict:
        """Relance un projet interrompu (erreur, annulation, fermeture) en gardant transcription et clips rendus."""
        job = self.jobs[job_id]
        if not self.can_resume(job):
            return job
        with self.lock:
            for c in job["clips"]:
                if c.get("status") in ("cancelled", "error", "running"):
                    c["status"] = "queued"
        self._update(job, status="queued", step="En file d'attente (reprise)", error="")
        self.cancelled.discard(job_id)
        if job_id not in self.waiting:  # sinon le traitement déjà en file s'en charge
            self._enqueue(job_id, resume=True)
        return job

    def rerender(self, job_id: str, index: int, changes: dict) -> dict:
        job = self.jobs[job_id]
        clip = job["clips"][index]
        with self.lock:
            for k in ("start", "end", "title", "hook_text", "keywords", "description", "hashtags"):
                if k in changes and changes[k] is not None:
                    clip[k] = changes[k]
            if changes.get("teaser") is False:
                clip["teaser"] = None
            if changes.get("style") is not None:
                clip["style"] = changes["style"]
            if changes.get("layout") is not None:
                clip["layout_req"] = changes["layout"] or None  # "" = automatique
            clip["status"] = "queued"
            self._save(job)
        self.q.put(("render", job_id, {"index": index}))
        return clip

    def queue_ahead(self, job_id: str) -> tuple[int, str]:
        """Nombre de projets à traiter avant celui-ci, et nom du projet en cours."""
        job = self.jobs.get(job_id)
        if not job or job["status"] != "queued":
            return 0, ""
        ahead = [
            j for j in self.jobs.values()
            if j["id"] != job_id and (j["status"] == "running" or (j["status"] == "queued" and j["created"] < job["created"]))
        ]
        current = self.jobs.get(self.active or "")
        return len(ahead), (current["name"] if current else "")

    def cancel(self, job_id: str) -> None:
        job = self.jobs.get(job_id)
        if not job:
            return
        self.cancelled.add(job_id)  # le worker s'arrête au prochain point de contrôle
        if self.active != job_id:  # pas encore commencé : annulation immédiate
            with self.lock:
                for c in job["clips"]:
                    if c.get("status") in ("queued", "running"):
                        c["status"] = "cancelled"
            if job["status"] in ("queued", "running"):
                self._update(job, status="cancelled", step="Annulé")
            else:
                self._update(job)

    def _check_cancel(self, job: dict) -> None:
        if job["id"] in self.cancelled:
            raise Cancelled()

    def delete(self, job_id: str) -> None:
        self.cancel(job_id)
        with self.lock:
            self.jobs.pop(job_id, None)
        if self.active != job_id:
            shutil.rmtree(config.JOBS / job_id, ignore_errors=True)

    # ------------------------------------------------------------------ worker
    def _worker(self) -> None:
        while True:
            kind, job_id, args = self.q.get()
            if kind == "process":
                self.waiting.discard(job_id)
            job = self.jobs.get(job_id)
            if not job or job["id"] in self.cancelled:
                self.cancelled.discard(job_id)
                continue
            self.active = job_id
            try:
                if kind == "process":
                    self._process(job, resume=args.get("resume", False))
                else:
                    self._render_one(job, args["index"], standalone=True)
            except Cancelled:
                with self.lock:
                    for c in job["clips"]:
                        if c.get("status") in ("queued", "running"):
                            c["status"] = "cancelled"
                self._update(job, status="cancelled", step="Annulé")
            except Exception as exc:  # noqa: BLE001
                traceback.print_exc()
                self._update(job, status="error", error=str(exc))
            finally:
                self.active = None
                self.cancelled.discard(job_id)
                if job_id not in self.jobs:  # supprimé pendant le traitement
                    shutil.rmtree(config.JOBS / job_id, ignore_errors=True)

    def _process(self, job: dict, resume: bool = False) -> None:
        opts = job["options"]
        src = Path(job["source"])
        jdir = config.JOBS / job["id"]
        self._update(job, status="running", step="Analyse du fichier", progress=0.01)
        meta = probe(src)
        self._update(job, meta=meta)

        def tr_progress(p: float) -> None:
            self._check_cancel(job)
            self._update(job, progress=0.02 + 0.38 * p)

        self._update(job, step="Transcription (Whisper)", progress=0.02)
        tr = transcribe.transcribe(
            src, jdir / "transcript.json", opts["whisper_model"], opts["language"] or None, progress=tr_progress,
        )
        if not any(seg["words"] for seg in tr["segments"]):
            raise RuntimeError("Aucune parole détectée dans la vidéo.")
        self._check_cancel(job)

        if not (resume and job["clips"]):
            self._update(job, step="Sélection des meilleurs passages", progress=0.4, language=tr["language"])
            clips, note = selector.select_clips(
                tr, int(opts["n_clips"]), float(opts["min_dur"]), float(opts["max_dur"]),
                bool(opts["use_ai"]), opts.get("instructions", ""), int(opts.get("min_score") or 0),
            )
            if not clips:
                raise RuntimeError("Aucun passage exploitable trouvé (vidéo trop courte ?).")
            with self.lock:
                job["clips"] = []
                for c in clips:
                    d = c.to_dict()
                    if not opts.get("teaser", True):
                        d["teaser"] = None
                    d.update(status="queued", style=None, layout_req=None)
                    job["clips"].append(d)
            self._update(job, note=note, progress=0.45)

        n = len(job["clips"])
        for i, clip in enumerate(job["clips"]):
            self._check_cancel(job)
            if clip.get("status") == "done" and (jdir / "clips" / str(clip.get("video"))).exists():
                continue  # déjà rendu avant l'interruption
            self._update(job, step=f"Recadrage et rendu du clip {i + 1}/{n}")
            self._render_one(job, i, base=0.45 + 0.55 * i / n, span=0.55 / n)
        self._update(job, status="done", step="Terminé", progress=1.0)

    def _render_one(self, job: dict, index: int, base: float = 0.0, span: float = 0.0, standalone: bool = False) -> None:
        opts = job["options"]
        clip = job["clips"][index]
        src = Path(job["source"])
        jdir = config.JOBS / job["id"]
        meta = job.get("meta") or probe(src)
        tr = json.loads((jdir / "transcript.json").read_text(encoding="utf-8"))
        words = transcribe.all_words(tr)
        res = int(opts.get("resolution", 1080))
        out_size = (res, int(res * 16 / 9) // 2 * 2)
        style = cap.CaptionStyle.from_dict(clip.get("style") or opts.get("style"))

        with self.lock:
            clip["status"] = "running"
            clip["progress"] = 0.0
        self._update(job)

        crop_w = min(meta["width"], meta["height"] * out_size[0] / out_size[1])
        layout = clip.get("layout_req") or opts.get("layout", "auto")
        path = reframe.analyze(src, meta, [(clip["start"], clip["end"])], crop_w, layout=layout)
        clip["faces_found"] = path.faces_found
        clip["shots"] = [
            {"start": round(s.start, 2), "mode": s.mode, "reason": s.reason} for s in path.shots
        ]

        translations = None
        target = (opts.get("translate_to") or "").strip()
        if target and target.lower() != (tr.get("language") or "").lower():
            clip_words = [w for w in words if clip["start"] - 0.05 <= w["s"] and w["e"] <= clip["end"] + 0.05]
            chunks = cap.build_chunks(clip_words, style, clip.get("keywords", []), clip.get("emojis", {}))
            try:
                translations = selector.translate_lines([" ".join(w["w"] for w in c["words"]) for c in chunks], target)
            except Exception as exc:  # noqa: BLE001
                clip["warning"] = f"Traduction impossible : {exc}"

        def prog(p: float) -> None:
            self._check_cancel(job)
            clip["progress"] = p
            if standalone:
                self._update(job)
            else:
                self._update(job, progress=base + span * p)

        result = render.render_clip(
            src, meta, clip, words, path, style, jdir / "clips", f"clip_{index + 1:02d}",
            layout=layout,
            out_size=out_size, translations=translations, progress=prog,
        )
        with self.lock:
            clip.update(result)
            clip["status"] = "done"
            clip["progress"] = 1.0
            clip["version"] = int(clip.get("version", 0)) + 1
        self._update(job)
