"""Generate raster icon resources from the same geometry as the Qt app icon."""

from pathlib import Path
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
ICON_DIR = ROOT / "build" / "icons"
SIZE = 512
PURPLE = "#9146ff"

image = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
draw = ImageDraw.Draw(image)
draw.rounded_rectangle((16, 16, 496, 496), radius=112, fill=PURPLE)
draw.rounded_rectangle((104, 120, 408, 320), radius=48, fill="white")
draw.polygon([(168, 304), (168, 392), (264, 304)], fill="white")
for x in (184, 256, 328):
    draw.ellipse((x - 22, 202, x + 22, 246), fill=PURPLE)

ICON_DIR.mkdir(parents=True, exist_ok=True)
image.save(ICON_DIR / "icon.png")
image.save(
    ICON_DIR / "twitch-chat-recorder.ico",
    format="ICO",
    sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
)
