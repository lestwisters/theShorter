"""Publication TikTok par automatisation du navigateur (Playwright + Chrome installé sur le PC).

TikTok n'ouvre son API de publication qu'aux applications validées : on pilote donc la page
officielle TikTok Studio, comme le ferait l'utilisateur.
- Connexion : l'utilisateur se connecte lui-même une fois dans une fenêtre Chrome dédiée ;
  la session est gardée dans data/credentials/tiktok_profile (jamais de mot de passe stocké).
- Publication : ouverture de la page d'envoi, dépôt du fichier, légende, bouton « Publier ».
  La fenêtre reste visible : si TikTok affiche une vérification, l'utilisateur la fait lui-même.
"""
from __future__ import annotations

import random
import re
from datetime import datetime
import threading
import time
from pathlib import Path

from . import accounts, config

# un profil Chrome par compte TikTok (voir app/accounts.py)
UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload?from=upload&lang=fr"
LOGIN_URL = "https://www.tiktok.com/login?lang=fr"
_lock = threading.Lock()  # un seul Chrome à la fois sur le profil


class NotInstalled(RuntimeError):
    pass


def installed() -> bool:
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    return True


def _launch(pw, acc_id: str, profile: Path | None = None):
    profile = profile or accounts.tiktok_profile(acc_id)
    profile.mkdir(parents=True, exist_ok=True)
    errors = []
    for channel in ("chrome", "msedge", None):  # navigateur déjà installé en priorité
        try:
            return pw.chromium.launch_persistent_context(
                str(profile), channel=channel, headless=False, viewport=None,
                args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
                ignore_default_args=["--enable-automation"],
            )
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{channel or 'chromium'} : {exc}")
    raise RuntimeError("Impossible d'ouvrir Chrome. " + " | ".join(e[:120] for e in errors))


def _logged_in(ctx) -> bool:
    return any(c["name"] == "sessionid" and c["value"] and "tiktok.com" in c["domain"] for c in ctx.cookies())


