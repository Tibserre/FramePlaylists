"""Construit « Frame Playlists.app ». À lancer via macos/build.sh, qui ajoute Sparkle et signe le bundle."""
import re
from pathlib import Path

from setuptools import setup

# la version vit à un seul endroit : src/frame_art/__init__.py
VERSION = re.search(r'__version__ = "(.+?)"', Path("../src/frame_art/__init__.py").read_text()).group(1)

setup(
    name="Frame Playlists",
    app=["launcher.py"],
    options={"py2app": {
        "iconfile": "FramePlaylists.icns",
        "packages": ["frame_art", "webview", "samsungtvws", "PIL", "pillow_heif", "websocket", "urllib3", "requests", "certifi"],
        "plist": {
            "CFBundleName": "Frame Playlists",
            "CFBundleDisplayName": "Frame Playlists",
            "CFBundleIdentifier": "io.github.tibserre.frameplaylists",
            "CFBundleShortVersionString": VERSION,
            "CFBundleVersion": VERSION,
            # Sparkle : flux des versions et clé publique EdDSA qui authentifie chaque mise à jour
            "SUFeedURL": "https://raw.githubusercontent.com/Tibserre/FramePlaylists/main/appcast.xml",
            "SUPublicEDKey": "9MmuufaAZHL0LJgtjmzySrSJAU3/84AFZwDxBQH2ljY=",
            "SUEnableAutomaticChecks": True,
            # sans langues déclarées, macOS croit l'app anglaise et Sparkle affiche sa fenêtre en anglais
            "CFBundleDevelopmentRegion": "fr",
            "CFBundleLocalizations": ["fr", "en"],
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "Frame Playlists envoie tes photos à ta Samsung The Frame sur le Wi-Fi.",
            "NSBonjourServices": ["_airplay._tcp"],
        },
    }},
)
