"""Construit « Frame Playlists.app » : cd macos && uv run python setup.py py2app"""
from setuptools import setup

setup(
    name="Frame Playlists",
    app=["launcher.py"],
    options={"py2app": {
        "iconfile": "FramePlaylists.icns",
        "packages": ["frame_art", "webview", "samsungtvws", "PIL", "pillow_heif", "websocket", "urllib3", "requests"],
        "plist": {
            "CFBundleName": "Frame Playlists",
            "CFBundleDisplayName": "Frame Playlists",
            "CFBundleIdentifier": "io.github.tibserre.frameplaylists",
            "CFBundleShortVersionString": "0.2.0",
            "LSMinimumSystemVersion": "13.0",
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "Frame Playlists envoie tes photos à ta Samsung The Frame sur le Wi-Fi.",
            "NSBonjourServices": ["_airplay._tcp"],
        },
    }},
)
