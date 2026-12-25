"""Generate AppIcon.icns from vector-quality rounded blue-grey square + white open book."""
from pathlib import Path
import subprocess
import sys
from PIL import Image, ImageDraw

here = Path(__file__).resolve().parent
build_dir = here / "build-icon.iconset"
if build_dir.exists():
    subprocess.run(["rm", "-rf", str(build_dir)], check=True)
build_dir.mkdir(parents=True)

S = 1024
im = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(im)

# Rounded square with padding for macOS icon mask aesthetics
pad = int(S * 0.10)
size = S - 2 * pad
radius = int(size * 0.235)
d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=radius, fill=(91, 115, 139, 255))

# Draw open book at 4x supersampling for crisp strokes
scale = 4
w2, h2 = size * scale, size * scale
mask = Image.new("RGBA", (w2, h2), (0, 0, 0, 0))
md = ImageDraw.Draw(mask)
cx, cy = w2 / 2, h2 * 0.48
bw, bh = w2 * 0.64, h2 * 0.56
left, right = cx - bw / 2, cx + bw / 2
top, bot = cy - bh / 2, cy + bh / 2
lw = int(w2 * 0.064)


def curve(points, steps=40):
    out = []
    n = len(points) - 1
    for i in range(steps + 1):
        t = i / steps
        # cubic Bezier if 4 points else linear segments
        if n == 3:
            p0, p1, p2, p3 = points
            x = (1-t)**3*p0[0] + 3*(1-t)**2*t*p1[0] + 3*(1-t)*t**2*p2[0] + t**3*p3[0]
            y = (1-t)**3*p0[1] + 3*(1-t)**2*t*p1[1] + 3*(1-t)*t**2*p2[1] + t**3*p3[1]
        else:
            x = (1-t)*points[0][0] + t*points[1][0]
            y = (1-t)*points[0][1] + t*points[1][1]
        out.append((x, y))
    return out


# Left page outline
left_curve_top = curve([(cx, top + bh * 0.18), (cx - bw * 0.16, top - bh * 0.04), (left + bw * 0.16, top - bh * 0.08), (left, top - bh * 0.04)])
left_edge = curve([(left, top - bh * 0.04), (left, bot)], steps=8)
left_curve_bot = curve([(left, bot), (left + bw * 0.16, bot - bh * 0.05), (cx - bw * 0.16, bot - bh * 0.04), (cx, bot + bh * 0.12)])
path_l = left_curve_top + left_edge[1:] + left_curve_bot[1:]
md.line(path_l, fill=(255, 255, 255, 255), width=lw, joint="curve")

# Right page outline
right_curve_top = curve([(cx, top + bh * 0.18), (cx + bw * 0.16, top - bh * 0.04), (right - bw * 0.16, top - bh * 0.08), (right, top - bh * 0.04)])
right_edge = curve([(right, top - bh * 0.04), (right, bot)], steps=8)
right_curve_bot = curve([(right, bot), (right - bw * 0.16, bot - bh * 0.05), (cx + bw * 0.16, bot - bh * 0.04), (cx, bot + bh * 0.12)])
path_r = right_curve_top + right_edge[1:] + right_curve_bot[1:]
md.line(path_r, fill=(255, 255, 255, 255), width=lw, joint="curve")

# Spine line
md.line([(cx, top + bh * 0.18), (cx, bot + bh * 0.12)], fill=(255, 255, 255, 255), width=int(lw * 0.85))

mask = mask.resize((size, size), Image.Resampling.LANCZOS)
im.paste(mask, (pad, pad), mask)

sizes = [16, 32, 128, 256, 512]
for s in sizes:
    im.resize((s, s), Image.Resampling.LANCZOS).save(build_dir / f"icon_{s}x{s}.png")
    im.resize((s * 2, s * 2), Image.Resampling.LANCZOS).save(build_dir / f"icon_{s}x{s}@2x.png")

out_icns = here / "AppIcon.icns"
subprocess.run(["iconutil", "-c", "icns", str(build_dir), "-o", str(out_icns)], check=True)
subprocess.run(["rm", "-rf", str(build_dir)], check=True)
print("Generated", out_icns)
