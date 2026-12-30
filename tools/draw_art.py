"""Draws the app's icon and the cover picture on the About page, with plain shapes. No AI model is involved.

    python tools/draw_art.py
"""
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parent.parent / "studio" / "icon"
INK, PAPER, PINK = (20, 20, 26), (255, 255, 255), (216, 31, 102)


def rays(d, at, inner, outer, n, fill, seed, thin=0.35):
    r = random.Random(seed)
    for k in range(n):
        a, w = 2 * math.pi * (k + r.random() * 0.7) / n, math.pi / n * (thin + r.random() * thin)
        s = inner * (0.85 + r.random() * 0.5)
        d.polygon([(at[0] + s * math.cos(a), at[1] + s * math.sin(a)), (at[0] + outer * math.cos(a - w), at[1] + outer * math.sin(a - w)), (at[0] + outer * math.cos(a + w), at[1] + outer * math.sin(a + w))], fill=fill)


def burst(at, r1, r2, n, seed):
    r = random.Random(seed)
    return [(at[0] + (q := (r1 if k % 2 else r2 * (0.8 + 0.4 * r.random()))) * math.cos(math.pi * k / n), at[1] + q * math.sin(math.pi * k / n)) for k in range(2 * n)]


def icon(size=1024):
    n = size * 2
    u = n / 100
    im = Image.new("RGBA", (n, n))
    mask = Image.new("L", (n, n))
    ImageDraw.Draw(mask).rounded_rectangle((8 * u, 8 * u, 92 * u, 92 * u), 19 * u, fill=255)
    art = Image.new("RGB", (n, n), INK)
    d = ImageDraw.Draw(art)
    rays(d, (56 * u, 50 * u), 27 * u, 90 * u, 46, PAPER, 4)
    d.polygon(burst((56 * u, 50 * u), 26 * u, 36 * u, 13, 9), fill=INK)
    d.polygon(burst((56 * u, 50 * u), 22.5 * u, 31 * u, 13, 9), fill=PINK)
    d.polygon([(48.5 * u, 37 * u), (48.5 * u, 63 * u), (70 * u, 50 * u)], fill=PAPER)
    d.polygon([(8 * u, 8 * u), (27 * u, 8 * u), (20 * u, 92 * u), (8 * u, 92 * u)], fill=PAPER)
    d.line([(27 * u, 6 * u), (20 * u, 94 * u)], fill=INK, width=round(3.4 * u))
    for k in range(9):
        for m in range(3):
            q = (2.6 - m * 0.7) * u * (0.45 + k / 14)
            x, y = (11.6 + m * 4.6) * u, (18 + k * 8) * u
            d.ellipse((x - q / 2, y - q / 2, x + q / 2, y + q / 2), fill=INK)
    im.paste(art, (0, 0), mask)
    return im.resize((size, size), Image.LANCZOS)


def cover(w=1120, h=700):
    """A page of four panels: a moon over rooftops, speed lines, an impact, and a strip of film."""
    z = 2
    im = Image.new("RGB", (w * z, h * z), PAPER)
    d = ImageDraw.Draw(im)
    P = lambda *xy: [(x * z, y * z) for x, y in xy]

    def panel(shape, paint):
        layer, mask = Image.new("RGB", im.size, PAPER), Image.new("L", im.size)
        paint(ImageDraw.Draw(layer))
        ImageDraw.Draw(mask).polygon(P(*shape), fill=255)
        im.paste(layer, (0, 0), mask)
        d.line(P(*shape, shape[0], shape[1]), fill=INK, width=9 * z, joint="curve")

    def night(p):
        p.rectangle((0, 0, w * z, h * z), fill=INK)
        p.ellipse([v * z for v in (330, 46, 560, 276)], fill=PAPER)
        for y in range(0, 420, 13):
            for x in range((y // 13 % 2) * 6, 720, 13):
                q = max(0, (y - 120) / 300) * 4.4
                if q > 0.5:
                    p.ellipse([v * z for v in (x - q, y - q, x + q, y + q)], fill=(110, 110, 122))
        r, x = random.Random(3), 0
        while x < 720:
            b, t = r.randint(44, 92), r.randint(232, 330)
            p.rectangle([v * z for v in (x, t, x + b, 420)], fill=INK)
            for wy in range(t + 14, 412, 20):
                for wx in range(x + 9, x + b - 12, 17):
                    if r.random() < 0.4:
                        p.rectangle([v * z for v in (wx, wy, wx + 7, wy + 9)], fill=PAPER)
            x += b
        # someone in a long coat, with a wooden sword
        p.polygon(P((444, 128), (462, 122), (474, 136), (472, 156), (500, 178), (494, 214), (536, 268), (484, 256), (478, 306), (458, 306), (456, 262), (446, 306), (426, 306), (432, 240), (424, 182), (446, 160)), fill=INK)
        p.line(P((492, 196), (598, 118)), fill=INK, width=8 * z)

    def speed(p):
        r = random.Random(8)
        for _ in range(120):
            y, x, s = r.uniform(0, 420), r.uniform(560, 1000), r.uniform(120, 460)
            p.polygon(P((x, y - r.uniform(0.6, 3.6)), (x + s, y - 20), (x + s, y - 14)), fill=INK)
        p.polygon(P((690, 372), (1010, 60), (1040, 92), (732, 398)), fill=PINK)
        p.polygon(P((716, 366), (1016, 72), (1024, 80), (726, 376)), fill=PAPER)

    def hit(p):
        at = (300 * z, 552 * z)
        rays(p, at, 120 * z, 900 * z, 70, INK, 5)
        p.polygon(burst(at, 112 * z, 190 * z, 17, 2), fill=INK)
        p.polygon(burst(at, 94 * z, 162 * z, 17, 2), fill=PINK)
        p.polygon(burst(at, 52 * z, 90 * z, 12, 6), fill=PAPER)

    def film(p):
        p.rectangle((0, 0, w * z, h * z), fill=INK)
        for x in range(600, 1130, 34):
            for y in (438, 656):
                p.rounded_rectangle([v * z for v in (x, y, x + 19, y + 15)], 4 * z, fill=PAPER)
        for k in range(4):
            x = 612 + k * 126
            p.rectangle([v * z for v in (x, 470, x + 112, 638)], fill=PAPER)
            p.ellipse([v * z for v in (x + 24, 500 + k * 13, x + 66, 542 + k * 13)], fill=PINK)
            p.polygon(P((x, 638), (x, 606), (x + 40, 586 - k * 5), (x + 74, 610), (x + 112, 590 + k * 4), (x + 112, 638)), fill=INK)

    panel([(14, 14), (690, 14), (640, 392), (14, 392)], night)
    panel([(712, 14), (1106, 14), (1106, 392), (662, 392)], speed)
    panel([(14, 414), (560, 414), (590, 686), (14, 686)], hit)
    panel([(582, 414), (1106, 414), (1106, 686), (612, 686)], film)
    return im.resize((w, h), Image.LANCZOS)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    big = icon()
    big.resize((512, 512), Image.LANCZOS).save(OUT / "icon.png", optimize=True)
    big.save(OUT / "icon.icns")
    big.save(OUT / "icon.ico", sizes=[(s, s) for s in (16, 24, 32, 48, 64, 128, 256)])
    cover().quantize(64).save(OUT / "cover.png", optimize=True)
