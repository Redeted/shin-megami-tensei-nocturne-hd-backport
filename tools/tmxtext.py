"""Text baked into TMX textures (Cathedral, shops, menus): redraw it in another language.

usage:
  tmxtext.py LANG              write work/out/LANG/dds3/<path>.tmx for every texture in SPEC
  tmxtext.py LANG --preview    also save before/after PNGs to work/out/LANG/tmx_preview/

TMX (Atlus PS2 texture): 0x40 header ('TMX0' at 8; u16 w, h at 0x12; pixel format at 0x16, 0x13 = 8 bpp),
then a 256 x RGBA palette (alpha 0..0x80, CSM1 order: entries 8-15 and 16-23 of each 32 swapped), then pixels.
Only pixels change; the palette is kept, so every new pixel is mapped to a colour the texture already has.

Each label is redrawn in its original box (the union of the ink groups that make it up), so whatever
rectangle the game samples still holds the whole label. The style is copied from the original label:
fill colour per row (gradients), and the outline / glow as rings by distance from the letters.
Font size and horizontal scale are calibrated by drawing the English text and matching the original.
Fonts come from the user's system (Windows: Arial Narrow, Times New Roman Bold); none are shipped.
"""
import os, sys, json, struct, math
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dds3, langtext as LT
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, '..', 'work')
from paths import ISO
FONTS = {'sans': os.environ.get('TMX_FONT_SANS', r'C:\Windows\Fonts\ARIALN.TTF'),
         'sans_small': os.environ.get('TMX_FONT_SANS_SMALL', r'C:\Windows\Fonts\ARIALNB.TTF'),   # <= 15 px: 2 px stems
         'serif': os.environ.get('TMX_FONT_SERIF', r'C:\Windows\Fonts\timesbd.ttf'),
         'serif_light': os.environ.get('TMX_FONT_SERIF_LIGHT', r'C:\Windows\Fonts\times.ttf')}   # title menu
SS = 4                     # supersampling for anti-aliased rendering
RINGS = 4                  # outline / glow rings copied from the original

# --- texture ---------------------------------------------------------------------------------------

def _swz(i):
    """CSM1 palette order: entries 8-15 and 16-23 of every 32 are swapped"""
    return i & ~0x18 | {0: 0, 8: 16, 16: 8, 24: 24}[i & 0x18]


def read(b):
    assert b[8:12] == b'TMX0' and b[0x16] == 0x13, 'only 8 bpp TMX'
    w, h = struct.unpack_from('<HH', b, 0x12)
    raw = [tuple(b[0x40 + 4 * i:0x44 + 4 * i]) for i in range(256)]
    pal = [raw[_swz(i)] for i in range(256)]
    return dict(w=w, h=h, pal=pal, px=bytearray(b[0x440:0x440 + w * h]), b=b)


def write(t):
    b = bytearray(t['b'])
    b[0x440:0x440 + t['w'] * t['h']] = t['px']
    return bytes(b)


def to_image(t, bg=(40, 40, 60)):
    im = Image.new('RGBA', (t['w'], t['h']))
    im.putdata([(r, g, b_, min(255, a * 2)) for r, g, b_, a in (t['pal'][i] for i in t['px'])])
    out = Image.new('RGBA', im.size, bg + (255,)); out.alpha_composite(im)
    return out.convert('RGB')


# --- style -----------------------------------------------------------------------------------------

def lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]


def dist_map(mask, w, h):
    """chamfer distance (in px) of every cell to the nearest True cell"""
    INF = 1e9
    d = [[0.0 if mask[y][x] else INF for x in range(w)] for y in range(h)]
    for passes in ((range(h), range(w), ((-1, -1), (-1, 0), (-1, 1), (0, -1))),
                   (range(h - 1, -1, -1), range(w - 1, -1, -1), ((1, 1), (1, 0), (1, -1), (0, 1)))):
        ys, xs, nb = passes
        for y in ys:
            for x in xs:
                for dy, dx in nb:
                    yy, xx = y + dy, x + dx
                    if 0 <= yy < h and 0 <= xx < w:
                        v = d[yy][xx] + (1.4142 if dx and dy else 1.0)
                        if v < d[y][x]:
                            d[y][x] = v
    return d