def connect(acc_id: str, timeout: float = 600) -> None:
    """Ouvre TikTok dans Chrome ; l'utilisateur se connecte lui-même. Se ferme une fois connecté."""
    if not installed():
        raise NotInstalled("Playwright n'est pas installé.")
    from playwright.sync_api import sync_playwright

    with _lock, sync_playwright() as pw:
        ctx = _launch(pw, acc_id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not _logged_in(ctx):
                page.goto(LOGIN_URL)
            end = time.time() + timeout
            while time.time() < end:
                try:
                    ok = _logged_in(ctx)
                except Exception:  # noqa: BLE001  (fenêtre fermée)
                    raise RuntimeError("Fenêtre TikTok fermée avant la fin de la connexion.") from None
                if ok:
                    accounts.tiktok_marker(acc_id).write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
                    page.goto(UPLOAD_URL)
                    page.wait_for_timeout(2500)
                    return
                if not ctx.pages:  # fenêtre fermée par l'utilisateur
                    break
                time.sleep(1)
            raise RuntimeError("Connexion TikTok non terminée.")
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


def _first(page, selectors: list[str], timeout: float = 0):
    """Premier sélecteur visible parmi une liste (la page TikTok change souvent)."""
    end = time.time() + timeout
    while True:
        for sel in selectors:
            loc = page.locator(sel).first
            try:
                if loc.count() and loc.is_visible():
                    return loc
            except Exception:  # noqa: BLE001
                pass
        if time.time() >= end:
            return None
        page.wait_for_timeout(500)


POST_BUTTONS = [
    'button[data-e2e="post_video_button"]',
    'button:has-text("Publier")',
    'button:has-text("Post")',
]
CONFIRM_BUTTONS = ['button:has-text("Publier maintenant")', 'button:has-text("Post now")']
CAPTCHA = ['#captcha-verify-container', '[id*="captcha"]', 'iframe[src*="captcha"]']


def _caption(post: dict) -> str:
    text = (post.get("description") or "").strip()
    title = (post.get("title") or "").strip()
    if title and title.lower() not in text.lower():
        text = f"{title}\n\n{text}" if text else title
    tags = " ".join(post.get("extra_tags") or [])
    if not tags:
        return text[:2150]
    room = 2150 - len(tags) - 2  # les hashtags globaux sont toujours gardés, le texte est raccourci si besoin
    return (f"{text[:room].rstrip()}\n\n{tags}" if text else tags)[:2150]


# --------------------------------------------------------------------------- programmation native TikTok
# TikTok Studio accepte une mise en ligne programmée entre 15 minutes et 10 jours à l'avance,
# par pas de 5 minutes. Au-delà de 10 jours, on attend d'entrer dans la fenêtre pour envoyer.
MIN_AHEAD = 20 * 60
MAX_AHEAD = 9.5 * 86400
LOGS = config.DATA / "logs"
SCHEDULE_CHOICES = [
    'label:has-text("Programmer")', 'label:has-text("Planifier")', 'label:has-text("Schedule")',
    'span:text-is("Programmer")', 'span:text-is("Planifier")', 'span:text-is("Schedule")',
    'input[type="radio"][value="schedule"]',
]
DISMISS = ['button:has-text("Autoriser")', 'button:has-text("Allow")', 'button:has-text("J\'ai compris")',
           'button:has-text("Got it")', 'button:has-text("OK")']


def upload_window(scheduled_at: float) -> float:
    """Moment à partir duquel on peut envoyer la vidéo à TikTok pour cette date."""
    return scheduled_at - MAX_AHEAD


def _snapshot(page, why: str, site: str = "tiktok") -> str:
    """Capture d'écran pour comprendre un échec (la page TikTok change souvent)."""
    try:
        LOGS.mkdir(parents=True, exist_ok=True)
        f = LOGS / f"{site}_{time.strftime('%Y%m%d_%H%M%S')}.png"
        page.screenshot(path=str(f), full_page=True)
        return f" (capture : {f})"
    except Exception:  # noqa: BLE001
        return ""




_MONTH_PREFIX = {"janv": 1, "jan": 1, "févr": 2, "fevr": 2, "feb": 2, "mars": 3, "mar": 3, "avr": 4, "apr": 4,
                 "mai": 5, "may": 5, "juin": 6, "jun": 6, "juil": 7, "jul": 7, "août": 8, "aout": 8, "aug": 8,
                 "sept": 9, "sep": 9, "oct": 10, "nov": 11, "déc": 12, "dec": 12}


def _month_index(word: str) -> int:
    w = word.lower().strip(". ")
    for pre in sorted(_MONTH_PREFIX, key=len, reverse=True):  # le plus long d'abord (juil ≠ juin)
        if w.startswith(pre):
            return _MONTH_PREFIX[pre]
    return 0


def _triggers(page):
    """(bouton date, bouton heure) de la section « Quand publier »."""
    t = page.locator('.schedule-picker [role="combobox"]')
    if t.count() < 2:
        return None, None
    return t.nth(0), t.nth(1)


def _read_schedule(page) -> tuple[str, str]:
    d, h = _triggers(page)
    if d is None:
        return "?", "?"
    return d.inner_text().strip(), h.inner_text().strip()


def _parse_date(txt: str):
    m = re.match(r"(\d{1,2})\s+(\S+)\s+(\d{4})", txt)
    if not m:
        return None
    return int(m.group(3)), _month_index(m.group(2)), int(m.group(1))


def _close_popup(page) -> None:
    page.keyboard.press("Escape")
    page.wait_for_timeout(300)
    if page.locator(".Dropdown__content").count() and page.locator(".Dropdown__content").first.is_visible():
        page.mouse.click(5, 300)  # clic à côté pour refermer
        page.wait_for_timeout(300)


def _set_schedule(page, when: datetime) -> None:
    choice = _first(page, SCHEDULE_CHOICES, timeout=15)
    if choice is None:
        raise RuntimeError("Option « Programmer » introuvable sur TikTok Studio" + _snapshot(page, "schedule"))
    choice.click()
    page.wait_for_timeout(1200)
    dlg = _first(page, DISMISS, timeout=2)  # première fois : TikTok peut demander une autorisation
    if dlg is not None:
        dlg.click()
        page.wait_for_timeout(800)
        if _triggers(page)[0] is None:
            choice = _first(page, SCHEDULE_CHOICES, timeout=3)
            if choice is not None:
                choice.click()
                page.wait_for_timeout(800)

    for _ in range(20):
        if _triggers(page)[0] is not None:
            break
        page.wait_for_timeout(500)
    date_btn, time_btn = _triggers(page)
    if date_btn is None:
        raise RuntimeError("Sélecteurs date/heure de TikTok introuvables" + _snapshot(page, "pickers"))

    # ---- date : calendrier, mois suivant si besoin
    date_btn.click()
    page.wait_for_timeout(700)
    for _ in range(3):
        head = page.locator(".DatePicker__titleMonth").first
        year = page.locator(".DatePicker__titleYear").first
        try:
            shown = (int(year.inner_text().strip()), _month_index(head.inner_text()))
        except Exception:  # noqa: BLE001
            break
        if shown >= (when.year, when.month):
            break
        page.locator(".DatePicker__header button").last.click()  # flèche « mois suivant »
        page.wait_for_timeout(500)
    days = page.locator("button.DatePicker__day").filter(has_text=re.compile(rf"^\s*{when.day}\s*$"))
    n = days.count()
    if n:
        # jours du mois précédent en tête (grands nombres), du mois suivant à la fin (petits nombres)
        days.nth(0 if when.day < 15 or n == 1 else n - 1).click()
        page.wait_for_timeout(500)
    _close_popup(page)

    # ---- heure : deux colonnes (heures, minutes)
    time_btn.click()
    page.wait_for_timeout(700)
    cols = page.locator(".TimePicker__column")
    if cols.count() >= 2:
        for col, val in ((0, f"{when.hour:02d}"), (1, f"{when.minute:02d}")):
            opt = cols.nth(col).locator("button.TimePicker__item").filter(has_text=re.compile(rf"^\s*{val}\s*$")).first
            if opt.count():
                opt.scroll_into_view_if_needed()
                opt.click()
                page.wait_for_timeout(400)
    _close_popup(page)

    # ---- vérification : on ne programme jamais si TikTok n'affiche pas la bonne date
    got_d, got_t = _read_schedule(page)
    want_t = f"{when.hour:02d}:{when.minute:02d}"
    if _parse_date(got_d) != (when.year, when.month, when.day) or got_t.zfill(5) != want_t:
        raise RuntimeError(f"TikTok affiche « {got_d} {got_t} » au lieu du {when:%d/%m/%Y} {want_t} : rien n'a été envoyé"
                           + _snapshot(page, "date"))


# --------------------------------------------------------------------------- musique
SOUNDS_BUTTON = ['button.editor-entrance:has-text("Sons")', 'button.editor-entrance:has-text("Sounds")']
SOUND_ADD = '[role="tabpanel"] button.Button__root--shape-rounded'  # « + » de chaque son de l'onglet « Pour toi »
VOLUME_DB = ['xpath=//div[contains(@class,"PropSettingGroup")][.//*[normalize-space()="Volume"]]//input',
             'xpath=//*[contains(@class,"PropSettingInput")][.//*[normalize-space()="dB"]]//input']


def _add_music(page, volume_db: float, progress) -> str:
    """Ajoute un son proposé par TikTok (onglet « Pour toi », choisi au hasard) au volume voulu, en dB.
    Retourne le nom du son. L'éditeur est refermé avec « Enregistrer » (rien n'est publié à ce stade)."""
    btn = _first(page, SOUNDS_BUTTON, timeout=20)
    if btn is None:
        raise RuntimeError("bouton « Sons » introuvable")
    btn.click()
    page.wait_for_timeout(2500)
    ok = _first(page, ['button:has-text("compris")', 'button:has-text("Got it")'], timeout=3)
    if ok is not None:
        ok.click()
        page.wait_for_timeout(800)
    adds = page.locator(SOUND_ADD)
    end = time.time() + 30
    while adds.count() == 0 and time.time() < end:
        page.wait_for_timeout(500)
    n = adds.count()
    if not n:
        raise RuntimeError("aucun son proposé par TikTok")
    k = random.randrange(min(n, 20))
    add = adds.nth(k)
    add.scroll_into_view_if_needed()
    row = add.evaluate("b => { let p = b; for (let i = 0; i < 5 && p; i++) { p = p.parentElement;"
                       " if ((p.innerText || '').trim().split('\\n').length >= 2) break; } return p ? p.innerText : ''; }")
    name = (row or "").strip().split("\n")[0][:80] or f"son n°{k + 1}"
    progress(0.2, f"Ajout du son « {name} »…")
    add.click()

    vol = _first(page, VOLUME_DB, timeout=15)
    if vol is None:
        raise RuntimeError("réglage du volume introuvable")
    want = f"{volume_db:g}"
    for _ in range(3):
        vol.click()
        page.keyboard.press("Control+A")
        page.keyboard.type(want)
        page.keyboard.press("Enter")
        page.wait_for_timeout(600)
        if vol.input_value().strip().replace(",", ".") in (want, f"{float(want):.1f}"):
            break
    else:
        raise RuntimeError(f"volume affiché « {vol.input_value()} dB » au lieu de {want} dB")

    page.keyboard.press("Tab")  # sort du champ de volume
    page.wait_for_timeout(500)
    saves = page.locator("button").filter(has_text=re.compile(r"^\s*(Enregistrer|Save)\s*$"))
    save = next((saves.nth(i) for i in range(saves.count()) if saves.nth(i).is_visible()), None)
    if save is None:
        raise RuntimeError("bouton « Enregistrer » de l'éditeur introuvable")
    save.click()
    end = time.time() + 120  # TikTok applique le montage (quelques secondes à une minute)
    while time.time() < end:
        if not page.locator(".SideModuleRenderBox__headerTitle").first.is_visible() and _first(page, SOUNDS_BUTTON) is not None:
            break
        page.wait_for_timeout(1000)
    else:
        raise RuntimeError("l'éditeur de sons ne s'est pas refermé" + _snapshot(page, "music_save"))
    page.wait_for_timeout(1500)
    return name


def _close_editor(page) -> None:
    """Abandonne le montage en cours (après un échec de l'ajout de musique)."""
    if _first(page, SOUNDS_BUTTON) is not None:
        return
    cancel = _first(page, ['button:text-is("Annuler")', 'button:text-is("Cancel")'], timeout=3)
    if cancel is not None:
        cancel.click()
        page.wait_for_timeout(1000)
        confirm = _first(page, ['button:has-text("Abandonner")', 'button:has-text("Discard")', 'button:has-text("Quitter")'], timeout=3)
        if confirm is not None:
            confirm.click()
            page.wait_for_timeout(1000)
    if _first(page, SOUNDS_BUTTON, timeout=10) is None:
        raise RuntimeError("l'éditeur de sons de TikTok est resté ouvert")


def publish(post: dict, progress, dry_run: bool = False) -> dict:
    acc_id = post["account_id"]
    """Envoie la vidéo sur TikTok Studio. Si la date est dans plus de 20 min, utilise « Programmer ».
    dry_run : va jusqu'au bouton final sans cliquer (pour vérifier que tout est bien rempli)."""
    if not installed():
        raise NotInstalled("Playwright n'est pas installé : TikTok ne peut pas être publié automatiquement.")
    from playwright.sync_api import sync_playwright

    ahead = post["scheduled_at"] - time.time()
    schedule = ahead > MIN_AHEAD
    when = datetime.fromtimestamp(post["scheduled_at"])
    if schedule:
        when = when.replace(second=0, microsecond=0)
        when = when.replace(minute=when.minute - when.minute % 5)  # TikTok : pas de 5 minutes

    with _lock, sync_playwright() as pw:
        progress(0.02, "Ouverture de TikTok dans Chrome…")
        ctx = _launch(pw, acc_id)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        try:
            page.goto(UPLOAD_URL, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(3000)
            if "login" in page.url or not _logged_in(ctx):
                accounts.tiktok_marker(acc_id).unlink(missing_ok=True)
                raise RuntimeError("Connexion TikTok expirée : cliquez sur « Connecter » TikTok dans l'onglet Planification.")

            progress(0.08, "Dépôt de la vidéo sur TikTok…")
            file_input = page.locator('input[type="file"]').first
            file_input.wait_for(state="attached", timeout=60000)
            file_input.set_input_files(post["video_path"])

            editor = _first(page, ['div[contenteditable="true"]'], timeout=90)
            if editor is None:
                raise RuntimeError("TikTok n'a pas affiché l'écran de publication" + _snapshot(page, "editor"))

            music, music_warning = "", ""
            if post.get("music_db") is not None:  # son proposé par TikTok, au hasard, sous la voix
                page.wait_for_timeout(2000)
                try:
                    music = _add_music(page, float(post["music_db"]), progress)
                except Exception as exc:  # noqa: BLE001  (la vidéo part quand même, sans musique)
                    music_warning = f"Musique non ajoutée : {exc}{_snapshot(page, 'music')}"
                    _close_editor(page)
                editor = _first(page, ['div[contenteditable="true"]'], timeout=30) or editor
            progress(0.25, "Ajout de la légende…")
            editor.click()
            page.keyboard.press("Control+A")
            page.keyboard.press("Delete")
            for part in re.split(r"(\s+)", _caption(post)):
                if not part:
                    continue
                if part.isspace():
                    for ch in part:
                        page.keyboard.press("Enter" if ch == "\n" else "Space")
                    continue
                page.keyboard.type(part, delay=8)
                if part.startswith(("#", "@")):  # ferme la liste de suggestions
                    page.wait_for_timeout(600)
                    page.keyboard.press("Escape")
            page.wait_for_timeout(500)

            if schedule:
                progress(0.35, f"Réglage de la date : {when:%d/%m/%Y à %H:%M}…")
                _set_schedule(page, when)

            progress(0.45, "Envoi de la vidéo à TikTok…")
            end = time.time() + 900
            button = None
            while time.time() < end:
                if _first(page, CAPTCHA):
                    progress(0.5, "TikTok demande une vérification : faites-la dans la fenêtre Chrome ouverte.")
                button = _first(page, POST_BUTTONS + ['button:has-text("Programmer")', 'button:has-text("Schedule")'])
                if button is not None and button.is_enabled() and button.get_attribute("aria-disabled") != "true" \
                        and button.get_attribute("data-disabled") != "true":
                    break
                m = re.search(r"(\d{1,3})\s?%", page.locator("body").inner_text()[:20000])
                if m:
                    progress(0.45 + 0.4 * int(m.group(1)) / 100, f"Envoi de la vidéo à TikTok : {m.group(1)} %")
                page.wait_for_timeout(1000)
            else:
                raise RuntimeError("L'envoi vers TikTok n'a pas abouti (délai dépassé)" + _snapshot(page, "upload"))

            if dry_run:
                shot = _snapshot(page, "dry")
                progress(1.0, "Essai à blanc terminé : tout est rempli, rien n'a été publié")
                page.wait_for_timeout(8000)  # laisse le temps de regarder la fenêtre
                return {"dry_run": True, "schedule": when.isoformat() if schedule else None, "capture": shot,
                        "music": music, "music_warning": music_warning,
                        "button": button.inner_text().strip(), "button_e2e": button.get_attribute("data-e2e"),
                        "caption": editor.inner_text()[:300], "scheduled_shown": " ".join(_read_schedule(page)) if schedule else ""}

            progress(0.9, "Programmation sur TikTok…" if schedule else "Publication…")
            button.click()
            # fenêtre de confirmation éventuelle (jamais le bouton principal, qui passe en chargement après le clic)
            confirm = _first(page, CONFIRM_BUTTONS + ['[role="dialog"] button:has-text("Programmer")',
                                                       '[role="dialog"] button:has-text("Schedule")'], timeout=4)
            if confirm is not None and confirm.get_attribute("data-e2e") != "post_video_button":
                try:
                    confirm.click(timeout=5000)
                except Exception:  # noqa: BLE001  (fenêtre déjà refermée)
                    pass

            end = time.time() + 120
            while time.time() < end:
                if "/tiktokstudio/content" in page.url or "/manage" in page.url:
                    break
                body = page.locator("body").inner_text()[:20000].lower()
                if any(k in body for k in ("a été publiée", "a été programmée", "has been uploaded", "has been scheduled",
                                           "est en cours de publication", "being uploaded")):
                    break
                if _first(page, CAPTCHA):
                    progress(0.92, "TikTok demande une vérification : faites-la dans la fenêtre Chrome ouverte.")
                page.wait_for_timeout(1000)
            else:
                raise RuntimeError("TikTok n'a pas affiché de confirmation après le clic final : la vidéo est peut-être "
                                   "déjà programmée. Vérifiez dans TikTok Studio avant de réessayer (risque de doublon)"
                                   + _snapshot(page, "confirm"))
            progress(1.0, "Programmé sur TikTok" if schedule else "Publié sur TikTok")
            page.wait_for_timeout(2000)
            out = {"url": "https://www.tiktok.com/tiktokstudio/content", "studio": "https://www.tiktok.com/tiktokstudio/content"}
            if music:
                out["music"] = music
            if music_warning:
                out["warning"] = music_warning
            if schedule:
                out["publish_at"] = when.timestamp()
            return out
        except Exception as exc:
            if "capture :" not in str(exc) and not isinstance(exc, NotInstalled):
                raise RuntimeError(f"{exc}{_snapshot(page, 'error')}") from None
            raise
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass
