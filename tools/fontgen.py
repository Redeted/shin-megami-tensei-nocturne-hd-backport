"""Generate extra glyphs for the US PS2 font from its own ASCII glyphs: accented letters and condensed copies.

Pixel model (from font0.fnt): 24x24, 4bpp. 1 = cell background, 0 = transparent halo one pixel around
strokes, 2..15 = stroke intensity. New glyphs are built on a stroke-intensity map and the halo is rebuilt.
"""
import os, sys, unicodedata
from PIL import Image, ImageDraw
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fnt

S = 24
SS = 8          # supersampling for drawn marks


def to_map(g):
    p = []
    for b in g:
        p += [b & 15, b >> 4]
    return [[(v if v >= 2 else 0) for v in p[y * S:(y + 1) * S]] for y in range(S)]


def to_glyph(m):
    """stroke map -> 288 bytes with background 1 and a rebuilt 1-px halo (0)"""
    px = [[1] * S for _ in range(S)]
    for y in range(S):
        for x in range(S):
            if m[y][x] >= 2:
                px[y][x] = m[y][x]
    for y in range(S):
        for x in range(S):
            if px[y][x] == 1 and any(0 <= y + dy < S and 0 <= x + dx < S and m[y + dy][x + dx] >= 2
                                     for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                px[y][x] = 0
    flat = [v for row in px for v in row]
    return bytes(flat[i] | (flat[i + 1] << 4) for i in range(0, len(flat), 2))


def bbox(m):
    ys = [y for y in range(S) if any(v >= 2 for v in m[y])]
    xs = [x for x in range(S) if any(m[y][x] >= 2 for y in range(S))]
    return (min(xs), min(ys), max(xs), max(ys)) if xs else None


def draw_mark(kind, cx, top, w):
    """anti-aliased diacritic centred on cx, occupying rows from `top` (about 4 rows) -> stroke map"""
    im = Image.new('L', (S * SS, S * SS), 0)
    d = ImageDraw.Draw(im)
    X = lambda v: v * SS
    t = top
    if kind == 'acute':
        d.polygon([(X(cx + 0.5), X(t)), (X(cx + 2.6), X(t)), (X(cx - 0.4), X(t + 3.2)), (X(cx - 1.8), X(t + 3.2))], fill=255)
    elif kind == 'grave':
        d.polygon([(X(cx - 2.6), X(t)), (X(cx - 0.5), X(t)), (X(cx + 1.8), X(t + 3.2)), (X(cx + 0.4), X(t + 3.2))], fill=255)
    elif kind == 'circ':
        d.line([(X(cx - 2.8), X(t + 3.2)), (X(cx), X(t + 0.2)), (X(cx + 2.8), X(t + 3.2))], fill=255, width=int(1.6 * SS))
    elif kind == 'diaer':
        for ox in (-2.0, 2.0):
            d.ellipse([X(cx + ox - 1.0), X(t + 1.0), X(cx + ox + 1.0), X(t + 3.0)], fill=255)
    elif kind == 'tilde':
        pts = [(X(cx - 3.2 + i * 0.4), X(t + 2.0 - 1.1 * __import__('math').sin((i * 0.4) / 6.4 * 2 * 3.14159))) for i in range(17)]
        d.line(pts, fill=255, width=int(1.5 * SS))
    elif kind == 'ring':
        d.ellipse([X(cx - 2.0), X(t - 0.5), X(cx + 2.0), X(t + 3.5)], outline=255, width=int(1.3 * SS))
    elif kind == 'cedil':
        d.line([(X(cx), X(t)), (X(cx + 0.3), X(t + 1.5)), (X(cx + 1.6), X(t + 2.4)), (X(cx - 1.2), X(t + 3.6))], fill=255, width=int(1.4 * SS))
    im = im.resize((S, S), Image.BOX)
    return [[(min(15, max(2, round(im.getpixel((x, y)) / 255 * 15))) if im.getpixel((x, y)) > 40 else 0)
             for x in range(S)] for y in range(S)]


def merge(a, b):
    return [[max(a[y][x], b[y][x]) for x in range(S)] for y in range(S)]


def squash_v(m, y0, y1, ny0):
    """vertically resample rows y0..y1 of m into ny0..y1 (make room above capitals)"""
    im = Image.new('L', (S, y1 - y0 + 1))
    for y in range(y0, y1 + 1):
        for x in range(S):
            im.putpixel((x, y - y0), m[y][x] * 17)
    im = im.resize((S, y1 - ny0 + 1), Image.LANCZOS)
    out = [[0] * S for _ in range(S)]
    for y in range(ny0, y1 + 1):
        for x in range(S):
            v = round(im.getpixel((x, y - ny0)) / 17)
            out[y][x] = v if v >= 2 else 0
    return out


MARKS = {'́': 'acute', '̀': 'grave', '̂': 'circ', '̈': 'diaer', '̃': 'tilde',
         '̊': 'ring', '̧': 'cedil'}


def accented(f, ch):
    """glyph map for an accented Latin letter, from the base letter's glyph"""
    dec = unicodedata.normalize('NFD', ch)
    base, mark = dec[0], MARKS[dec[1]]
    m = to_map(f.glyph(ord(base) - 32, 'lsb8'))
    x0, y0, x1, y1 = bbox(m)
    cx = (x0 + x1) / 2 + 0.5
    if mark == 'cedil':
        return merge(m, draw_mark('cedil', cx, y1 + 1, x1 - x0))
    if base.isupper():
        m = squash_v(m, y0, y1, y0 + 3)          # capitals: 3 rows shorter, accent on top
        top = max(0, y0 - 2)
    elif base in 'ij':
        # drop the dot: clear everything above the x-height stem
        xm = to_map(f.glyph(ord('x') - 32, 'lsb8'))
        xh = bbox(xm)[1]
        m = [[0] * S if y < xh - 1 else m[y] for y in range(S)]
        top = xh - 5
    else:
        xh = bbox(to_map(f.glyph(ord('x') - 32, 'lsb8')))[1]
        top = xh - 5
    return merge(m, draw_mark(mark, cx, top, x1 - x0))


def condensed(m, k):
    """horizontal resample by factor k, left-aligned like the source"""
    bb = bbox(m)
    if not bb:
        return m
    x0, _, x1, _ = bb
    w = x1 - x0 + 1
    nw = max(1, round(w * k))
    im = Image.new('L', (w, S))
    for y in range(S):
        for x in range(w):
            im.putpixel((x, y), m[y][x0 + x] * 17)
    im = im.resize((nw, S), Image.LANCZOS)
    src_max = max(max(r) for r in m)
    got_max = max(im.getpixel((x, y)) for x in range(nw) for y in range(S)) / 17 or 1
    gain = src_max / got_max                         # thin strokes must not fade
    out = [[0] * S for _ in range(S)]
    for y in range(S):
        for x in range(nw):
            v = min(15, round(im.getpixel((x, y)) / 17 * gain))
            out[y][x0 + x] = v if v >= 2 else 0
    return out


def preview(f, items, path, scale=3):
    cols = 16
    rows = (len(items) + cols - 1) // cols
    im = Image.new('RGB', (cols * (S + 2) * scale, rows * (S + 2) * scale), (30, 30, 60))
    for i, g in enumerate(items):
        p = []
        for b in g:
            p += [b & 15, b >> 4]
        x0, y0 = (i % cols) * (S + 2), (i // cols) * (S + 2)
        for y in range(S):
            for x in range(S):
                v = p[y * S + x]
                c = (0, 0, 0) if v == 0 else ((30, 30, 60) if v == 1 else (v * 17,) * 3)
                for a in range(scale):
                    for b2 in range(scale):
                        im.putpixel(((x0 + x) * scale + a, (y0 + y) * scale + b2), c)
    im.save(path)


def render_line(f, glyph_maps_and_adv, path, scale=2, limit_px=None):
    w = sum(a for _, a in glyph_maps_and_adv) + 8
    im = Image.new('RGB', (w * scale, (S + 4) * scale), (30, 30, 60))
    x = 4
    for m, adv in glyph_maps_and_adv:
        for yy in range(S):
            for xx in range(S):
                v = m[yy][xx]
                if v >= 2 and 0 <= x + xx - 2 < w:
                    for a in range(scale):
                        for b in range(scale):
                            im.putpixel(((x + xx - 2) * scale + a, (yy + 2) * scale + b), (v * 17,) * 3)
        x += adv
    if limit_px:
        d = ImageDraw.Draw(im)
        d.line([((4 + limit_px) * scale, 0), ((4 + limit_px) * scale, im.height)], fill=(255, 60, 60), width=2)
    im.save(path)


def line_maps(f, text, k):
    out = []
    for c in text:
        if c == ' ':
            out.append(([[0] * S for _ in range(S)], max(2, round(5 * k)))); continue
        m = to_map(f.glyph(ord(c) - 32, 'lsb8')) if ord(c) < 127 else accented(f, c)
        if k != 1.0:
            m = condensed(m, k)
        bb = bbox(m)
        out.append((m, (bb[2] - 2 + 2) if bb else 6))
    return out


if __name__ == '__main__' and len(sys.argv) > 2 and sys.argv[2] == 'lines':
    f = fnt.Fnt(open(os.path.join(os.path.dirname(__file__), '..', 'work', 'ps2', 'font0.fnt'), 'rb').read())
    rows = []
    for text in ('Tarjeta de identificación', 'Llave del parque Yoyogi', 'Campana del más allá', 'Empleado de estación'):
        for k in (1.0, 0.8, 0.65):
            p = sys.argv[1].replace('.png', f'_{len(rows)}.png')
            render_line(f, line_maps(f, text, k), p, limit_px=148)
            rows.append(p)
    ims = [Image.open(p) for p in rows]
    W = max(i.width for i in ims); H = sum(i.height for i in ims)
    out = Image.new('RGB', (W, H), (0, 0, 0)); y = 0
    for i in ims:
        out.paste(i, (0, y)); y += i.height
    out.save(sys.argv[1]); print(sys.argv[1])
    sys.exit()

if __name__ == '__main__':
    f = fnt.Fnt(open(os.path.join(os.path.dirname(__file__), '..', 'work', 'ps2', 'font0.fnt'), 'rb').read())
    accents = 'áéíóúüñÁÉÍÓÚÜÑàèìòùâêîôûëïçÀÈÇÊÎÔÛËÏäöÄÖ'
    items = [to_glyph(accented(f, c)) for c in accents]
    items.append(to_glyph(to_map(f.glyph(ord('!') - 32, 'lsb8'))[::-1]))      # crude ¡ placeholder
    word = 'Tarjeta de identificacion'
    for k in (1.0, 0.8, 0.65):
        items += [to_glyph(condensed(to_map(f.glyph(ord(c) - 32, 'lsb8')), k)) for c in word[:16]]
    preview(f, items, sys.argv[1])
    print(len(items), 'glyphs ->', sys.argv[1])
