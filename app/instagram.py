"""Publication Instagram (Reels) par Meta Business Suite, pilotée avec Playwright + Chrome du PC.

instagram.com n'a pas d'option « Programmer » : on passe par Meta Business Suite (business.facebook.com),
l'outil officiel de Meta, qui programme les Reels d'un compte Instagram professionnel relié à une page Facebook.
- Connexion : l'utilisateur se connecte lui-même une fois (Facebook) dans une fenêtre Chrome dédiée ;
  la session est gardée dans data/credentials/instagram_<id> (jamais de mot de passe stocké).
- Envoi : la vidéo est déposée dans l'éditeur de Reels, la légende remplie, la date choisie, puis « Programmer ».
  Ensuite c'est Meta qui met en ligne à l'heure prévue, même ordinateur éteint.
"""
from __future__ import annotations

import time

from . import accounts
from .tiktok import NotInstalled, _launch, _lock, installed

HOME_URL = "https://business.facebook.com/latest/home"
LOGIN_URL = "https://business.facebook.com/business/loginpage/"
COMPOSER_URL = "https://business.facebook.com/latest/reels_composer"


def _logged_in(ctx) -> bool:
    return any(c["name"] == "c_user" and c["value"] and "facebook.com" in c["domain"] for c in ctx.cookies())


def _launch_ig(pw, acc_id: str):
    return _launch(pw, acc_id, accounts.instagram_profile(acc_id))


def connect(acc_id: str, timeout: float = 600) -> None:
    """Ouvre Meta Business Suite dans Chrome ; l'utilisateur se connecte lui-même. Se ferme une fois connecté."""
    if not installed():
        raise NotInstalled("Playwright n'est pas installé.")
    from playwright.sync_api import sync_playwright

    with _lock, sync_playwright() as pw:
        ctx = _launch_ig(pw, acc_id)
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if not _logged_in(ctx):
                page.goto(LOGIN_URL)
            end = time.time() + timeout
            while time.time() < end:
                try:
                    ok = _logged_in(ctx)
                except Exception:  # noqa: BLE001  (fenêtre fermée)
                    raise RuntimeError("Fenêtre fermée avant la fin de la connexion.") from None
                if ok:
                    accounts.instagram_marker(acc_id).write_text(time.strftime("%Y-%m-%d %H:%M"), encoding="utf-8")
                    page.goto(HOME_URL)
                    page.wait_for_timeout(4000)
                    return
                if not ctx.pages:
                    break
                time.sleep(1)
            raise RuntimeError("Connexion à Meta Business Suite non terminée.")
        finally:
            try:
                ctx.close()
            except Exception:  # noqa: BLE001
                pass


# --------------------------------------------------------------------------- programmation
MIN_AHEAD = 20 * 60          # Meta demande au moins ~10 min d'avance : on garde de la marge
MAX_AHEAD = 28 * 86400       # Meta Business Suite : jusqu'à 29 jours


def upload_window(scheduled_at: float) -> float:
    """Moment à partir duquel on peut envoyer la vidéo à Meta pour cette date."""
    return scheduled_at - MAX_AHEAD


def publish(post: dict, progress, dry_run: bool = False) -> dict:
    raise RuntimeError("Programmation Instagram pas encore disponible.")
