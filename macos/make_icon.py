"""Dessine l'icône de l'app (macos/icon.png) et en fait FramePlaylists.icns.

    uv run python macos/make_icon.py

Deux tableaux empilés (la playlist) ; celui de devant montre un soleil sur l'eau.
"""
import subprocess
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

HERE = Path(__file__).resolve().parent
S = 4                      # dessin 4 fois trop grand puis réduit : bords lisses
INK, CREAM, SUN, SEA, BACK = "#18171d", "#f5f0e7", "#e4683f", "#27425f", "#8d8a96"


def px(*v):
    return [x * S for x in v]


def draw() -> Image.Image:
    im = Image.new("RGBA", (1024 * S, 1024 * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(px(100, 100, 924, 924), radius=186 * S, fill=INK)          # tuile au gabarit macOS
    d.rounded_rectangle(px(318, 262, 800, 590), radius=20 * S, outline=BACK, width=14 * S)  # tableau de derrière
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle(px(232, 362, 742, 742), radius=22 * S, fill=(0, 0, 0, 150))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18 * S)))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(px(224, 340, 734, 720), radius=22 * S, fill=CREAM)          # cadre du tableau de devant
    x0, y0, x1, y1 = 252, 368, 706, 692                                            # la toile
    d.rectangle(px(x0, y0, x1, y1), fill="#f9d9b0")
    horizon = 588
    d.pieslice(px(479 - 92, horizon - 92, 479 + 92, horizon + 92), 180, 360, fill=SUN)
    d.rectangle(px(x0, horizon, x1, y1), fill=SEA)
    for y, a, b in ((618, 430, 528), (646, 452, 506)):                             # reflets
        d.rounded_rectangle(px(a, y, b, y + 9), radius=5 * S, fill=SUN)
    return im.resize((1024, 1024), Image.LANCZOS)


def main() -> None:
    icon = draw()
    icon.save(HERE / "icon.png")
    with tempfile.TemporaryDirectory() as tmp:
        iconset = Path(tmp) / "FramePlaylists.iconset"
        iconset.mkdir()
        for size in (16, 32, 128, 256, 512):
            icon.resize((size, size), Image.LANCZOS).save(iconset / f"icon_{size}x{size}.png")
            icon.resize((size * 2, size * 2), Image.LANCZOS).save(iconset / f"icon_{size}x{size}@2x.png")
        subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(HERE / "FramePlaylists.icns")], check=True)
    print("icône écrite :", HERE / "icon.png")


if __name__ == "__main__":
    main()
