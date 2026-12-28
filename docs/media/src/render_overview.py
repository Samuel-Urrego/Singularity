"""Render a short repo overview video from a JSON spec.

Pipeline: Pillow (2x supersampled keyframes) -> raw RGB frames piped to ffmpeg (h264) -> MP4.
Usage:  python render_overview.py --spec spec.json --out ../singularity-overview.mp4 --poster ../singularity-overview.png [--still 10.2]
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont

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


def fade(color: tuple[int, ...], k: float) -> tuple[int, ...]:
    k = clamp(k)
    if len(color) == 3:
        return (*color, int(255 * k))
    return (*color[:3], int(color[3] * k))


def lerp(a: float, b: float, k: float) -> float:
    return a + (b - a) * k


def clamp(v: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, v))


def ease_out(k: float) -> float:
    k = clamp(k)
    return 1 - (1 - k) ** 3


def ease_in_out(k: float) -> float:
    k = clamp(k)
    return 0.5 - 0.5 * (1 - 2 * k) ** 2 if k < 0.5 else 0.5 + 0.5 * (2 * k - 2) ** 2


def seg(t: float, start: float, dur: float) -> float:
    """Normalized progress of a segment starting at `start` lasting `dur`."""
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
            [x0 * SS, y0 * SS, x1 * SS, y1 * SS],
            radius=r * SS,
            fill=fill,
            outline=outline,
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
    """Static dark gradient with dot grid and accent glows, rendered at SS scale."""
    accent, accent2 = spec["accent"], spec["accent2"]
    w, h = W * SS, H * SS
    top, bot = hexc("#0A101E"), hexc("#101B33")
    base = Image.new("RGB", (w, h), top[:3])
    px = base.load()
    for y in range(h):
        k = y / (h - 1)
        row = tuple(int(lerp(top[i], bot[i], k)) for i in range(3))
        for x in range(w):
            px[x, y] = row
    # soft accent glows (coarse radial grids, upscaled)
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
        # additive blend so the glow lights up the gradient without clipping the grid
        base = ImageChops.add(base, gl)
    # dot grid
    d = ImageDraw.Draw(base, "RGBA")
    step = 40 * SS
    for gy in range(step // 2, h, step):
        for gx in range(step // 2, w, step):
            d.ellipse([gx - 1, gy - 1, gx + 1, gy + 1], fill=(255, 255, 255, 14))
    return base


def deco_rings(c: Canvas, t: float, spec: dict, cy: float = 340, cx: float = 1085, k: float = 1.0, scale: float = 1.0):
    accent, accent2 = hexc(spec["accent"]), hexc(spec["accent2"])
    if k <= 0.01:
        return
    for i, (r, wdt, a) in enumerate(((230 * scale, 2.0, 26), (180 * scale, 1.5, 20), (130 * scale, 2.0, 16))):
        start = (t * (28 if i % 2 == 0 else -22) + i * 70) % 360
        c.arc(cx, cy, r, start, start + 170, fill=fade(accent, a * k), width=wdt)
        c.arc(cx, cy, r, start + 180, start + 235, fill=fade(accent2, a * k), width=wdt)
        c.circle(cx, cy, r, outline=fade((255, 255, 255), 0.05 * k), width=1.0)


# --------------------------------------------------------------------------- scenes
def scene_title(c: Canvas, lt: float, dur: float, spec: dict):
    s = spec["scenes"]["title"]
    accent, accent2 = spec["accent"], spec["accent2"]
    deco_rings(c, lt, spec, cx=1070, cy=330, k=seg(lt, 0.0, 0.6))
    # kicker
    a = seg(lt, 0.0, 0.35)
    c.rr((64, 62, 64 + 12, 62 + 12), 3, fill=fade(hexc(accent), a))
    c.text(90, 56, s["kicker"], "monob", 18, fade(hexc(accent), a))
    # big title lines
    y = 218
    for i, line in enumerate(s["lines"]):
        k = ease_out(seg(lt, 0.12 + i * 0.14, 0.65))
        col = hexc(accent if line.get("accent") else "#F8FAFC")
        c.text(60, y + (1 - k) * 46, line["text"], "bold", line.get("size", 112), fade(col, k))
        y += line.get("size", 112) + 14
    # accent bar
    kb = ease_out(seg(lt, 0.5, 0.6))
    c.rr((66, y + 14, 66 + 168 * kb, y + 14 + 6), 3, fill=mix("#FFFFFF", accent, 0.6))
    if kb > 0.05:
        c.rr((66 + 168 * kb + 10, y + 14, 66 + 168 * kb + 10 + 34 * kb, y + 14 + 6), 3, fill=fade(hexc(accent2), kb))
    # tagline
    kt = ease_out(seg(lt, 0.62, 0.6))
    c.paragraph(66, y + 46 + (1 - kt) * 16, s["tagline"], "regular", 30, fade(hexc("#CBD5E1"), kt), 860, 42)
    # footer
    kf = seg(lt, 1.1, 0.5)
    if s.get("footer"):
        c.text(66, 636, s["footer"], "mono", 18, fade(hexc("#7C8BA1"), kf))
    c.text(1214, 636, spec["repo"], "monob", 18, fade(hexc("#7C8BA1"), kf), anchor="ra")


def scene_cards(c: Canvas, lt: float, dur: float, spec: dict):
    s = spec["scenes"]["cards"]
    accent = spec["accent"]
    k = ease_out(seg(lt, 0.0, 0.45))
    c.text(64, 58, s["kicker"], "monob", 18, fade(hexc(accent), k))
    c.text(62, 88 + (1 - k) * 14, s["heading"], "bold", 46, fade(hexc("#F8FAFC"), k))
    items = s["items"]
    n = len(items)
    gap = 24
    cw = (1152 - gap * (n - 1)) / n
    top, ch = 208, 348
    for i, it in enumerate(items):
        ki = ease_out(seg(lt, 0.22 + i * 0.2, 0.6))
        if ki <= 0.001:
            continue
        x = 64 + i * (cw + gap)
        y = top + (1 - ki) * 28
        c.rr((x, y, x + cw, y + ch), 20, fill=fade(hexc("#FFFFFF"), 0.045 * ki),
             outline=fade(hexc("#FFFFFF"), 0.13 * ki), width=1.2)
        # top accent strip
        c.rr((x + 28, y + 28, x + 28 + 44 * ki, y + 32), 2, fill=fade(hexc(accent if i % 2 == 0 else spec["accent2"]), ki))
        c.text(x + 28, y + 46, f"0{i + 1}", "monob", 20, fade(hexc(accent if i % 2 == 0 else spec["accent2"]), ki))
        ty = y + 84
        for ln in c.wrap(it["title"], "bold", 28, cw - 56):
            c.text(x + 28, ty, ln, "bold", 28, fade(hexc("#F8FAFC"), ki))
            ty += 36
        c.paragraph(x + 28, ty + 12, it["body"], "regular", 19, fade(hexc("#B6C2D4"), ki), cw - 56, 28)
    if s.get("footer"):
        kf = ease_out(seg(lt, 0.9, 0.6))
        c.text(64, 618, s["footer"], "mono", 19, fade(hexc("#8A99AF"), kf))


def scene_pipeline(c: Canvas, lt: float, dur: float, spec: dict):
    s = spec["scenes"]["pipeline"]
    accent, accent2 = spec["accent"], spec["accent2"]
    k = ease_out(seg(lt, 0.0, 0.45))
    c.text(64, 58, s["kicker"], "monob", 18, fade(hexc(accent), k))
    c.text(62, 88 + (1 - k) * 14, s["heading"], "bold", 46, fade(hexc("#F8FAFC"), k))
    nodes = s["nodes"]
    n = len(nodes)
    gap = 34
    bw = (1152 - gap * (n - 1)) / n
    by, bh = 236, 158
    centers = [64 + i * (bw + gap) + bw / 2 for i in range(n)]
    t0, sweep = 0.75, dur - 1.75  # time budget for the packet to run through all nodes
    # packet travels from left edge of first node to center of last node, then stops
    path_x0, path_x1 = centers[0], centers[-1]
    pp = ease_in_out(seg(lt, t0, sweep))
    packet_x = lerp(path_x0, path_x1, pp)
    act_times = [t0 + sweep * (i / max(1, n - 1)) if n > 1 else t0 for i in range(n)]
    # connectors
    for i in range(n - 1):
        x0, x1 = 64 + i * (bw + gap) + bw, 64 + (i + 1) * (bw + gap)
        y = by + bh / 2
        ka = ease_out(seg(lt, 0.2 + i * 0.06, 0.4))
        c.line([(x0 + 6, y), (x1 - 8, y)], fade(hexc("#FFFFFF"), 0.16 * ka), 2.5)
        # filled part
        fill_to = clamp((packet_x - (x0 + 6)) / max(1.0, (x1 - 8) - (x0 + 6)))
        if fill_to > 0:
            c.line([(x0 + 6, y), (lerp(x0 + 6, x1 - 8, fill_to), y)], mix(accent, accent2, i / max(1, n - 2)), 3.0)
        # arrow head
        c.line([(x1 - 16, y - 7), (x1 - 7, y), (x1 - 16, y + 7)], fade(hexc("#FFFFFF"), 0.34 * ka), 2.5)
    # nodes
    for i, nd in enumerate(nodes):
        x0 = 64 + i * (bw + gap)
        kn = ease_out(seg(lt, 0.12 + i * 0.07, 0.5))
        y_off = (1 - kn) * 16
        active = lt >= act_times[i] - 0.02
        pop = ease_out(seg(lt, act_times[i], 0.35)) if active else 0.0
        col = accent if i % 2 == 0 else accent2
        fill_a = 0.05 + 0.16 * pop
        c.rr((x0, by + y_off, x0 + bw, by + bh + y_off), 18,
             fill=fade(hexc(col), fill_a * kn) if active else fade(hexc("#FFFFFF"), 0.04 * kn),
             outline=fade(hexc(col), (0.35 + 0.65 * pop) * kn) if active else fade(hexc("#FFFFFF"), 0.14 * kn),
             width=1.4 + 1.0 * pop)
        c.text(x0 + 20, by + 16 + y_off, f"{i + 1:02d}", "monob", 17,
               fade(hexc(col) if active else hexc("#7C8BA1"), kn))
        ty = by + 48 + y_off
        for ln in c.wrap(nd["title"], "bold", 23, bw - 36):
            c.text(x0 + 20, ty, ln, "bold", 23, fade(hexc("#F8FAFC"), kn))
            ty += 29
        if nd.get("sub"):
            c.paragraph(x0 + 20, ty + 8, nd["sub"], "regular", 15, fade(hexc("#A8B6CA"), kn), bw - 36, 21)
    # packet dot
    if lt >= t0 - 0.05 and pp < 1.0 or (lt >= t0 and lt < t0 + sweep + 0.15):
        dot_a = seg(lt, t0 - 0.05, 0.15) * (1 - seg(lt, t0 + sweep, 0.15))
        c.circle(packet_x, by + bh / 2, 17, fill=fade(hexc(accent), 0.16 * dot_a))
        c.circle(packet_x, by + bh / 2, 8, fill=fade(hexc("#FFFFFF"), 0.95 * dot_a))
        c.circle(packet_x, by + bh / 2, 4, fill=fade(hexc(accent), dot_a))
    # captions
    captions = s.get("captions", [])
    if captions:
        idx = 0
        for i in range(n):
            if lt >= act_times[i] - 0.02:
                idx = min(i, len(captions) - 1)
        since = max(0.0, lt - (act_times[idx] - 0.02))
        ca = ease_out(seg(since, 0.0, 0.28))
        c.rr((64, 452, 68, 520), 2, fill=fade(hexc(captions[idx].get("color", accent)), ca))
        c.text(86, 448, f"STEP {idx + 1:02d} / {n:02d}", "monob", 16, fade(hexc(captions[idx].get("color", accent)), ca))
        c.paragraph(86, 474 + (1 - ca) * 12, captions[idx]["text"], "regular", 25, fade(hexc("#E6ECF5"), ca), 1090, 36)
    else:
        c.rr((64, 452, 68, 520), 2, fill=fade(hexc(accent), k))
        c.paragraph(86, 474, s.get("footer", ""), "regular", 25, fade(hexc("#E6ECF5"), k), 1090, 36)
    # footer strip
    kf = ease_out(seg(lt, 0.6, 0.6))
    if s.get("footer"):
        c.text(64, 650, s["footer"], "mono", 18, fade(hexc("#7C8BA1"), kf))
    c.text(1216, 650, spec.get("pipeline_tag", "pipeline"), "monob", 18, fade(hexc("#7C8BA1"), kf), anchor="ra")


def scene_stack(c: Canvas, lt: float, dur: float, spec: dict):
    s = spec["scenes"]["stack"]
    accent = spec["accent"]
    k = ease_out(seg(lt, 0.0, 0.45))
    c.text(64, 58, s["kicker"], "monob", 18, fade(hexc(accent), k))
    c.text(62, 88 + (1 - k) * 14, s["heading"], "bold", 46, fade(hexc("#F8FAFC"), k))
    # chips (left)
    x, y, row_h = 64, 196, 56
    max_x = 560
    for i, chip in enumerate(s["chips"]):
        kc = ease_out(seg(lt, 0.18 + i * 0.07, 0.45))
        w = c.text_w(chip, "bold", 21) + 58
        if x + w > max_x and x > 64:
            x = 64
            y += row_h
        yy = y + (1 - kc) * 14
        c.rr((x, yy, x + w, yy + 44), 12, fill=fade(hexc("#FFFFFF"), 0.06 * kc),
             outline=fade(hexc(accent), 0.45 * kc), width=1.2)
        c.circle(x + 22, yy + 22, 4, fill=fade(hexc(accent), kc))
        c.text(x + 36, yy + 9, chip, "bold", 21, fade(hexc("#E6ECF5"), kc))
        x += w + 12
    # terminal (right) — height follows the number of lines so there is no empty void
    lines = s["lines"]
    tx0, ty0, tx1 = 612, 178, 1216
    ty1 = ty0 + 104 + 34 * len(lines)
    kt = ease_out(seg(lt, 0.25, 0.55))
    c.rr((tx0, ty0 + (1 - kt) * 20, tx1, ty1 + (1 - kt) * 20), 18, fill=fade(hexc("#070C17"), 0.94 * kt),
         outline=fade(hexc("#FFFFFF"), 0.16 * kt), width=1.2)
    yy = ty0 + (1 - kt) * 20
    for j, col in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
        c.circle(tx0 + 26 + j * 20, yy + 24, 5.5, fill=fade(hexc(col), 0.85 * kt))
    c.text((tx0 + tx1) / 2, yy + 15, s.get("terminal_title", "terminal"), "mono", 16, fade(hexc("#7C8BA1"), kt), anchor="ma")
    c.line([(tx0 + 1, yy + 46), (tx1 - 1, yy + 46)], fade(hexc("#FFFFFF"), 0.09 * kt), 1.0)
    plain = "".join(l["text"] for l in lines)
    total = max(1, len(plain))
    cps = total / max(0.4, (dur - 1.4))  # finish typing with time left to read the result
    shown = int(clamp((lt - 0.5) * cps, 0, total))
    consumed = 0
    ly = yy + 68
    for l in lines:
        txt = l["text"]
        take = int(clamp(shown - consumed, 0, len(txt)))
        consumed += len(txt)
        kind = l.get("kind", "cmd")
        col = accent if kind == "cmd" else ("#E6ECF5" if kind == "out" else "#7C8BA1")
        cx = tx0 + 28
        if kind == "cmd":
            c.text(cx, ly, "$", "monob", 19, fade(hexc(spec["accent2"]), seg(kt, 0.6, 1)))
            cx += 24
        elif kind == "out":
            cx += 24
        if take > 0:
            c.text(cx, ly, txt[:take], "mono" if kind != "cmd" else "monob", 19, fade(hexc(col), kt))
        if 0 < shown - consumed + len(txt) < len(txt) or (take == len(txt) and (shown - consumed) == 0 and shown < total):
            # cursor sits on the line currently being typed
            pass
        if shown >= consumed - len(txt) and shown < consumed and take < len(txt) or (take == 0 and shown == consumed - len(txt)):
            pass
        # place cursor on the active line
        line_start, line_end = consumed - len(txt), consumed
        if line_start <= shown <= line_end and shown < total:
            cur_x = cx + c.text_w(txt[:take], "mono" if kind != "cmd" else "monob", 19) + 3
            if int((lt - 0.55) * 2) % 2 == 0 or shown < total - 1:
                c.rect((cur_x, ly + 2, cur_x + 10, ly + 26), fill=fade(hexc(accent), 0.9 * kt))
        ly += 34
    kf = ease_out(seg(lt, 0.7, 0.5))
    if s.get("footer"):
        c.text(64, 652, s["footer"], "mono", 18, fade(hexc("#7C8BA1"), kf))


def scene_cta(c: Canvas, lt: float, dur: float, spec: dict):
    s = spec["scenes"]["cta"]
    accent, accent2 = spec["accent"], spec["accent2"]
    deco_rings(c, lt + 3, spec, cx=640, cy=372, k=0.55, scale=1.55)
    k = ease_out(seg(lt, 0.05, 0.55))
    c.text(640, 220 + (1 - k) * 24, s["kicker"], "monob", 20, fade(hexc(accent), k), anchor="ma")
    ky = ease_out(seg(lt, 0.15, 0.6))
    c.text(640, 262 + (1 - ky) * 30, s["heading"], "bold", 58, fade(hexc("#F8FAFC"), ky), anchor="ma")
    ks = ease_out(seg(lt, 0.38, 0.55))
    c.paragraph(640, 352 + (1 - ks) * 14, s["sub"], "regular", 26, fade(hexc("#C4D0E0"), ks), 940, 38, anchor_first="ma")
    # button
    kb = ease_out(seg(lt, 0.58, 0.5))
    bw = c.text_w(s["button"], "bold", 25) + 76
    bx0, by0 = 640 - bw / 2, 470
    c.rr((bx0, by0, bx0 + bw, by0 + 62), 31, fill=fade(hexc(accent), 0.95 * kb), outline=fade(hexc("#FFFFFF"), 0.35 * kb), width=1.4)
    c.text(640, by0 + 15, s["button"], "bold", 25, fade(hexc("#08101F"), kb), anchor="ma")
    # facts pills
    kf = ease_out(seg(lt, 0.85, 0.5))
    total_w = sum(c.text_w(f, "mono", 17) + 40 for f in s.get("facts", [])) + 14 * max(0, len(s.get("facts", [])) - 1)
    fx = 640 - total_w / 2
    for f in s.get("facts", []):
        w = c.text_w(f, "mono", 17) + 40
        c.rr((fx, 572, fx + w, 606), 17, fill=fade(hexc("#FFFFFF"), 0.05 * kf), outline=fade(hexc("#FFFFFF"), 0.16 * kf), width=1.0)
        c.text(fx + 20, 579, f, "mono", 17, fade(hexc("#A8B6CA"), kf))
        fx += w + 14
    c.text(640, 672, spec.get("cta_footer", ""), "mono", 17, fade(hexc("#6B7A90"), kf), anchor="ma")


SCENES = {
    "title": scene_title,
    "cards": scene_cards,
    "pipeline": scene_pipeline,
    "stack": scene_stack,
    "cta": scene_cta,
}
ORDER = ["title", "cards", "pipeline", "stack", "cta"]


def build_frame(bg: Image.Image, spec: dict, t: float) -> Image.Image:
    order = spec.get("order", ORDER)
    durs = [spec["durations"][k] for k in order]
    total = sum(durs)
    xf = 0.32
    t = clamp(t, 0, total)
    c = Canvas(bg)
    starts = []
    acc = 0.0
    for d in durs:
        starts.append(acc)
        acc += d
    idx = len(ORDER) - 1
    for i, st in enumerate(starts):
        if t < st + durs[i]:
            idx = i
            break
    lt = t - starts[idx]
    # crossfade with next scene near the end of this scene
    remaining = durs[idx] - lt
    if remaining < xf and idx < len(order) - 1:
        SCENES[order[idx]](c, lt, durs[idx], spec)
        c2 = Canvas(bg)
        SCENES[order[idx + 1]](c2, -(xf - remaining), durs[idx + 1], spec)
        k = ease_in_out(1 - remaining / xf)
        img = Image.blend(c.img, c2.img, k)
    else:
        SCENES[order[idx]](c, lt, durs[idx], spec)
        img = c.img
    return img.resize((W, H), Image.LANCZOS)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--poster", required=True)
    ap.add_argument("--still", type=float, default=None, help="Only render a single frame at time T to --poster")
    ap.add_argument("--fps", type=int, default=FPS)
    args = ap.parse_args()

    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    bg = make_background(spec)
    if args.still is not None:
        Path(args.poster).parent.mkdir(parents=True, exist_ok=True)
        build_frame(bg, spec, args.still).save(args.poster)
        print(f"still -> {args.poster}")
        return 0

    order = spec.get("order", ORDER)
    total = sum(spec["durations"][k] for k in order)
    fps = args.fps
    nframes = int(round(total * fps))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    poster = Path(args.poster)
    poster.parent.mkdir(parents=True, exist_ok=True)
    poster_t = spec.get("poster_time", min(10.4, total - 3.0))

    ff = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
         "-r", str(fps), "-i", "-", "-an", "-c:v", "libx264", "-preset", "medium", "-crf", "19",
         "-pix_fmt", "yuv420p", "-profile:v", "high", "-movflags", "+faststart", str(out)],
        stdin=subprocess.PIPE,
    )
    assert ff.stdin is not None
    poster_frame_idx = int(round(poster_t * fps))
    for i in range(nframes):
        t = i / fps
        frame = build_frame(bg, spec, t)
        if i == poster_frame_idx:
            frame.save(poster)
        ff.stdin.write(frame.tobytes())
        if i % 48 == 0:
            print(f"frame {i}/{nframes} ({t:.1f}s)", flush=True)
    ff.stdin.close()
    rc = ff.wait()
    print(f"ffmpeg exit={rc} frames={nframes} duration={total:.2f}s -> {out}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