def style_of(t, box, bg_mode='nearest'):
    """-> fill mask bbox, fill colours by relative row, ring colours by distance, palette indices used"""
    x0, y0, x1, y1 = box
    w, h = x1 - x0 + 1, y1 - y0 + 1
    pix = [[t['pal'][t['px'][(y0 + y) * t['w'] + x0 + x]] for x in range(w)] for y in range(h)]
    amin = min(0x60, max(c[3] for row in pix for c in row) * 3 // 4)  # translucent art (automap tabs: <= 0x47)
    opaque = [c for row in pix for c in row if c[3] >= amin]
    ls = sorted(lum(c) for c in opaque)
    thr = (ls[len(ls) // 10] + ls[-1 - len(ls) // 20]) / 2          # between outline and fill
    fill = [[c[3] >= amin and lum(c) >= thr for c in row] for row in pix]
    ys = [y for y in range(h) if any(fill[y])]
    xs = [x for x in range(w) if any(fill[y][x] for y in range(h))]
    fy0, fy1 = min(ys), max(ys)
    rows = {}
    for y in ys:
        cs = [pix[y][x] for x in range(w) if fill[y][x]]
        rows[(y - fy0) / max(1, fy1 - fy0)] = tuple(sum(c[k] for c in cs) / len(cs) for k in range(4))
    d = dist_map(fill, w, h)
    rings = {}
    for k in range(1, RINGS + 1):
        cs = [pix[y][x] for y in range(h) for x in range(w) if k - 1 < d[y][x] <= k]
        rings[k] = tuple(sum(c[k2] for c in cs) / len(cs) for k2 in range(4)) if cs else (0, 0, 0, 0)
    used = sorted({t['px'][(y0 + y) * t['w'] + x0 + x] for y in range(h) for x in range(w)})
    border = [t['px'][(y0 + y) * t['w'] + x0 + x] for y in range(h) for x in range(w) if y in (0, h - 1) or x in (0, w - 1)]
    amin = min(t['pal'][i][3] for i in border)              # transparent, or the panel colour behind the label
    border = [i for i in border if t['pal'][i][3] <= amin + 4]
    clear = max(set(border), key=border.count)
    # background behind the text, per row: the original index of the nearest pixel in that row that is past
    # the outline rings (keeps panel gradients and noise; a flat `clear` leaves a patch on opaque art)
    bg = []
    for y in range(h):
        far = [x for x in range(w) if d[y][x] > RINGS + 1]
        if bg_mode == 'mode':           # majority vote: every pixel of the row past the edge ring (a few far
            far = [x for x in range(w) if d[y][x] > 1] or far    # pixels can be faint strokes or glow)
        if not far:                     # box too tight around the text: the pixels just outside it, same row
            far = [x for x in (-1, -2, w, w + 1) if 0 <= x0 + x < t['w']]
        if bg_mode == 'mode' and far:   # flat panels with a faint glow around the old text (name entry): the
            row = [t['px'][(y0 + y) * t['w'] + x0 + f] for f in far]    # nearest pixel can be glow -> dashes
            bg.append([max(set(row), key=row.count)] * w)
            continue
        bg.append([t['px'][(y0 + y) * t['w'] + x0 + min(far, key=lambda f: (abs(f - x), f))] if far else clear
                   for x in range(w)])
    return dict(fbox=(min(xs), fy0, max(xs), fy1), rows=sorted(rows.items()), rings=rings, used=used, clear=clear,
                bg=bg)


def row_colour(st, f):
    rows = st['rows']
    for (a, ca), (b, cb) in zip(rows, rows[1:]):
        if a <= f <= b:
            k = 0 if b == a else (f - a) / (b - a)
            return tuple(ca[i] + (cb[i] - ca[i]) * k for i in range(4))
    return rows[0][1] if f < rows[0][0] else rows[-1][1]


# --- rendering -------------------------------------------------------------------------------------

def coverage(text, font, size, xscale):
    """-> (coverage rows 0..1 at 1x, ink bbox at 1x relative to the pen origin (0, 0))"""
    f = ImageFont.truetype(font, size * SS)
    l, t_, r, b = f.getbbox(text)
    W, H = r - l + 4 * SS, b - t_ + 4 * SS
    im = Image.new('L', (W, H)); ImageDraw.Draw(im).text((2 * SS - l, 2 * SS - t_), text, font=f, fill=255)
    nw = max(1, round(W * xscale))
    im = im.resize((nw, H), Image.LANCZOS)
    w1, h1 = math.ceil(nw / SS), math.ceil(H / SS)
    pad = Image.new('L', (w1 * SS, h1 * SS)); pad.paste(im, (0, 0))
    small = pad.resize((w1, h1), Image.BOX)
    cov = [[small.getpixel((x, y)) / 255 for x in range(w1)] for y in range(h1)]
    # pen origin in the small image: (2*SS - l) * xscale / SS, (2*SS - t_) / SS
    ox, oy = (2 * SS - l) * xscale / SS, (2 * SS - t_) / SS
    ink = [(x, y) for y in range(h1) for x in range(w1) if cov[y][x] >= 0.2]
    bx = (min(x for x, _ in ink), min(y for _, y in ink), max(x for x, _ in ink), max(y for _, y in ink))
    return cov, bx, (ox, oy)


def calibrate(en, font, fbox):
    """font size and x-scale that make the English text match the original fill box"""
    fh, fw = fbox[3] - fbox[1] + 1, fbox[2] - fbox[0] + 1
    best = None
    for size in range(6, 60):
        _, bx, _ = coverage(en, font, size, 1.0)
        hh = bx[3] - bx[1] + 1
        if best is None or abs(hh - fh) < abs(best[1] - fh):
            best = (size, hh, bx[2] - bx[0] + 1)
    size, _, ww = best
    return size, min(1.4, max(0.6, fw / ww))


def nearest(st, pal, c):
    return min(st['used'], key=lambda i: sum((pal[i][k] - c[k]) ** 2 * (2 if k == 3 else 1) for k in range(4)))


def clear(t, box, bg_mode='nearest'):
    st = style_of(t, box, bg_mode)
    x0, y0, x1, y1 = box
    for y in range(y0, y1 + 1):
        for x in range(x0, x1 + 1):
            t['px'][y * t['w'] + x] = st['bg'][y - y0][x - x0]


def redraw(t, box, en, new, font='sans', align='left', xscale=None, squeeze_first=0.8, bg_mode='nearest',
           no_rings=False, regular=False):
    """replace label `en` in `box` (x0, y0, x1, y1 inclusive) with `new`; -> report dict.
    xscale: fixed width scale, for labels too short to calibrate it (2 wide letters read as a stretched font)
    squeeze_first: how far to squeeze before using a smaller size (lower keeps the height of neighbour labels)
    bg_mode: 'mode' = rebuild each background row from its most common clean pixel (see style_of)
    no_rings: the label has no outline (its 'ring 1' is only anti-aliasing): edges = fill faded by coverage
    regular: keep the regular face at small sizes (the bold fallback is for outlined text)"""
    kind, font = font, FONTS[font]
    st = style_of(t, box, bg_mode)
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0 + 1, y1 - y0 + 1
    def fit(font):
        size, xs = calibrate(en, font, st['fbox'])
        if xscale:
            xs = xscale
            size = max(n for n in range(6, 60) if coverage(en, font, n, xs)[1][3] - coverage(en, font, n, xs)[1][1]
                       <= st['fbox'][3] - st['fbox'][1])
        _, ebx, (eox, eoy) = coverage(en, font, size, xs)    # where the original pen sat
        pen_y = st['fbox'][1] - (ebx[1] - eoy)
        margin = st['fbox'][0]                                # ring space left of the fill
        room = bw - 2 * margin - 1                            # same ring space on the right, 1 px spare
        # too wide: squeeze to 0.8 first (reads fine), then a smaller size (down to 0.78), then squeeze to 0.6
        squeeze, nsize = 1.0, size
        width = lambda n, sq: coverage(new, font, n, xs * sq)
        cov, nbx, (nox, noy) = width(size, 1.0)
        if nbx[2] - nbx[0] + 1 > room:
            squeeze = max(squeeze_first, room / (nbx[2] - nbx[0] + 1))
            for nsize in range(size, max(6, round(size * 0.78)) - 1, -1):
                cov, nbx, (nox, noy) = width(nsize, squeeze)
                if nbx[2] - nbx[0] + 1 <= room:
                    break
            if nbx[2] - nbx[0] + 1 > room:
                squeeze = max(0.6, squeeze * room / (nbx[2] - nbx[0] + 1))
                cov, nbx, (nox, noy) = width(nsize, squeeze)
        if nsize != size:                                     # a smaller size keeps the baseline
            asc = lambda n: ImageFont.truetype(font, n * SS).getmetrics()[0] / SS
            pen_y += asc(size) - asc(nsize)
        return size, nsize, xs, squeeze, cov, nbx, noy, pen_y, margin

    size, nsize, xs, squeeze, cov, nbx, noy, pen_y, margin = fit(font)
    if kind == 'sans' and nsize <= 15 and not regular:      # thin strokes vanish under the outline
        size, nsize, xs, squeeze, cov, nbx, noy, pen_y, margin = fit(FONTS['sans_small'])
    nw = nbx[2] - nbx[0] + 1
    if align == 'center':
        left = (bw - nw) // 2
    elif align == 'right':
        left = st['fbox'][2] - nw + 1
    else:
        left = margin
    dx = left - nbx[0]
    dy = round(pen_y - noy)
    over = nbx[3] + dy - (bh - 1)                           # descenders (p, j) below the box: move up
    if over > 0:
        dy -= min(over, max(0, nbx[1] + dy))
    H, W = len(cov), len(cov[0])
    # new fill mask in box coordinates
    cv = [[0.0] * bw for _ in range(bh)]
    for y in range(H):
        for x in range(W):
            bx_, by_ = x + dx, y + dy
            if 0 <= bx_ < bw and 0 <= by_ < bh:
                cv[by_][bx_] = cov[y][x]
    fill = [[cv[y][x] >= 0.5 for x in range(bw)] for y in range(bh)]
    d = dist_map(fill, bw, bh)
    fys = [y for y in range(bh) if any(fill[y])]
    fy0, fy1 = (min(fys), max(fys)) if fys else (0, 1)
    pal = t['pal']
    clipped = any(cov[y][x] >= 0.5 and not (0 <= x + dx < bw and 0 <= y + dy < bh) for y in range(H) for x in range(W))
    for y in range(bh):
        for x in range(bw):
            k = math.ceil(d[y][x])
            f = row_colour(st, min(1, max(0, (y - fy0) / max(1, fy1 - fy0))))
            if k == 0:
                c = f
            elif no_rings:
                if cv[y][x] < 0.15:
                    t['px'][(y0 + y) * t['w'] + x0 + x] = st['bg'][y][x]; continue
                c = f[:3] + (f[3] * min(1.0, cv[y][x] * 1.3),)
            elif k > RINGS and cv[y][x] < 0.05:
                t['px'][(y0 + y) * t['w'] + x0 + x] = st['bg'][y][x]; continue
            else:                                           # ring colour, fill blended in by coverage
                r = st['rings'][min(k, RINGS)]
                a = min(1.0, cv[y][x] * 1.6)
                c = tuple(r[i] + (f[i] - r[i]) * a for i in range(4))
            t['px'][(y0 + y) * t['w'] + x0 + x] = nearest(st, pal, c)
    return dict(size=size if nsize == size else f'{size}->{nsize}', xscale=round(xs, 2), squeeze=round(squeeze, 2), clipped=clipped)


# --- labels ----------------------------------------------------------------------------------------
# (texture, box, English, source, font, align). source: hd(asset, HD English row text) = that row in the
# target language, case-matched to the label; or {'es': '...'} = text for one language where HD has none
# or its text cannot fit.

def hd(asset, en_row):
    return ('row', asset, en_row)


C = 'facility/tmx/combine/comb_0%d.tmx'
FAC = 'common:FACILITY'
A = 'fld/f/bin/autmap_0%d.tmx'
T = 'title/titletex.lb#%d'
N = 'name/tmx/name_0%d.tmx'
MS = 'title/mslct_bg.tmx'
SPEC = [
    # Cathedral of Shadows. 01: list headers and fusion markers (opaque panel); 02: fusion screen;
    # 03: compendium counters, buttons, demon slots; 04: compendium tabs and view-mode buttons;
    # 05: fusion slot titles, registered/current tabs, 3D view controls. Grey copies = inactive states.
    (C % 1, (1, 22, 46, 36), 'RACE', {'es': 'RAZA'}, 'serif', 'left'),
    (C % 1, (47, 22, 96, 36), 'NAME', {'es': 'NOMBRE'}, 'serif', 'left'),
    (C % 1, (98, 22, 122, 36), 'LV', {'es': 'NV'}, 'serif', 'left'),
    (C % 1, (18, 37, 171, 57), ':Show/hide symbol help', {'es': ':Mostrar/ocultar leyenda'}, 'sans', 'left'),
    (C % 1, (24, 61, 77, 76), ':Status', {'es': ':Estado'}, 'sans', 'left'),
    (C % 1, (2, 81, 60, 97), 'Fusion OK', hd(FAC, 'OK'), 'sans', 'left'),
    (C % 1, (62, 81, 120, 97), 'Fusion X', hd(FAC, 'N/A'), 'sans', 'left'),
    (C % 1, (133, 81, 215, 98), 'Power-up', hd(FAC, 'Power Up'), 'sans', 'left'),
    (C % 1, (4, 99, 159, 116), 'Rank Up / Rank Down', {'es': 'Sube / Baja de rango'}, 'sans', 'left'),
    (C % 2, (196, 1, 254, 18), 'Fusion X', hd(FAC, 'N/A'), 'sans', 'right'),
    (C % 2, (143, 102, 205, 116), 'RESULT', hd(FAC, 'RESULT'), 'serif', 'left'),
    (C % 3, (106, 3, 178, 19), 'Registered:', {'es': 'Registrado:'}, 'sans', 'left'),
    (C % 3, (206, 4, 245, 17), 'DEMON1', hd(FAC, 'DEMON 1'), 'sans', 'left'),
    (C % 3, (78, 34, 111, 47), 'Sort', {'es': 'Orden'}, 'sans', 'left'),
    (C % 3, (42, 54, 128, 69), 'Change Page', {'es': 'Cambiar página'}, 'sans', 'left'),
    (C % 3, (157, 71, 198, 84), 'DEMON2', hd(FAC, 'DEMON 2'), 'sans', 'left'),
    (C % 3, (213, 71, 246, 85), 'Result', hd(FAC, 'RESULT'), 'sans', 'left'),
    (C % 3, (159, 92, 205, 106), 'Sacrifice', hd(FAC, 'SACRIFICE'), 'sans', 'left'),
    (C % 3, (5, 104, 56, 119), 'Money:', {'es': 'Dinero:'}, 'sans', 'left'),
    (C % 4, (0, 2, 46, 16), 'By Race', hd(FAC, 'By Race'), 'sans', 'center'),
    (C % 4, (54, 3, 101, 19), 'By Level', hd(FAC, 'By Level'), 'sans', 'center'),
    (C % 4, (128, 3, 165, 19), 'Summon', hd('common:GUIDE', 'Summon'), 'sans', 'left'),
    (C % 4, (192, 2, 234, 18), 'Profile', hd(FAC, 'PROFILE'), 'sans', 'center'),
    (C % 4, (142, 24, 193, 39), 'Status', {'es': 'Estado'}, 'sans', 'center'),
    (C % 4, (0, 26, 59, 49), 'By Race', hd(FAC, 'By Race'), 'sans', 'center'),
    (C % 4, (65, 27, 126, 50), 'By Level', hd(FAC, 'By Level'), 'sans', 'center'),
    (C % 4, (205, 27, 253, 49), 'Profile', hd(FAC, 'PROFILE'), 'sans', 'center'),
    (C % 4, (2, 57, 83, 71), 'VIEW MODE', {'es': 'MODO VISTA'}, 'serif', 'center'),
    (C % 4, (94, 58, 153, 80), 'Status', {'es': 'Estado'}, 'sans', 'center'),
    (C % 4, (165, 60, 252, 80), 'VIEW MODE', {'es': 'MODO VISTA'}, 'serif', 'center'),
    # "□ Register" + "All" (Register All) are two images; "All" is 14 px, too narrow for any translation,
    # so the phrase goes into the Register image and "All" is blanked ('' = clear the box)
    (C % 4, (47, 77, 84, 94), 'Register', {'es': 'Reg. todo'}, 'sans', 'left'),
    (C % 4, (222, 99, 235, 114), 'All', {'es': ''}, 'sans', 'left'),
    (C % 5, (0, 9, 53, 26), 'DEMON 1', hd(FAC, 'DEMON 1'), 'sans', 'center'),
    (C % 5, (54, 9, 109, 26), 'DEMON 2', hd(FAC, 'DEMON 2'), 'sans', 'center'),
    (C % 5, (112, 9, 176, 26), 'Sacrifice', hd(FAC, 'SACRIFICE'), 'sans', 'center'),
    (C % 5, (185, 9, 235, 26), 'Result', hd(FAC, 'RESULT'), 'sans', 'center'),
    (C % 5, (5, 38, 116, 58), 'Registered data', {'es': 'Datos registrados'}, 'sans', 'center'),
    (C % 5, (131, 39, 238, 55), 'Current status', {'es': 'Estado actual'}, 'sans', 'center'),
    (C % 5, (2, 66, 110, 82), 'Registered data', {'es': 'Datos registrados'}, 'sans', 'center'),
    (C % 5, (123, 67, 225, 80), 'Current status', {'es': 'Estado actual'}, 'sans', 'center'),
    (C % 5, (1, 91, 34, 104), 'Rotate', hd('common:GUIDE', 'Rotate'), 'sans', 'left'),
    (C % 5, (37, 91, 70, 105), 'Move', hd('common:GUIDE', 'Move'), 'sans', 'left'),
    (C % 5, (74, 91, 148, 107), 'Zoom in/out', hd('common:GUIDE', 'Zoom In / Zoom Out'), 'sans', 'left'),
    (C % 5, (152, 93, 234, 108), 'Reset position', hd('common:GUIDE', 'Reset Position'), 'sans', 'left'),
    # title menu (title/titletex.LB, 5 TMX; #3 = menu labels, bright = selected, dim = not; #4 = SPECIAL, a
    # trailer for another game, kept). HARD DISK (unused HDD option) kept.
    (T % 3, (5, 42, 136, 63), 'LOAD GAME', hd('common:ETC', 'LOAD GAME'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (140, 42, 220, 63), 'CONFIG', hd('common:ETC', 'CONFIG'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (5, 66, 130, 87), 'NEW GAME', hd('common:ETC', 'NEW GAME'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (132, 66, 250, 79), 'NEW GAME', hd('common:ETC', 'NEW GAME'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (133, 96, 205, 109), 'CONFIG', hd('common:ETC', 'CONFIG'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (2, 88, 112, 107), 'MAIN MENU', {'es': 'MENÚ PRINCIPAL'}, 'serif_light', 'left', {'squeeze_first': 0.7}),
    (T % 3, (1, 113, 125, 126), 'LOAD GAME', hd('common:ETC', 'LOAD GAME'), 'serif_light', 'left', {'squeeze_first': 0.7}),
    # new game mode select (title/mslct_bg.tmx, 512x512: background in rows 0-447, labels below; sprites drawn by
    # 0x228808: dim NORMAL u 0x0a, dim HARD 0x92, bright NORMAL 0xf9, bright HARD 0x181, v 0x1c7, 30 rows; the HARD
    # sprites are 0x63 wide, so the translation is squeezed into them). The title sits on the background art.
    (MS, (18, 119, 158, 137), 'MODE SELECT', hd('common:CONFIG', 'DIFFICULTY'), 'serif_light', 'left', {'squeeze_first': 0.8}),
    (MS, (176, 459, 245, 481), 'HARD', hd('common:ETC', 'HARD'), 'serif_light', 'left', {'squeeze_first': 0.8}),
    (MS, (415, 459, 484, 481), 'HARD', hd('common:ETC', 'HARD'), 'serif_light', 'left', {'squeeze_first': 0.8}),
    # name entry (name/tmx/name_01, name_02). 01: button guide (Select / Back / START Done) and the Last / First
    # field labels; 02: prompts, Delete / Done buttons (dim = idle, bright = selected), Full Name / Nickname.
    # HD has no "Delete" row; "Seleccionar" (HD GUIDE) cannot fit the 37 px Select box, so a hand word is used.
    (N % 1, (185, 21, 227, 42), 'Select', {'es': 'Elegir'}, 'sans', 'left', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 1, (167, 43, 215, 63), 'Back', hd('common:GUIDE', 'Back'), 'sans', 'left', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 1, (225, 64, 255, 84), 'Done', hd('common:GUIDE', 'Done'), 'sans', 'left', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 1, (0, 110, 33, 127), 'First', hd('common:ETC', 'NAME'), 'sans', 'left', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 1, (35, 110, 68, 127), 'Last', hd('common:ETC', 'FAMILY'), 'sans', 'left', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (44, 1, 160, 21), 'Enter a name.', hd('common:ETC', 'Enter a name.'), 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (16, 107, 165, 127), 'Enter a nickname.', hd('common:ETC', 'Enter a nickname.'), 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (28, 25, 69, 40), 'Done', hd('common:GUIDE', 'Done'), 'sans', 'center', {'no_rings': True, 'regular': True}),
    (N % 2, (92, 22, 135, 41), 'Delete', {'es': 'Borrar'}, 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (136, 22, 172, 41), 'Done', hd('common:GUIDE', 'Done'), 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (6, 84, 51, 98), 'Delete', {'es': 'Borrar'}, 'sans', 'center', {'no_rings': True, 'regular': True}),
    # 'Full' / 'Name' is one two-line label (HD 'Full Name' = 'Nombre completo'); 'Nombre' alone in the wider
    # second box reads better next to 'Apodo' than 9 px text squeezed into the 24 px 'Full' box
    (N % 2, (202, 2, 230, 16), 'Full', {'es': ''}, 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (190, 22, 236, 39), 'Name', {'es': 'Nombre'}, 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    (N % 2, (166, 64, 234, 82), 'Nickname', hd('common:ETC', 'Nickname'), 'sans', 'center', {'bg_mode': 'mode', 'no_rings': True, 'regular': True}),
    # automap (fld/f/bin/autmap_0N.tmx + identical .tmxn twins): UP/DOWN and the compass stay English by
    # choice (ARRIBA/ABAJO are too long for the tabs); the map screen's own UP/DOWN/W art is elsewhere anyway
]


EN_ROWS = {}


def text_for(src, en, lang, rows, tex=None):
    if isinstance(src, dict) and lang in src:
        return src[lang]
    o = LT.label(lang, tex, en)
    if o is not None:
        return o
    if isinstance(src, dict):
        return None
    _, asset, en_row = src
    i = EN_ROWS[asset].index(en_row)
    s = rows.get((asset, i))
    if s is None:
        return None
    if en.isupper():
        return s.upper()
    if en[:1].isupper() and not s.isupper():
        return s[:1].upper() + s[1:]
    return s[:1].upper() + s[1:].lower() if s.isupper() else s


def lang_rows(lang):
    data = LT.hd_text(lang)
    out = {}
    for k, v in data.items():
        base = k.split(':')[0].rsplit('_', 1)[0] + ':' + k.split(':')[1].rsplit('_', 1)[0]
        for i, r in enumerate(v['rows']):
            out[(base, i)] = r[1]
    return out


def main(lang, preview=False):
    fs = dds3.DDS3(dds3.Iso(ISO))
    rows = lang_rows(lang)
    en = lang_rows('en')
    for (a, i), v in sorted(en.items()):
        EN_ROWS.setdefault(a, []).append(v)
    out = os.path.join(WORK, 'out', lang, 'dds3')
    pdir = os.path.join(WORK, 'out', lang, 'tmx_preview')
    by_tex = {}
    for spec in SPEC:
        by_tex.setdefault(spec[0], []).append(spec)
    packs = {}                                  # 'pack.lb' -> bytearray, for 'pack.lb#n' textures
    for path, specs in by_tex.items():
        if '#' in path:
            pack, n = path.split('#')
            if pack not in packs:
                packs[pack] = bytearray(fs.read(pack))
            o, size = pack_members(packs[pack])[int(n)]
            src_bytes = bytes(packs[pack][o:o + size])
        else:
            src_bytes = fs.read(path)
        t = read(src_bytes)
        before = to_image(t) if preview else None
        for _, box, en, src, font, align, *opt in specs:
            new = text_for(src, en, lang, rows, path)
            if new is None:
                print(f'  {path} {en!r}: no {lang} text, kept'); continue
            if new == '':
                clear(t, box, **{k: v for k, v in (opt[0] if opt else {}).items() if k == 'bg_mode'})
                print(f'  {path} {en!r} -> blank'); continue
            r = redraw(t, box, en, new, font, align, **(opt[0] if opt else {}))
            print(f'  {path} {en!r} -> {new!r} {r}')
        if '#' in path:
            new_bytes = write(t)
            assert len(new_bytes) == size
            packs[pack][o:o + size] = new_bytes
        else:
            dst = os.path.join(out, path)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            open(dst, 'wb').write(write(t))
        # field textures have an identical ".tmxn" twin, and the automap loads that one: keep them the same
        twin = path + 'n'
        if twin.lower() in fs.files and fs.read(twin) == src_bytes:
            open(dst + 'n', 'wb').write(write(t))
            print(f'  {twin}: same as {path}, written too')
        if preview:
            os.makedirs(pdir, exist_ok=True)
            after = to_image(t)
            im = Image.new('RGB', (t['w'], t['h'] * 2)); im.paste(before, (0, 0)); im.paste(after, (0, t['h']))
            im.resize((t['w'] * 3, t['h'] * 6), Image.NEAREST).save(os.path.join(pdir, path.replace('/', '_') + '.png'))
    for path in SCREENS:
        r = screen(path, fs.read(path), lang)
        if r is None:
            print(f'  {path}: no {lang} text, kept'); continue
        dst = os.path.join(out, path)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(r[0])
        print(f'  {path}: screen redrawn {r[1]}')
        if preview:
            os.makedirs(pdir, exist_ok=True)
            o, e, n = r[2]
            im = Image.new('L', (o.width * 3, o.height)); [im.paste(x, (i * o.width, 0)) for i, x in enumerate((o, e, n))]
            im.save(os.path.join(pdir, path.replace('/', '_') + '.png'))
    for pack, b in packs.items():
        dst = os.path.join(out, pack)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(b)
    print(f'{len(by_tex)} textures, {len(SPEC)} labels -> {out}')


# --- whole screens of text in 4 bpp TMX (format 0x14: 16-colour ramp from black to the text colour) -----------
# path -> (English lines as drawn, top of the first line's ink, line step, centre x, {lang: lines}); hand
# translations, as HD has no row for these screens
SCREENS = {
    'title/att_font.tmx': (
        ['Art, characters, and storylines', 'as depicted in this game are', 'purely the work of fiction.',
         'Any similarity to persons living', 'or dead is purely coincidental.',
         'The views and opinions expressed herein', 'do not necessarily reflect those of',
         'Atlus USA or its employees.'], 120, 30, 249.5,
        {'es': ['El arte, los personajes y las historias', 'que aparecen en este juego', 'son pura ficción.',
                'Cualquier parecido con personas vivas', 'o muertas es pura coincidencia.',
                'Las opiniones aquí expresadas', 'no reflejan necesariamente las de',
                'Atlus USA ni las de sus empleados.']}),
}
SS = 4                                          # supersampling


def read4(b):
    assert b[8:12] == b'TMX0' and b[0x16] == 0x14, '4 bpp TMX only'
    w, h = struct.unpack_from('<HH', b, 0x12)
    px = b[0x80:0x80 + w * h // 2]
    return dict(w=w, h=h, b=b, px=bytearray(px[i >> 1] >> 4 * (i & 1) & 15 for i in range(w * h)))


def write4(t):
    b, px = bytearray(t['b']), t['px']
    b[0x80:0x80 + len(px) // 2] = bytes(px[i] | px[i + 1] << 4 for i in range(0, len(px), 2))
    return bytes(b)


def render_lines(lines, size, xs, top_base, step, cx, w, h, font='serif', max_w=440):
    """-> coverage image (L, w x h): lines scaled xs wide, centred on cx, baseline of line i at top_base + i*step"""
    f = ImageFont.truetype(FONTS[font], round(size * SS))
    big = Image.new('L', (w * SS, h * SS))
    for i, line in enumerate(lines):
        x0, _, x1, _ = f.getbbox(line, anchor='ls')
        sx = xs * min(1.0, max_w / ((x1 - x0) / SS * xs))   # squeeze a line that would leave the safe width
        by = round(size * 1.3 * SS)
        im = Image.new('L', (x1 - x0 + 8 * SS, round(size * 2 * SS)))
        ImageDraw.Draw(im).text((4 * SS - x0, by), line, fill=255, font=f, anchor='ls')
        im = im.resize((round(im.width * sx), im.height), Image.LANCZOS)
        big.paste(im, (round(cx * SS - im.width / 2), round((top_base + i * step) * SS) - by), im)
    return big.resize((w, h), Image.BOX)


def ink_box(cov, thr=50):
    return cov.point(lambda v: 255 if v > thr else 0).getbbox()


def screen(path, src_bytes, lang, font='serif'):
    en, top, step, cx, langs = SCREENS[path]
    langs = dict(LT.get(lang, 'screens'), **langs)
    langs = {lang: langs[lang]} if lang in langs else ({lang: langs[path]} if path in langs else {})
    if lang not in langs:
        return None
    t = read4(src_bytes)
    w, h = t['w'], t['h']
    orig = Image.frombytes('L', (w, h), bytes(v * 17 for v in t['px']))
    line_box = lambda im, i: ink_box(im.crop((0, top + i * step - 3, w, top + i * step + step - 3)))
    # calibrate on the English text: size from the ink height of line 0, x scale from the widest line's width
    wi = max(range(len(en)), key=lambda i: len(en[i]))
    ob0, obw = line_box(orig, 0), line_box(orig, wi)
    size, xs = 20.0, 1.0
    for _ in range(6):
        c = render_lines(en, size, xs, top + 16, step, cx, w, h, font, 10 ** 4)
        b0, bw = line_box(c, 0), line_box(c, wi)
        size *= (ob0[3] - ob0[1]) / (b0[3] - b0[1])
        xs *= (obw[2] - obw[0]) / (bw[2] - bw[0])
    c = render_lines(en, size, xs, top + 16, step, cx, w, h, font, 10 ** 4)
    base = top + 16 + ob0[1] - line_box(c, 0)[1]
    cov = render_lines(langs[lang], size, xs, base, step, cx, w, h, font, (obw[2] - obw[0]) * 1.2)
    t['px'] = bytearray(min(15, round(v / 17)) for v in cov.tobytes())
    eng = render_lines(en, size, xs, base, step, cx, w, h, font, 10 ** 4)
    return write4(t), dict(size=round(size, 2), xscale=round(xs, 3), base=base), (orig, eng, cov)


def pack_members(b):
    """texture packs (title/titletex.LB): TMX files back to back (u32 size at +4), then an 'END0' trailer"""
    out, o = [], 0
    while o + 12 <= len(b) and b[o + 8:o + 12] == b'TMX0':
        size = struct.unpack_from('<I', b, o + 4)[0]
        out.append((o, size)); o += size
    return out


if __name__ == '__main__':
    main(sys.argv[1], '--preview' in sys.argv)
