"""Render a short repo overview video (v2, 4 scenes, ~13 s) from a JSON spec.

Pipeline: Pillow (2x supersampled keyframes) -> raw RGB frames piped to ffmpeg (h264/yuv420p) -> MP4.
Usage:
  python render_overview.py --spec spec.json --out ../<repo>-overview.mp4 --poster ../<repo>-overview.png
  python render_overview.py --spec spec.json --out x --poster ../<repo>-overview.png --still 6.95
Brand image paths in the spec are resolved relative to the spec file (e.g. "../../../assets/logo.png").
"""

from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

W, H, FPS, SS = 1280, 720, 24, 2
FONT_DIR = Path("C:/Windows/Fonts")
FONTS = {
    "bold": ("segoeuib.ttf", "arialbd.ttf"),
    "regular": ("segoeui.ttf", "arial.ttf"),
    "light": ("segoeuisl.ttf", "segoeuil.ttf", "segoeui.ttf"),
    "mono": ("consola.ttf", "cour.ttf"),
    "monob": ("consolab.ttf", "courbd.ttf"),
}
_font_cache: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(kind: str, size: float) -> ImageFont.FreeTypeFont:
    key = (kind, int(round(size * SS)))
    if key not in _font_cache:
        for name in FONTS[kind]:
            path = FONT_DIR / name
            if path.exists():
                _font_cache[key] = ImageFont.truetype(str(path), key[1])
                break
        else:
            _font_cache[key] = ImageFont.load_default()
    return _font_cache[key]


def hexc(h: str, a: int = 255) -> tuple[int, int, int, int]:
    h = h.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def fade(color: tuple[int, ...], k: float) -> tuple[int, ...]:
    k = clamp(k)
    if len(color) == 3:
        return (*color, int(255 * k))
    return (*color[:3], int(color[3] * k))


def lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


def ease_out(k: float) -> float:
    k = clamp(k)
    return 1 - (1 - k) ** 3


def ease_in_out(k: float) -> float:
    k = clamp(k)
    return 0.5 - 0.5 * (1 - 2 * k) ** 2 if k < 0.5 else 0.5 + 0.5 * (2 * k - 2) ** 2


def seg(t: float, start: float, dur: float) -> float:
    return clamp((t - start) / dur) if dur > 0 else float(t >= start)


def mix(c1: str, c2: str, k: float) -> tuple[int, int, int, int]:
    a, b = hexc(c1), hexc(c2)
    return tuple(int(lerp(a[i], b[i], k)) for i in range(3)) + (255,)  # type: ignore[return-value]


