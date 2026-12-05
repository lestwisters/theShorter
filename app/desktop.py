"""Lanceur « logiciel » : moteur local + fenêtre native (WebView2 sur Windows), sans navigateur.

Tout tourne sur la machine : le moteur écoute uniquement sur 127.0.0.1 et la fenêtre l'affiche.
Si le logiciel est déjà ouvert, une deuxième fenêtre se branche sur le moteur existant.
"""
from __future__ import annotations

import os
import socket
import threading
import time

import webview

from . import config

PORT = int(os.environ.get("THESHORTER_PORT", "8765"))
URL = f"http://127.0.0.1:{PORT}"
VIDEO_TYPES = ("Vidéos (*.mp4;*.mov;*.mkv;*.webm;*.avi;*.m4v)", "Tous les fichiers (*.*)")


def _engine_running() -> bool:
    try:
        with socket.create_connection(("127.0.0.1", PORT), timeout=0.3):
            return True
    except OSError:
        return False


class Bridge:
    """Fonctions natives appelables depuis l'interface (window.pywebview.api.*)."""

    # attribut « _ » : pywebview n'expose pas (et ne parcourt pas) les membres privés
    _window: webview.Window | None = None

    def pick_video(self) -> str:
        dialog = getattr(getattr(webview, "FileDialog", None), "OPEN", None) or webview.OPEN_DIALOG
        res = self._window.create_file_dialog(dialog, allow_multiple=False, file_types=VIDEO_TYPES)
        return res[0] if res else ""


def main() -> None:
    if not _engine_running():
        from .main import run

        threading.Thread(target=run, daemon=True).start()
        for _ in range(200):
            if _engine_running():
                break
            time.sleep(0.1)

    webview.settings["ALLOW_DOWNLOADS"] = True
    bridge = Bridge()
    bridge._window = webview.create_window(
        "theShorter", URL, js_api=bridge, width=1440, height=920, min_size=(1000, 680), background_color="#0d0f14",
    )
    webview.start(private_mode=False, storage_path=str(config.DATA / "webview"))


if __name__ == "__main__":
    main()
