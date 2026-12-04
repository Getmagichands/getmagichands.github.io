"""Draws the Magic Hands app icon (indigo-to-violet rounded square with a white MH) as a macOS iconset."""
import os, sys
from PIL import Image, ImageDraw, ImageFont

out = sys.argv[1]
os.makedirs(out, exist_ok=True)
S = 1024
grad = Image.new("RGB", (S, S))
px = grad.load()
a, b = (79, 70, 229), (168, 85, 247)
for y in range(S):
    for x in range(S):
        t = (x + y) / (2 * S)
        px[x, y] = tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((100, 100, 924, 924), radius=185, fill=255)
icon = Image.new("RGBA", (S, S), (0, 0, 0, 0))
icon.paste(grad, (0, 0), mask)
d = ImageDraw.Draw(icon)
font = None
for path, idx in (("/System/Library/Fonts/Helvetica.ttc", 1), ("/System/Library/Fonts/SFNS.ttf", 0)):
    try:
        font = ImageFont.truetype(path, 340, index=idx)
        break
    except Exception:
        pass
font = font or ImageFont.load_default(size=340)
d.text((S / 2, S / 2 + 10), "MH", fill="white", font=font, anchor="mm")
for size in (16, 32, 128, 256, 512):
    icon.resize((size, size), Image.LANCZOS).save(os.path.join(out, "icon_%dx%d.png" % (size, size)))
    icon.resize((size * 2, size * 2), Image.LANCZOS).save(os.path.join(out, "icon_%dx%d@2x.png" % (size, size)))
icon.save(os.path.join(out, "preview.png"))
