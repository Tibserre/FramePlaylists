"""Mises à jour automatiques via Sparkle (https://sparkle-project.org), uniquement dans l'app empaquetée.

Sparkle.framework est copié dans le bundle par macos/setup.py ; le flux (SUFeedURL) et la clé publique
(SUPublicEDKey) sont dans l'Info.plist. Hors bundle (uv run), ce module ne fait rien.
"""
from __future__ import annotations

import sys

_controller = None


def start() -> None:
    """Appelé par pywebview une fois la fenêtre lancée. Toute erreur est avalée :
    l'app doit fonctionner même si Sparkle est absent ou cassé."""
    if not getattr(sys, "frozen", False):
        return
    try:
        import objc
        from Foundation import NSBundle
        from PyObjCTools import AppHelper

        path = NSBundle.mainBundle().privateFrameworksPath() + "/Sparkle.framework"
        objc.loadBundle("Sparkle", {}, bundle_path=path)
        cls = objc.lookUpClass("SPUStandardUpdaterController")

        def create():  # Sparkle exige le thread principal
            global _controller
            try:
                _controller = cls.alloc().initWithStartingUpdater_updaterDelegate_userDriverDelegate_(True, None, None)
                print("Sparkle prêt", file=sys.stderr)
            except Exception as e:
                print(f"Sparkle : {e}", file=sys.stderr)

        AppHelper.callAfter(create)
    except Exception as e:
        print(f"Sparkle indisponible : {e}", file=sys.stderr)


def available() -> bool:
    return _controller is not None


def check() -> None:
    """Vérification manuelle : Sparkle affiche lui-même sa fenêtre (à jour / nouvelle version)."""
    if _controller is None:
        return
    from PyObjCTools import AppHelper
    AppHelper.callAfter(_controller.checkForUpdates_, None)
