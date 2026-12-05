"""Generate crisp vector-styled PNG & ICO icons for NovaIDM desktop app and browser extension."""

from __future__ import annotations

from pathlib import Path
from PIL import Image, ImageDraw


def render_icon(size: int) -> Image.Image:
    # Render at 4x for crisp supersampled anti-aliasing
    scale = 4
    s = size * scale
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Rounded square gradient background (deep indigo -> electric blue/cyan)
    pad = int(s * 0.06)
    radius = int(s * 0.24)
    grad = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    g_px = grad.load()
    for y in range(s):
        t = y / max(1, s - 1)
        r = int(28 + (79 - 28) * (1 - t) + (14 - 28) * t)
        g = int(42 + (70 - 42) * (1 - t) + (165 - 42) * t)
        b = int(180 + (229 - 180) * (1 - t) + (233 - 180) * t)
        for x in range(s):
            tx = x / max(1, s - 1)
            rr = min(255, int(r + tx * 20))
            gg = min(255, int(g + tx * 25))
            bb = min(255, int(b + tx * 15))
            g_px[x, y] = (rr, gg, bb, 255)

    mask = Image.new("L", (s, s), 0)
    mdraw = ImageDraw.Draw(mask)
    mdraw.rounded_rectangle([pad, pad, s - pad, s - pad], radius=radius, fill=255)
    img.paste(grad, (0, 0), mask)

    # Subtle glossy inner border
    draw.rounded_rectangle(
        [pad + scale, pad + scale, s - pad - scale, s - pad - scale],
        radius=max(2, radius - scale),
        outline=(255, 255, 255, 55),
        width=max(2, int(s * 0.02)),
    )

    # Bold downward download arrow
    cx = s // 2
    shaft_w = int(s * 0.16)
    shaft_top = int(s * 0.20)
    shaft_bot = int(s * 0.56)
    draw.rounded_rectangle(
        [cx - shaft_w // 2, shaft_top, cx + shaft_w // 2, shaft_bot],
        radius=max(2, int(s * 0.04)),
        fill=(255, 255, 255, 250),
    )

    head_w = int(s * 0.44)
    head_top = int(s * 0.46)
    head_tip = int(s * 0.72)
    draw.polygon(
        [
            (cx - head_w // 2, head_top),
            (cx + head_w // 2, head_top),
            (cx, head_tip),
        ],
        fill=(255, 255, 255, 250),
    )

    # Segmented IDM-style progress bar at bottom (3 colored segments)
    bar_y1 = int(s * 0.78)
    bar_y2 = int(s * 0.85)
    bar_left = int(s * 0.19)
    bar_right = int(s * 0.81)
    bar_w = bar_right - bar_left
    gap = int(s * 0.025)
    seg_w = (bar_w - gap * 2) // 3
    seg_colors = [
        (56, 239, 125, 255),
        (56, 189, 248, 255),
        (250, 204, 21, 255),
    ]
    for idx, col in enumerate(seg_colors):
        x1 = bar_left + idx * (seg_w + gap)
        x2 = x1 + seg_w
        draw.rounded_rectangle(
            [x1, bar_y1, x2, bar_y2],
            radius=max(2, int(s * 0.02)),
            fill=col,
        )

    # Small AI sparkle star at top-right
    sx = int(s * 0.77)
    sy = int(s * 0.24)
    sr = int(s * 0.095)
    sr_in = int(sr * 0.32)
    star = [
        (sx, sy - sr),
        (sx + sr_in, sy - sr_in),
        (sx + sr, sy),
        (sx + sr_in, sy + sr_in),
        (sx, sy + sr),
        (sx - sr_in, sy + sr_in),
        (sx - sr, sy),
        (sx - sr_in, sy - sr_in),
    ]
    draw.polygon(star, fill=(253, 224, 71, 255))

    return img.resize((size, size), Image.Resampling.LANCZOS)


def main() -> None:
    root = Path(__file__).resolve().parent
    assets_dir = root / "assets"
    ext_icons_dir = root / "extension" / "icons"
    assets_dir.mkdir(parents=True, exist_ok=True)
    ext_icons_dir.mkdir(parents=True, exist_ok=True)

    icon_256 = render_icon(256)
    icon_256.save(assets_dir / "icon.png")
    icon_256.save(
        assets_dir / "icon.ico",
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
    )

    for sz in (16, 32, 48, 128):
        render_icon(sz).save(ext_icons_dir / f"icon{sz}.png")

    print("Generated NovaIDM desktop & extension icons successfully.")


if __name__ == "__main__":
    main()
