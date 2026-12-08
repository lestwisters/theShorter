"""Publication YouTube (Shorts) par YouTube Studio, piloté avec Playwright + Chrome du PC.

Pas d'API Google : pas de jeton OAuth ni de quota (l'API limitait à ~6 vidéos par jour).
- Connexion : l'utilisateur se connecte lui-même une fois à son compte Google dans une fenêtre Chrome
  dédiée ; la session est gardée dans data/credentials/youtube_<id> (jamais de mot de passe stocké).
- Envoi : boîte « Importer des vidéos » de YouTube Studio : fichier, titre, description, « pas conçue pour
  les enfants », visibilité ou « Programmer » à la date voulue. YouTube met en ligne tout seul ensuite.
"""
from __future__ import annotations

import re
import time
from datetime import datetime

from . import accounts
from .tiktok import NotInstalled, _first, _launch, _lock, _month_index, _snapshot, installed

STUDIO_URL = "https://studio.youtube.com/"

MIN_AHEAD = 20 * 60  # en dessous, on publie directement plutôt que de programmer

MONTHS_FR = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]
MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
DISMISS = ["#dismiss-button", "ytcp-warm-welcome-dialog #close-button", 'button[aria-label="Fermer"]',
           'ytcp-button:has-text("Ignorer")', 'ytcp-button:has-text("Dismiss")']


def _shot(page, why: str) -> str:
    return _snapshot(page, why, "youtube")


def _channel_id(url: str) -> str:
    m = re.search(r"studio\.youtube\.com/channel/(UC[\w-]+)", url or "")
    return m.group(1) if m else ""


def _launch_yt(pw, acc_id: str):
    return _launch(pw, acc_id, accounts.youtube_profile(acc_id))


