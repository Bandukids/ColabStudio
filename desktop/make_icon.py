"""Generate high-contrast ColabStudio desktop icon files (icon.png & icon.ico)."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

DESKTOP_DIR = Path(__file__).resolve().parent


def build_icon_image(size: int = 512) -> Image.Image:
    """Render a crisp rounded-square dark badge with emerald/cyan border and bolt."""
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    pad = max(2, int(size * 0.05))
    radius = int(size * 0.22)

    # Outer glowing emerald-cyan ring
    draw.rounded_rectangle(
        [pad, pad, size - pad, size - pad],
        radius=radius,
        fill=(11, 17, 32, 255),
        outline=(16, 185, 129, 255),
        width=max(2, int(size * 0.045)),
    )

    # Subtle inner sky accent frame
    inner_pad = pad + max(2, int(size * 0.045))
    inner_radius = max(4, radius - max(2, int(size * 0.04)))
    draw.rounded_rectangle(
        [inner_pad, inner_pad, size - inner_pad, size - inner_pad],
        radius=inner_radius,
        fill=(15, 23, 42, 255),
        outline=(56, 189, 248, 120),
        width=max(1, int(size * 0.015)),
    )

    # Bold geometric lightning bolt centered inside the card
    bolt = [
        (0.55 * size, 0.19 * size),
        (0.28 * size, 0.54 * size),
        (0.49 * size, 0.54 * size),
        (0.43 * size, 0.82 * size),
        (0.73 * size, 0.45 * size),
        (0.52 * size, 0.45 * size),
    ]
    draw.polygon(bolt, fill=(52, 211, 153, 255))

    # Bright top highlight facet on the bolt
    facet = [
        (0.55 * size, 0.19 * size),
        (0.28 * size, 0.54 * size),
        (0.49 * size, 0.54 * size),
        (0.52 * size, 0.45 * size),
    ]
    draw.polygon(facet, fill=(110, 231, 183, 255))
    return img


def generate_icons(out_dir: Path = DESKTOP_DIR) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    png_path = out_dir / "icon.png"
    ico_path = out_dir / "icon.ico"

    master = build_icon_image(512)
    master.resize((256, 256), Image.Resampling.LANCZOS).save(png_path, format="PNG")
    master.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )
    return png_path, ico_path


if __name__ == "__main__":
    png, ico = generate_icons()
    print(f"Generated: {png} & {ico}")
