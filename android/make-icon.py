#!/usr/bin/env python3
"""Generate the Ultimate Flipper launcher icon at every density."""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
RES = ROOT / "res"

SIZES = {
    "mipmap-mdpi": 48,
    "mipmap-hdpi": 72,
    "mipmap-xhdpi": 96,
    "mipmap-xxhdpi": 144,
    "mipmap-xxxhdpi": 192,
}

BASE = 1024
RADIUS = 232


def font(size: int) -> ImageFont.FreeTypeFont:
    for path in (
        "/system/fonts/Roboto-Bold.ttf",
        "/system/fonts/RobotoCondensed-Bold.ttf",
        "/data/data/com.termux/files/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    ):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default(size=size)


def main() -> None:
    gradient = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    draw = ImageDraw.Draw(gradient)
    top = (94, 240, 152)
    bottom = (32, 176, 106)
    for y in range(BASE):
        t = y / (BASE - 1)
        color = tuple(int(top[i] * (1 - t) + bottom[i] * t) for i in range(3))
        draw.line([(0, y), (BASE, y)], fill=(*color, 255))

    mask = Image.new("L", (BASE, BASE), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [0, 0, BASE - 1, BASE - 1], radius=RADIUS, fill=255
    )

    icon = Image.new("RGBA", (BASE, BASE), (0, 0, 0, 0))
    icon.paste(gradient, (0, 0), mask)

    draw = ImageDraw.Draw(icon)
    f = font(640)
    text = "F"
    box = draw.textbbox((0, 0), text, font=f)
    w = box[2] - box[0]
    h = box[3] - box[1]
    draw.text(
        ((BASE - w) / 2 - box[0], (BASE - h) / 2 - box[1] - 18),
        text,
        font=f,
        fill=(4, 18, 10, 255),
    )

    # small flipper tick
    draw.rounded_rectangle(
        [BASE * 0.62, BASE * 0.24, BASE * 0.70, BASE * 0.70],
        radius=BASE * 0.04,
        fill=(4, 18, 10, 235),
    )

    icon.save(ROOT / "icon-512.png")
    icon.resize((512, 512), Image.LANCZOS).save(ROOT / "icon-512.png")

    for folder, size in SIZES.items():
        out = RES / folder
        out.mkdir(parents=True, exist_ok=True)
        icon.resize((size, size), Image.LANCZOS).save(out / "ic_launcher.png")
        print(f"{out / 'ic_launcher.png'}  {size}x{size}")


if __name__ == "__main__":
    main()