def connect(acc_id: str, timeout: float = 600) -> None:
    """Ouvre YouTube Studio dans Chrome ; l'utilisateur se connecte lui-même. Se ferme une fois sur sa chaîne."""
    if not installed():
        raise NotInstalled("Playwright n'est pas installé.")
    from playwright.sync_api import sync_playwright

    with _lock, sync_playwright() as pw:
        ctx = _launch_yt(pw, acc_id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(STUDIO_URL)
            end = time.time() + timeout
            while time.time() < end:
                try:
                    url = page.url
                except Exception:  # noqa: BLE001  (fenêtre fermée)
                    raise RuntimeError("Fenêtre fermée avant la fin de la connexion.") from None
                cid = _channel_id(url)
                if cid:
                    accounts.youtube_marker(acc_id).write_text(cid, encoding="utf-8")
                    page.wait_for_timeout(2500)
                    return
                if "youtube.com/create_channel" in url or "/channel_switcher" in url:
                    pass  # l'utilisateur crée / choisit sa chaîne
                if not ctx.pages:
                    break
                time.sleep(1)
            raise RuntimeError("Connexion YouTube non terminée (aucune chaîne ouverte dans YouTube Studio).")
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


def _type_in(page, box, text: str) -> None:
    """Remplace le contenu d'une zone de texte de YouTube Studio (champ « contenteditable »)."""
    box.click()
    page.keyboard.press("Control+A")
    page.keyboard.press("Delete")
    for i, line in enumerate(text.split("\n")):
        if i:
            page.keyboard.press("Shift+Enter")
        if line:
            page.keyboard.insert_text(line)
    page.wait_for_timeout(300)


def _dismiss(page) -> None:
    for _ in range(3):
        b = _first(page, DISMISS)
        if b is None:
            return
        try:
            b.click()
        except Exception:  # noqa: BLE001
            return
        page.wait_for_timeout(600)


def _parse_shown_date(txt: str):
    """« 7 déc. 2026 » ou « Dec 7, 2026 » → (2026, 12, 7)."""
    m = re.match(r"\s*(\d{1,2})\s+(\S+)\s+(\d{4})", txt or "")
    if m:
        return int(m.group(3)), _month_index(m.group(2)), int(m.group(1))
    m = re.match(r"\s*(\S+)\s+(\d{1,2}),?\s+(\d{4})", txt or "")
    if m:
        return int(m.group(3)), _month_index(m.group(1)), int(m.group(2))
    return None


def _format_like(shown: str, when: datetime) -> str:
    """Écrit la date dans le même format que celui affiché par YouTube Studio (langue du compte)."""
    if re.match(r"\s*\d", shown or ""):
        return f"{when.day} {MONTHS_FR[when.month - 1]} {when.year}"
    return f"{MONTHS_EN[when.month - 1]} {when.day}, {when.year}"


def _set_schedule(page, when: datetime) -> None:
    exp = _first(page, ["#second-container-expand-button", "#schedule-radio-button"], timeout=15)
    if exp is None:
        raise RuntimeError("Option « Programmer » introuvable dans YouTube Studio" + _shot(page, "schedule"))
    exp.click()
    page.wait_for_timeout(1000)

    trigger = _first(page, ["#datepicker-trigger"], timeout=10)
    if trigger is None:
        raise RuntimeError("Choix de la date introuvable dans YouTube Studio" + _shot(page, "date"))
    trigger.click()
    page.wait_for_timeout(800)
    date_in = _first(page, ["ytcp-date-picker tp-yt-paper-input input", "ytcp-date-picker input"], timeout=10)
    if date_in is None:
        raise RuntimeError("Champ de date introuvable dans YouTube Studio" + _shot(page, "date"))
    date_in.fill(_format_like(date_in.input_value(), when))
    date_in.press("Enter")
    page.wait_for_timeout(800)

    time_in = _first(page, ["#time-of-day-container tp-yt-paper-input input", "#time-of-day-container input"], timeout=10)
    if time_in is None:
        raise RuntimeError("Champ d'heure introuvable dans YouTube Studio" + _shot(page, "time"))
    time_in.click()
    time_in.fill(f"{when.hour:02d}:{when.minute:02d}")
    time_in.press("Enter")
    page.wait_for_timeout(800)

    # vérification : on ne programme jamais si YouTube n'affiche pas la bonne date
    got_d = trigger.inner_text().strip()
    got_t = time_in.input_value().strip()
    if _parse_shown_date(got_d) != (when.year, when.month, when.day) or got_t.zfill(5)[:5] != f"{when.hour:02d}:{when.minute:02d}":
        raise RuntimeError(f"YouTube affiche « {got_d} {got_t} » au lieu du {when:%d/%m/%Y %H:%M} : rien n'a été envoyé"
                           + _shot(page, "date"))


UPLOADING = re.compile(r"(import|upload|envoi|mise en ligne)[^%\n]{0,40}?(\d{1,3})\s?%", re.I)
DAILY_LIMIT = ("limite quotidienne", "daily upload limit", "limite d'importation")


def publish(post: dict, progress, dry_run: bool = False) -> dict:
    """Envoie la vidéo dans YouTube Studio ; « Programmer » si la date est dans plus de 20 min.
    dry_run : va jusqu'au bouton final sans cliquer (vérification). Lève LimitReached si YouTube bloque les envois."""
    if not installed():
        raise NotInstalled("Playwright n'est pas installé : YouTube ne peut pas être publié automatiquement.")
    from playwright.sync_api import sync_playwright

    acc_id = post["account_id"]
    privacy = (post.get("privacy") or "public").lower()
    when = datetime.fromtimestamp(post["scheduled_at"]).replace(second=0, microsecond=0)
    schedule = privacy == "public" and post["scheduled_at"] - time.time() > MIN_AHEAD
    title = re.sub(r"[<>]", "", (post.get("title") or "Short").strip())[:100]
    description = re.sub(r"[<>]", "", post.get("description") or "")[:5000]

    with _lock, sync_playwright() as pw:
        progress(0.02, "Ouverture de YouTube Studio dans Chrome…")
        ctx = _launch_yt(pw, acc_id)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(STUDIO_URL, wait_until="domcontentloaded", timeout=60000)
            for _ in range(30):
                if _channel_id(page.url) or "accounts.google.com" in page.url:
                    break
                page.wait_for_timeout(1000)
            cid = _channel_id(page.url)
            if not cid:
                accounts.youtube_marker(acc_id).unlink(missing_ok=True)
                raise RuntimeError("Connexion YouTube expirée : cliquez sur « Reconnecter » dans l'onglet Planification.")
            page.goto(f"https://studio.youtube.com/channel/{cid}/videos/upload?d=ud", wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)
            _dismiss(page)

            progress(0.06, "Dépôt de la vidéo dans YouTube Studio…")
            file_input = page.locator('input[type="file"]').first
            try:
                file_input.wait_for(state="attached", timeout=20000)
            except Exception:  # noqa: BLE001  (la boîte d'import ne s'est pas ouverte : bouton « Créer »)
                btn = _first(page, ["#upload-icon", "#create-icon"], timeout=10)
                if btn is None:
                    raise RuntimeError("Bouton d'import introuvable dans YouTube Studio" + _shot(page, "upload")) from None
                btn.click()
                item = _first(page, ["#text-item-0", 'tp-yt-paper-item:has-text("Importer")', 'tp-yt-paper-item:has-text("Upload")'], timeout=5)
                if item is not None:
                    item.click()
                file_input.wait_for(state="attached", timeout=30000)
            file_input.set_input_files(post["video_path"])

            title_box = _first(page, ["#title-textarea #textbox", "ytcp-video-title #textbox"], timeout=90)
            if title_box is None:
                body = page.locator("body").inner_text()[:20000].lower()
                if any(k in body for k in DAILY_LIMIT):
                    raise LimitReached("YouTube : limite d'envoi quotidienne de la chaîne atteinte.")
                raise RuntimeError("YouTube Studio n'a pas affiché la fiche de la vidéo" + _shot(page, "details"))
            progress(0.15, "Titre et description…")
            _type_in(page, title_box, title)
            desc_box = _first(page, ["#description-textarea #textbox", "ytcp-video-description #textbox"], timeout=10)
            if desc_box is not None and description:
                _type_in(page, desc_box, description)

            kids = _first(page, ['tp-yt-paper-radio-button[name="VIDEO_MADE_FOR_KIDS_NOT_MFK"]'], timeout=15)
            if kids is None:
                raise RuntimeError("Option « Pas conçue pour les enfants » introuvable" + _shot(page, "kids"))
            kids.scroll_into_view_if_needed()
            kids.click()

            progress(0.2, "Étapes suivantes…")
            for _ in range(4):  # Détails → Éléments vidéo → Vérifications → Visibilité
                if _first(page, ['tp-yt-paper-radio-button[name="PUBLIC"]']):
                    break
                nxt = _first(page, ["#next-button"], timeout=10)
                if nxt is None:
                    break
                nxt.click()
                page.wait_for_timeout(1200)
            if _first(page, ['tp-yt-paper-radio-button[name="PUBLIC"]'], timeout=15) is None:
                raise RuntimeError("Étape « Visibilité » introuvable dans YouTube Studio" + _shot(page, "visibility"))

            if schedule:
                progress(0.25, f"Programmation : {when:%d/%m/%Y à %H:%M}…")
                _set_schedule(page, when)
            else:
                name = {"unlisted": "UNLISTED", "private": "PRIVATE"}.get(privacy, "PUBLIC")
                page.locator(f'tp-yt-paper-radio-button[name="{name}"]').first.click()
                page.wait_for_timeout(500)

            link = ""
            try:
                link = page.locator("a.ytcp-video-info, .video-url-fadeable a").first.get_attribute("href", timeout=5000) or ""
            except Exception:  # noqa: BLE001
                pass

            # on attend la fin de l'envoi avant de valider (fermer Chrome trop tôt couperait l'envoi)
            progress(0.3, "Envoi de la vidéo à YouTube…")
            end = time.time() + 1800
            while time.time() < end:
                label = " ".join(page.locator("ytcp-video-upload-progress, .progress-label").all_inner_texts())[:500]
                if any(k in label.lower() for k in DAILY_LIMIT):
                    raise LimitReached("YouTube : limite d'envoi quotidienne de la chaîne atteinte.")
                m = UPLOADING.search(label)
                if not m:
                    break
                progress(0.3 + 0.55 * int(m.group(2)) / 100, f"Envoi de la vidéo à YouTube : {m.group(2)} %")
                page.wait_for_timeout(1500)
            else:
                raise RuntimeError("L'envoi vers YouTube n'a pas abouti (délai dépassé)" + _shot(page, "upload"))

            done = _first(page, ["#done-button"], timeout=30)
            if done is None:
                raise RuntimeError("Bouton final introuvable dans YouTube Studio" + _shot(page, "done"))
            if dry_run:
                shot = _shot(page, "dry")
                progress(1.0, "Essai à blanc terminé : tout est rempli, rien n'a été publié")
                page.wait_for_timeout(8000)
                trig = page.locator("#datepicker-trigger").first
                return {"dry_run": True, "capture": shot, "button": done.inner_text().strip(), "link": link,
                        "title": title_box.inner_text()[:120], "schedule": when.isoformat() if schedule else None,
                        "scheduled_shown": (trig.inner_text().strip() + " " + page.locator("#time-of-day-container input").first.input_value())
                        if schedule else ""}

            progress(0.9, "Programmation sur YouTube…" if schedule else "Publication…")
            done.click()
            end = time.time() + 120
            while time.time() < end:
                warn = _first(page, ["ytcp-prechecks-warning-dialog #primary-action-button"])
                if warn is not None:  # « les vérifications ne sont pas terminées » → continuer quand même
                    warn.click()
                if _first(page, ["ytcp-video-share-dialog", "ytcp-uploads-still-processing-dialog"]):
                    break
                body = page.locator("body").inner_text()[:20000].lower()
                if any(k in body for k in ("vidéo programmée", "vidéo publiée", "video scheduled", "video published",
                                           "a été programmée", "a été publiée")):
                    break
                page.wait_for_timeout(1000)
            else:
                raise RuntimeError("YouTube n'a pas affiché de confirmation après le clic final : la vidéo est peut-être "
                                   "déjà en ligne ou programmée. Vérifiez dans YouTube Studio avant de réessayer (risque de doublon)"
                                   + _shot(page, "confirm"))
            progress(1.0, "Programmé sur YouTube" if schedule else "Publié sur YouTube")
            page.wait_for_timeout(1500)
            vid = (re.search(r"(?:shorts/|youtu\.be/|v=)([\w-]{6,})", link) or [None, ""])[1]
            out = {"url": link or f"https://studio.youtube.com/channel/{cid}/videos/short",
                   "studio": f"https://studio.youtube.com/video/{vid}/edit" if vid else f"https://studio.youtube.com/channel/{cid}/videos/short"}
            if schedule:
                out["publish_at"] = when.timestamp()
            return out
        except Exception as exc:
            if "capture :" not in str(exc) and not isinstance(exc, (NotInstalled, LimitReached)):
                raise RuntimeError(f"{exc}{_shot(page, 'error')}") from None
            raise
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


class LimitReached(RuntimeError):
    """YouTube refuse de nouveaux envois pour aujourd'hui (limite de la chaîne)."""