class Canvas:
    def __init__(self, base: Image.Image):
        self.img = base.copy()
        self.d = ImageDraw.Draw(self.img, "RGBA")

    def rr(self, box, r, fill=None, outline=None, width=1.0):
        x0, y0, x1, y1 = box
        self.d.rounded_rectangle(
            [x0 * SS, y0 * SS, x1 * SS, y1 * SS], radius=r * SS, fill=fill, outline=outline,
            width=max(1, int(round(width * SS))),
        )

    def rect(self, box, fill=None, outline=None, width=1.0):
        x0, y0, x1, y1 = box
        self.d.rectangle([x0 * SS, y0 * SS, x1 * SS, y1 * SS], fill=fill, outline=outline,
                         width=max(1, int(round(width * SS))))

    def line(self, pts, fill, width=1.0):
        self.d.line([(x * SS, y * SS) for x, y in pts], fill=fill, width=max(1, int(round(width * SS))), joint="curve")

    def circle(self, cx, cy, r, fill=None, outline=None, width=1.0):
        self.d.ellipse([(cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS], fill=fill,
                       outline=outline, width=max(1, int(round(width * SS))))

    def arc(self, cx, cy, r, start, end, fill, width=2.0):
        self.d.arc([(cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS], start=start, end=end,
                   fill=fill, width=max(1, int(round(width * SS))))

    def text(self, x, y, s, kind, size, fill, anchor="la"):
        self.d.text((x * SS, y * SS), s, font=font(kind, size), fill=fill, anchor=anchor)

    def text_w(self, s, kind, size) -> float:
        return font(kind, size).getlength(s) / SS

    def wrap(self, s, kind, size, max_w) -> list[str]:
        out: list[str] = []
        for para in s.split("\n"):
            words, cur = para.split(), ""
            for w in words:
                trial = (cur + " " + w).strip()
                if self.text_w(trial, kind, size) <= max_w or not cur:
                    cur = trial
                else:
                    out.append(cur)
                    cur = w
            out.append(cur)
        return out

    def paragraph(self, x, y, s, kind, size, fill, max_w, line_h, anchor_first="la"):
        for i, ln in enumerate(self.wrap(s, kind, size, max_w)):
            self.text(x, y + i * line_h, ln, kind, size, fill, anchor=anchor_first)


def make_background(spec: dict) -> Image.Image:
    accent, accent2 = spec["accent"], spec["accent2"]
    bg = spec.get("bg", ["#0A101E", "#101B33"])
    w, h = W * SS, H * SS
    top, bot = hexc(bg[0]), hexc(bg[1])
    base = Image.new("RGB", (w, h), top[:3])
    px = base.load()
    for y in range(h):
        k = y / (h - 1)
        row = tuple(int(lerp(top[i], bot[i], k)) for i in range(3))
        for x in range(w):
            px[x, y] = row
    glow_w, glow_h = 160, 90
    for color, cx, cy, radius, strength in ((accent, 0.86, 0.10, 0.55, 0.24), (accent2, 0.10, 0.95, 0.50, 0.16)):
        gl = Image.new("RGB", (glow_w, glow_h), (0, 0, 0))
        gp = gl.load()
        c = hexc(color)
        for gy in range(glow_h):
            for gx in range(glow_w):
                dx = (gx / glow_w - cx) / radius
                dy = (gy / glow_h - cy) / radius
                d = (dx * dx + dy * dy) ** 0.5
                v = max(0.0, 1 - d) ** 2 * strength
                gp[gx, gy] = (int(c[0] * v), int(c[1] * v), int(c[2] * v))
        gl = gl.resize((w, h), Image.BICUBIC)
        base = ImageChops.add(base, gl)
    d = ImageDraw.Draw(base, "RGBA")
    step = 40 * SS
    for gy in range(step // 2, h, step):
        for gx in range(step // 2, w, step):
            d.ellipse([gx - 1, gy - 1, gx + 1, gy + 1], fill=(255, 255, 255, 14))
    return base


# --------------------------------------------------------------------------- brand tile
def _round_mask(size: tuple[int, int], radius: int) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size[0] - 1, size[1] - 1], radius=radius, fill=255)
    return m


def make_brand(spec: dict, base_dir: Path) -> dict:
    """Build the repo brand tile (RGBA, 2x pixels) plus layout metadata."""
    b = spec.get("brand", {})
    accent, accent2 = spec["accent"], spec["accent2"]
    kind = b.get("type", "monogram")
    if kind == "image":
        p = (base_dir / b["path"]).resolve()
        im = Image.open(p).convert("RGBA")
        if b.get("mode") == "mark":
            # crop away dark / transparent background, keep the mark itself
            mask = im.convert("RGB").convert("L").point(lambda v: 255 if v > 40 else 0)
            bbox = mask.getbbox() or im.getchannel("A").getbbox()
            if bbox:
                im = im.crop(bbox)
            inner = int(170 * SS)          # mark area inside a 224 tile
            scale = inner / max(im.size)
            im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
            T = 224 * SS
            tile = Image.new("RGBA", (T, T), (0, 0, 0, 0))
            face = Image.new("RGBA", (T, T), (255, 255, 255, 0))
            ImageDraw.Draw(face).rounded_rectangle([0, 0, T - 1, T - 1], radius=52 * SS, fill=(12, 20, 34, 255))
            tile = Image.alpha_composite(tile, face)
            tile.alpha_composite(im, ((T - im.width) // 2, (T - im.height) // 2))
            border = Image.new("RGBA", (T, T), (0, 0, 0, 0))
            ImageDraw.Draw(border).rounded_rectangle([1, 1, T - 2, T - 2], radius=52 * SS,
                                                     outline=fade(hexc(accent), 0.75), width=3 * SS)
            tile = Image.alpha_composite(tile, border)
            tile.putalpha(_round_mask((T, T), 52 * SS))
            return {"img": tile, "w": 224, "h": 224, "shape": "square"}
        # logo card: fit whole asset into a rounded card
        max_w, max_h = b.get("w", 372) * SS, b.get("h", 236) * SS
        scale = min(max_w / im.width, max_h / im.height)
        im = im.resize((max(1, int(im.width * scale)), max(1, int(im.height * scale))), Image.LANCZOS)
        pad = 10 * SS
        cw, ch = im.width + pad * 2, im.height + pad * 2
        card = Image.new("RGBA", (cw, ch), (0, 0, 0, 0))
        ImageDraw.Draw(card).rounded_rectangle([0, 0, cw - 1, ch - 1], radius=24 * SS,
                                               fill=hexc(b.get("card", "#0B1424"), 255),
                                               outline=fade(hexc(accent), 0.5), width=2 * SS)
        card.alpha_composite(im, (pad, pad))
        card.putalpha(_round_mask((cw, ch), 24 * SS))
        return {"img": card, "w": cw // SS, "h": ch // SS, "shape": "card"}

    # monogram tile: gradient rounded square with monogram + small sub label
    T = 224 * SS
    grad = Image.new("RGBA", (T, T), (0, 0, 0, 0))
    gpx = grad.load()
    c1, c2 = hexc(accent), hexc(accent2)
    for y in range(T):
        for x in range(T):
            k = clamp((x / T) * 0.45 + (y / T) * 0.55)
            gpx[x, y] = (int(lerp(c1[0], c2[0], k)), int(lerp(c1[1], c2[1], k)), int(lerp(c1[2], c2[2], k)), 255)
    tile = Image.new("RGBA", (T, T), (0, 0, 0, 0))
    tile.paste(grad, (0, 0), _round_mask((T, T), 52 * SS))
    d = ImageDraw.Draw(tile, "RGBA")
    text = b.get("text", "?")
    sub = b.get("sub", "")
    dark = (8, 16, 31, 255)
    # soft inner highlight ring
    d.rounded_rectangle([4 * SS, 4 * SS, T - 5 * SS, T - 5 * SS], radius=48 * SS, outline=(255, 255, 255, 70), width=2 * SS)
    tsize = b.get("size", 92)
    f = font("bold", tsize)
    while f.getlength(text) > T - 44 * SS and tsize > 30:
        tsize -= 2
        f = font("bold", tsize)
    cy = T // 2 - (14 * SS if sub else 0)
    d.text((T // 2, cy), text, font=f, fill=dark, anchor="mm")
    if sub:
        sf = font("monob", 22)
        d.text((T // 2, T - 44 * SS), sub, font=sf, fill=(8, 16, 31, 220), anchor="mm")
    return {"img": tile, "w": 224, "h": 224, "shape": "square"}


def deco_rings(c: Canvas, t: float, spec: dict, cy: float = 340, cx: float = 1000, k: float = 1.0, scale: float = 1.0):
    accent, accent2 = hexc(spec["accent"]), hexc(spec["accent2"])
    if k <= 0.01:
        return
    for i, (r, wdt, a) in enumerate(((230 * scale, 2.0, 28), (180 * scale, 1.5, 22), (130 * scale, 2.0, 18))):
        start = (t * (30 if i % 2 == 0 else -24) + i * 70) % 360
        c.arc(cx, cy, r, start, start + 170, fill=fade(accent, a * k), width=wdt)
        c.arc(cx, cy, r, start + 180, start + 235, fill=fade(accent2, a * k), width=wdt)
        c.circle(cx, cy, r, outline=fade((255, 255, 255), 0.05 * k), width=1.0)


def paste_brand(c: Canvas, brand: dict, cx: float, cy: float, k: float, dy: float = 0.0, glow: bool = True):
    """Composite the brand tile centred at (cx, cy) with alpha k."""
    if k <= 0.002:
        return
    img = brand["img"]
    w, h = img.size
    x = int(round(cx * SS - w / 2))
    y = int(round((cy + dy) * SS - h / 2))
    # soft accent glow behind tile
    if glow:
        gw, gh = w + 90 * SS, h + 90 * SS
        g = Image.new("RGBA", (gw, gh), (0, 0, 0, 0))
        gd = ImageDraw.Draw(g)
        ac = hexc(c_holder["accent"])
        gd.rounded_rectangle([45 * SS, 45 * SS, gw - 45 * SS, gh - 45 * SS], radius=60 * SS,
                             fill=(ac[0], ac[1], ac[2], int(70 * k)))
        g = g.filter(ImageFilter.GaussianBlur(26 * SS))
        c.img.alpha_composite(g, (x - 45 * SS, y - 45 * SS)) if c.img.mode == "RGBA" else c.img.paste(g, (x - 45 * SS, y - 45 * SS), g)
    src = img
    if k < 0.998:
        src = img.copy()
        src.putalpha(src.getchannel("A").point(lambda v: int(v * k)))
    if c.img.mode == "RGBA":
        c.img.alpha_composite(src, (x, y))
    else:
        c.img.paste(src, (x, y), src)


c_holder: dict = {}


# --------------------------------------------------------------------------- scenes
def scene_title(c: Canvas, lt: float, dur: float, spec: dict, brand: dict):
    s = spec["scenes"]["title"]
    accent, accent2 = spec["accent"], spec["accent2"]
    # brand on the right with rings
    bx = s.get("brand_cx", 1010)
    by = s.get("brand_cy", 336)
    kb = ease_out(seg(lt, 0.12, 0.65))
    bob = math.sin(lt * 1.6) * 4.0
    deco_rings(c, lt, spec, cx=bx, cy=by, k=seg(lt, 0.0, 0.6), scale=1.0 if brand["w"] < 300 else 1.08)
    paste_brand(c, brand, bx, by, kb, dy=(1 - kb) * 26 + bob)
    # kicker
    a = seg(lt, 0.0, 0.32)
    c.rr((64, 62, 76, 74), 3, fill=fade(hexc(accent), a))
    c.text(90, 56, s["kicker"], "monob", 17, fade(hexc(accent), a))
    # title lines (auto-fit to the left column)
    max_w = s.get("title_w", 760)
    y = 210
    for i, line in enumerate(s["lines"]):
        k = ease_out(seg(lt, 0.08 + i * 0.11, 0.6))
        col = hexc(accent if line.get("accent") else "#F8FAFC")
        size = line.get("size", 96)
        while size > 34 and c.text_w(line["text"], "bold", size) > max_w + (0 if i == 0 else 40):
            size -= 2
        c.text(60, y + (1 - k) * 40, line["text"], "bold", size, fade(col, k))
        y += size + 12
    # accent bar
    kb2 = ease_out(seg(lt, 0.42, 0.5))
    c.rr((66, y + 10, 66 + 150 * kb2, y + 16), 3, fill=mix("#FFFFFF", accent, 0.55))
    if kb2 > 0.05:
        c.rr((66 + 150 * kb2 + 10, y + 10, 66 + 150 * kb2 + 10 + 32 * kb2, y + 16), 3, fill=fade(hexc(accent2), kb2))
    # one-liner
    kt = ease_out(seg(lt, 0.5, 0.55))
    c.paragraph(66, y + 40 + (1 - kt) * 14, s["tagline"], "regular", s.get("tag_size", 24), fade(hexc("#CBD5E1"), kt),
                s.get("tag_w", 730), s.get("tag_size", 24) * 1.42)
    # footer
    kf = seg(lt, 0.85, 0.45)
    if s.get("footer"):
        c.text(64, 636, s["footer"], "mono", 17, fade(hexc("#7C8BA1"), kf))
    c.text(1216, 636, s.get("slug", spec["repo"]), "monob", 17, fade(hexc("#7C8BA1"), kf), anchor="ra")


def scene_pipeline(c: Canvas, lt: float, dur: float, spec: dict, brand: dict):
    s = spec["scenes"]["pipeline"]
    accent, accent2 = spec["accent"], spec["accent2"]
    k = ease_out(seg(lt, 0.0, 0.42))
    c.text(64, 58, s["kicker"], "monob", 17, fade(hexc(accent), k))
    c.text(62, 88 + (1 - k) * 14, s["heading"], "bold", 46, fade(hexc("#F8FAFC"), k))
    nodes = s["nodes"]
    n = len(nodes)
    gap = 34
    bw = (1152 - gap * (n - 1)) / n
    by, bh = 236, 158
    centers = [64 + i * (bw + gap) + bw / 2 for i in range(n)]
    t0, sweep = 0.65, dur - 1.55
    pp = ease_in_out(seg(lt, t0, sweep))
    packet_x = lerp(centers[0], centers[-1], pp)
    act_times = [t0 + sweep * (i / max(1, n - 1)) if n > 1 else t0 for i in range(n)]
    for i in range(n - 1):
        x0, x1 = 64 + i * (bw + gap) + bw, 64 + (i + 1) * (bw + gap)
        y = by + bh / 2
        ka = ease_out(seg(lt, 0.16 + i * 0.05, 0.35))
        c.line([(x0 + 6, y), (x1 - 8, y)], fade(hexc("#FFFFFF"), 0.16 * ka), 2.5)
        fill_to = clamp((packet_x - (x0 + 6)) / max(1.0, (x1 - 8) - (x0 + 6)))
        if fill_to > 0:
            c.line([(x0 + 6, y), (lerp(x0 + 6, x1 - 8, fill_to), y)], mix(accent, accent2, i / max(1, n - 2)), 3.0)
        c.line([(x1 - 16, y - 7), (x1 - 7, y), (x1 - 16, y + 7)], fade(hexc("#FFFFFF"), 0.34 * ka), 2.5)
    for i, nd in enumerate(nodes):
        x0 = 64 + i * (bw + gap)
        kn = ease_out(seg(lt, 0.1 + i * 0.06, 0.45))
        y_off = (1 - kn) * 16
        active = lt >= act_times[i] - 0.02
        pop = ease_out(seg(lt, act_times[i], 0.32)) if active else 0.0
        col = accent if i % 2 == 0 else accent2
        c.rr((x0, by + y_off, x0 + bw, by + bh + y_off), 18,
             fill=fade(hexc(col), (0.05 + 0.16 * pop) * kn) if active else fade(hexc("#FFFFFF"), 0.04 * kn),
             outline=fade(hexc(col), (0.35 + 0.65 * pop) * kn) if active else fade(hexc("#FFFFFF"), 0.14 * kn),
             width=1.4 + 1.0 * pop)
        c.text(x0 + 20, by + 16 + y_off, f"{i + 1:02d}", "monob", 17, fade(hexc(col) if active else hexc("#7C8BA1"), kn))
        ty = by + 48 + y_off
        for ln in c.wrap(nd["title"], "bold", 23, bw - 34):
            c.text(x0 + 20, ty, ln, "bold", 23, fade(hexc("#F8FAFC"), kn))
            ty += 29
        if nd.get("sub"):
            c.paragraph(x0 + 20, ty + 8, nd["sub"], "regular", 15, fade(hexc("#A8B6CA"), kn), bw - 36, 21)
    if lt >= t0 - 0.05 and lt < t0 + sweep + 0.15:
        dot_a = seg(lt, t0 - 0.05, 0.12) * (1 - seg(lt, t0 + sweep, 0.13))
        c.circle(packet_x, by + bh / 2, 17, fill=fade(hexc(accent), 0.16 * dot_a))
        c.circle(packet_x, by + bh / 2, 8, fill=fade(hexc("#FFFFFF"), 0.95 * dot_a))
        c.circle(packet_x, by + bh / 2, 4, fill=fade(hexc(accent), dot_a))
    captions = s.get("captions", [])
    if captions:
        idx = 0
        for i in range(n):
            if lt >= act_times[i] - 0.02:
                idx = min(i, len(captions) - 1)
        since = max(0.0, lt - (act_times[idx] - 0.02))
        ca = ease_out(seg(since, 0.0, 0.26))
        c.rr((64, 452, 68, 520), 2, fill=fade(hexc(captions[idx].get("color", accent)), ca))
        c.text(86, 448, f"STEP {idx + 1:02d} / {n:02d}", "monob", 16, fade(hexc(captions[idx].get("color", accent)), ca))
        c.paragraph(86, 474 + (1 - ca) * 10, captions[idx]["text"], "regular", 24, fade(hexc("#E6ECF5"), ca), 1090, 34)
    kf = ease_out(seg(lt, 0.5, 0.55))
    if s.get("footer"):
        c.text(64, 650, s["footer"], "mono", 17, fade(hexc("#7C8BA1"), kf))
    c.text(1216, 650, spec.get("pipeline_tag", "pipeline"), "monob", 17, fade(hexc("#7C8BA1"), kf), anchor="ra")


def scene_highlights(c: Canvas, lt: float, dur: float, spec: dict, brand: dict):
    s = spec["scenes"]["highlights"]
    accent, accent2 = spec["accent"], spec["accent2"]
    k = ease_out(seg(lt, 0.0, 0.42))
    c.text(64, 54, s["kicker"], "monob", 17, fade(hexc(accent), k))
    c.text(62, 82 + (1 - k) * 14, s["heading"], "bold", 42, fade(hexc("#F8FAFC"), k))
    # left: numbered highlight rows
    y = 192
    for i, it in enumerate(s["items"]):
        ki = ease_out(seg(lt, 0.12 + i * 0.15, 0.5))
        if ki <= 0.001:
            continue
        dx = (1 - ki) * -18
        col = accent if i % 2 == 0 else accent2
        c.rr((64 + dx, y + 2, 68 + dx, y + 62), 2, fill=fade(hexc(col), ki))
        c.text(84 + dx, y, f"0{i + 1}", "monob", 15, fade(hexc(col), ki))
        c.text(84 + dx, y + 22, it["title"], "bold", 24, fade(hexc("#F8FAFC"), ki))
        c.paragraph(84 + dx, y + 56, it["body"], "regular", 16.5, fade(hexc("#A8B6CA"), ki), 520, 23)
        y += 112 if len(it["body"]) > 52 else 96
    # right: terminal card with a couple of typed commands
    lines = s["lines"]
    tx0, ty0, tx1 = 690, 176, 1216
    ty1 = ty0 + 96 + 34 * len(lines)
    kt = ease_out(seg(lt, 0.18, 0.5))
    dy = (1 - kt) * 18
    c.rr((tx0, ty0 + dy, tx1, ty1 + dy), 18, fill=fade(hexc("#070C17"), 0.95 * kt),
         outline=fade(hexc("#FFFFFF"), 0.16 * kt), width=1.2)
    for j, colr in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        c.circle(tx0 + 26 + j * 20, ty0 + 24, 5.5, fill=fade(hexc(colr), 0.85 * kt))
    c.text((tx0 + tx1) / 2, ty0 + 15, s.get("terminal_title", "terminal"), "mono", 15.5, fade(hexc("#7C8BA1"), kt), anchor="ma")
    c.line([(tx0 + 1, ty0 + 46), (tx1 - 1, ty0 + 46)], fade(hexc("#FFFFFF"), 0.09 * kt), 1.0)
    plain = "".join(l["text"] for l in lines)
    total = max(1, len(plain))
    cps = total / max(0.5, (dur - 1.35))
    shown = int(clamp((lt - 0.38) * cps, 0, total))
    consumed = 0
    ly = ty0 + dy + 66
    for l in lines:
        txt = l["text"]
        take = int(clamp(shown - consumed, 0, len(txt)))
        line_start, line_end = consumed, consumed + len(txt)
        consumed = line_end
        kind = l.get("kind", "cmd")
        col = accent if kind == "cmd" else ("#E6ECF5" if kind == "out" else "#7C8BA1")
        cx = tx0 + 28
        if kind == "cmd":
            c.text(cx, ly, "$", "monob", 18.5, fade(hexc(accent2), kt))
            cx += 24
        elif kind == "out":
            cx += 24
        if take > 0:
            c.text(cx, ly, txt[:take], "monob" if kind == "cmd" else "mono", 18.5, fade(hexc(col), kt))
        if line_start <= shown <= line_end and shown < total and (shown > line_start or lt > 0.38):
            cur_x = cx + c.text_w(txt[:take], "monob" if kind == "cmd" else "mono", 18.5) + 3
            if int((lt - 0.3) * 2.2) % 2 == 0 or shown < total - 1:
                c.rect((cur_x, ly + 2, cur_x + 10, ly + 25), fill=fade(hexc(accent), 0.9 * kt))
        ly += 34
    # chips under the terminal
    cx, cy = tx0, ty1 + 30
    kc0 = ease_out(seg(lt, 0.5, 0.4))
    if s.get("chips_label"):
        c.text(cx, cy + 4, s["chips_label"], "monob", 13.5, fade(hexc("#7C8BA1"), kc0))
        cy += 30
    x = cx
    for i, chip in enumerate(s.get("chips", [])):
        kc = ease_out(seg(lt, 0.55 + i * 0.09, 0.4))
        if kc <= 0.001:
            continue
        w = c.text_w(chip, "bold", 18) + 46
        if x + w > 1216 and x > cx:
            x = cx
            cy += 50
        yy = cy + (1 - kc) * 10
        c.rr((x, yy, x + w, yy + 38), 19, fill=fade(hexc("#FFFFFF"), 0.06 * kc),
             outline=fade(hexc(accent), 0.5 * kc), width=1.2)
        c.circle(x + 19, yy + 19, 4, fill=fade(hexc(accent2 if i % 2 else accent), kc))
        c.text(x + 32, yy + 7, chip, "bold", 18, fade(hexc("#E6ECF5"), kc))
        x += w + 10
    if s.get("footer"):
        kf = ease_out(seg(lt, 0.9, 0.45))
        c.text(64, 654, s["footer"], "mono", 16, fade(hexc("#7C8BA1"), kf))


def scene_cta(c: Canvas, lt: float, dur: float, spec: dict, brand: dict):
    s = spec["scenes"]["cta"]
    accent, accent2 = spec["accent"], spec["accent2"]
    deco_rings(c, lt + 3, spec, cx=640, cy=368, k=0.5, scale=1.55)
    k = ease_out(seg(lt, 0.0, 0.45))
    # small brand tile above the heading (wider for logo cards so the wordmark stays legible)
    sw = 150 if brand["shape"] == "card" else 78
    sh = int(sw * brand["img"].size[1] / brand["img"].size[0])
    small = {"img": brand["img"].resize((sw * SS, sh * SS), Image.LANCZOS), "w": sw, "h": sh, "shape": brand["shape"]}
    paste_brand(c, small, 640, 170, k, dy=(1 - k) * 12, glow=False)
    c.text(640, 240, s["kicker"], "monob", 17, fade(hexc(accent), k), anchor="ma")
    ky = ease_out(seg(lt, 0.08, 0.5))
    hsize = s.get("size", 54)
    while hsize > 34 and c.text_w(s["heading"], "bold", hsize) > 1100:
        hsize -= 2
    c.text(640, 272 + (1 - ky) * 26, s["heading"], "bold", hsize, fade(hexc("#F8FAFC"), ky), anchor="ma")
    ks = ease_out(seg(lt, 0.26, 0.5))
    c.text(640, 272 + hsize + 26 + (1 - ks) * 10, s["sub"], "regular", 23, fade(hexc("#C4D0E0"), ks), anchor="ma")
    kb = ease_out(seg(lt, 0.42, 0.45))
    bw = c.text_w(s["button"], "bold", 24) + 72
    bx0, by0 = 640 - bw / 2, 452
    c.rr((bx0, by0, bx0 + bw, by0 + 58), 29, fill=fade(hexc(accent), 0.95 * kb), outline=fade(hexc("#FFFFFF"), 0.35 * kb), width=1.4)
    c.text(640, by0 + 13, s["button"], "bold", 24, fade(hexc("#08101F"), kb), anchor="ma")
    kf = ease_out(seg(lt, 0.62, 0.45))
    facts = s.get("facts", [])
    total_w = sum(c.text_w(f, "mono", 16) + 38 for f in facts) + 12 * max(0, len(facts) - 1)
    fx = 640 - total_w / 2
    for f in facts:
        w = c.text_w(f, "mono", 16) + 38
        c.rr((fx, 548, fx + w, 580), 16, fill=fade(hexc("#FFFFFF"), 0.05 * kf), outline=fade(hexc("#FFFFFF"), 0.16 * kf), width=1.0)
        c.text(fx + 19, 554, f, "mono", 16, fade(hexc("#A8B6CA"), kf))
        fx += w + 12


SCENES = {
    "title": scene_title,
    "pipeline": scene_pipeline,
    "highlights": scene_highlights,
    "cta": scene_cta,
}
ORDER = ["title", "pipeline", "highlights", "cta"]


def _scene_starts(spec: dict, order: list[str]):
    starts, acc = [], 0.0
    for k in order:
        starts.append(acc)
        acc += spec["durations"][k]
    return starts, acc


def build_frame(bg: Image.Image, spec: dict, brand: dict, t: float) -> Image.Image:
    order = spec.get("order", ORDER)
    durs = [spec["durations"][k] for k in order]
    total = sum(durs)
    xf = 0.26
    t = clamp(t, 0, total)
    starts, _ = _scene_starts(spec, order)
    idx = len(order) - 1
    for i, st in enumerate(starts):
        if t < st + durs[i]:
            idx = i
            break
    lt = t - starts[idx]
    remaining = durs[idx] - lt
    c = Canvas(bg)
    if remaining < xf and idx < len(order) - 1:
        SCENES[order[idx]](c, lt, durs[idx], spec, brand)
        c2 = Canvas(bg)
        SCENES[order[idx + 1]](c2, -(xf - remaining), durs[idx + 1], spec, brand)
        img = Image.blend(c.img, c2.img, ease_in_out(1 - remaining / xf))
    else:
        SCENES[order[idx]](c, lt, durs[idx], spec, brand)
        img = c.img
    return img.resize((W, H), Image.LANCZOS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--poster", required=True)
    ap.add_argument("--still", type=float, default=None, help="Render one frame at time T to --poster")
    ap.add_argument("--fps", type=int, default=FPS)
    args = ap.parse_args()

    spec_path = Path(args.spec).resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))
    c_holder["accent"] = spec["accent"]
    bg = make_background(spec)
    brand = make_brand(spec, spec_path.parent)
    order = spec.get("order", ORDER)
    starts, total = _scene_starts(spec, order)
    poster_t = spec.get("poster_time", starts[1] + spec["durations"][order[1]] - 0.72)
    if args.still is not None:
        Path(args.poster).parent.mkdir(parents=True, exist_ok=True)
        build_frame(bg, spec, brand, args.still).save(args.poster)
        print(f"still t={args.still} -> {args.poster}")
        return 0

    fps = args.fps
    nframes = int(round(total * fps))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    poster = Path(args.poster)
    poster.parent.mkdir(parents=True, exist_ok=True)
    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "20",
         "-pix_fmt", "yuv420p", "-profile:v", "high", "-movflags", "+faststart", str(out)],
        stdin=subprocess.PIPE,
    )
    assert ff.stdin is not None
    poster_idx = int(round(poster_t * fps))
    for i in range(nframes):
        t = i / fps
        frame = build_frame(bg, spec, brand, t)
        if i == poster_idx:
            frame.save(poster)
        ff.stdin.write(frame.tobytes())
        if i % 48 == 0:
            print(f"frame {i}/{nframes} ({t:.1f}s)", flush=True)
    ff.stdin.close()
    rc = ff.wait()
    print(f"ffmpeg exit={rc} frames={nframes} duration={total:.2f}s poster_t={poster_t:.2f} -> {out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
