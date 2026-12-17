"""Build the extended PS2 fonts (font/font0.fnt, font/font1.fnt) and the character map the text tools use.

New glyphs go into slots that hold unused Korean glyphs in BOTH fonts (work/font_slots.json, detected by
shape; the symbols … 【】 「」 『』 〈〉 ® × □ · ~ — are never touched), so one code works with either font.
Slots, in order: accented letters and Spanish/French punctuation, then two condensed copies (80 %, 65 %)
of every printable character, used to squeeze names that are too wide for their column.
A glyph index i is written in text as the two bytes 0x80 + i // 128, 0x80 + i % 128 (see 0x1c7798).

usage: fontbuild.py  -> work/out/fonts/font0.fnt, font1.fnt + work/out/fontmap.json
"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fnt, fontgen as G

WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'work')
ACCENTS = 'áéíóúüñÁÉÍÓÚÜÑàèìòùâêîôûëïçÀÈÌÒÙÂÊÎÔÛËÏÇäöÄÖ'
PUNCT = '¿¡«»'
SYMBOLS = '□△'      # pad buttons for on-screen legends; appended last so earlier glyph indices never move
# German / French letters and typography (HD de/fr text), appended after SYMBOLS with their condensed copies so
# the glyph indices of everything above (and the tested Spanish build) never move
EXTRA = 'ßœŒ„“”–'
TTF = r'C:\Windows\Fonts\arial.ttf'      # ß œ Œ: drawn from Arial at the PS2 font's cap height (a sans like it)
LEVELS = {'c1': 0.8, 'c2': 0.65}
TIGHTEN = {'c1': 0, 'c2': 1}      # advance units removed per condensed glyph (the game adds a fixed gap)
CBASE = ' ' + ''.join(chr(c) for c in range(0x21, 0x7F)) + ACCENTS + PUNCT


def ttf_glyph(ch, size=22, xs=0.85, base=18.6, x0=3, gamma=0.55):
    """stroke map of ch from TTF: 22 px Arial at 85 % width matches the PS2 glyphs' cap height and weight"""
    from PIL import Image, ImageDraw, ImageFont
    k = G.SS
    fo = ImageFont.truetype(TTF, size * k)
    l, _, r, _ = fo.getbbox(ch, anchor='ls')
    im = Image.new('L', (r - l + 4 * k, G.S * k), 0)
    ImageDraw.Draw(im).text((2 * k - l, base * k), ch, fill=255, font=fo, anchor='ls')
    im = im.resize((max(1, round(im.width * xs)), im.height), Image.LANCZOS)
    big = Image.new('L', (G.S * k, G.S * k), 0)
    big.paste(im, (round((x0 - 2 * xs) * k), 0))
    big = big.resize((G.S, G.S), Image.BOX)
    v = lambda p: min(15, max(2, round((p / 255) ** gamma * 15))) if p > 40 else 0
    return [[v(big.getpixel((x, y))) for x in range(G.S)] for y in range(G.S)]


def shifted(m, dx, dy):
    return [[m[y - dy][x - dx] if 0 <= y - dy < G.S and 0 <= x - dx < G.S else 0 for x in range(G.S)]
            for y in range(G.S)]


def extra(f, ch):
    """stroke map for EXTRA: letters from TTF, quotes from the font's own comma, the dash from its hyphen"""
    if ch in 'ßœŒ':
        return ttf_glyph(ch)
    if ch in '„“”':
        c = G.to_map(f.glyph(ord(',') - 32, 'lsb8'))            # comma ink: x 3-4, y 17-21
        if ch == '“':                                           # 6-shaped: the comma turned 180°
            c = [row[::-1] for row in c[::-1]]
            x0, y0, _, _ = G.bbox(c)
            c = shifted(c, 3 - x0, 4 - y0)
        elif ch == '”':
            c = shifted(c, 0, 4 - 17)
        return G.merge(c, shifted(c, 3, 0))
    if ch == '–':
        h = G.to_map(f.glyph(ord('-') - 32, 'lsb8'))            # hyphen ink x 3-12: en dash x 3-15
        return G.merge(h, shifted(h, 3, 0))
    raise KeyError(ch)


def special(f, ch):
    """stroke map for punctuation not built from a base letter"""
    if ch in '¿¡':
        m = G.to_map(f.glyph(ord('?' if ch == '¿' else '!') - 32, 'lsb8'))
        r = [row[::-1] for row in m[::-1]]                     # rotate 180°
        bb_src, bb = G.bbox(m), G.bbox(r)
        dx = bb_src[0] - bb[0]
        return [[r[y][x - dx] if 0 <= x - dx < G.S else 0 for x in range(G.S)] for y in range(G.S)]
    if ch in '«»':
        m = G.to_map(f.glyph(ord('<' if ch == '«' else '>') - 32, 'lsb8'))
        c = G.condensed(m, 0.55)
        x0, _, x1, _ = G.bbox(c)
        out = [[0] * G.S for _ in range(G.S)]
        for off in (0, x1 - x0 + 1):
            for y in range(G.S):
                for x in range(x0, x1 + 1):
                    if 0 <= x + off < G.S:
                        out[y][x + off] = max(out[y][x + off], c[y][x])
        return out
    if ch in SYMBOLS:
        return button(f, ch)
    if ch in EXTRA:
        return extra(f, ch)
    raise KeyError(ch)


def button(f, ch):
    """outlined square / triangle with the cap height of 'H'"""
    from PIL import Image, ImageDraw
    _, top, _, bot = G.bbox(G.to_map(f.glyph(ord('H') - 32, 'lsb8')))
    x0, _, x1, _ = G.bbox(G.to_map(f.glyph(ord('O') - 32, 'lsb8')))   # drawn where 'O' is, same advance
    side = x1 - x0 - 2
    cx, cy = (x0 + x1 + 1) / 2, (top + bot + 1) / 2
    im = Image.new('L', (G.S * G.SS, G.S * G.SS), 0)
    d = ImageDraw.Draw(im)
    X = lambda v: round(v * G.SS)
    a, b = side / 2, side / 2
    if ch == '□':
        d.rectangle([X(cx - a), X(cy - b), X(cx + a), X(cy + b)], outline=255, width=X(1.4))
    else:
        d.polygon([(X(cx), X(cy - b - 0.5)), (X(cx + a + 0.6), X(cy + b)), (X(cx - a - 0.6), X(cy + b))],
                  outline=255, width=X(1.4))
    im = im.resize((G.S, G.S), Image.BOX)
    return [[(min(15, max(2, round(im.getpixel((x, y)) / 255 * 15))) if im.getpixel((x, y)) > 40 else 0)
             for x in range(G.S)] for y in range(G.S)]


def base_map(f, ch):
    if ch == ' ':
        return [[0] * G.S for _ in range(G.S)]
    if ord(ch) < 0x7F:
        return G.to_map(f.glyph(ord(ch) - 32, 'lsb8'))
    if ch in PUNCT or ch in SYMBOLS or ch in EXTRA:
        return special(f, ch)
    return G.accented(f, ch)


def base_width(f, ch):
    if ch == ' ':
        return (0, 4)                                          # width 5, the space advance used by the text tools
    if ord(ch) < 0x7F:
        return f.widths[ord(ch) - 32]
    if ch in SYMBOLS:
        return f.widths[ord('O') - 32]
    if ch in PUNCT:
        return f.widths[ord({'¿': '?', '¡': '!', '«': 'W', '»': 'W'}[ch]) - 32]
    if ch in '„“”':
        return f.widths[ord('"') - 32]
    if ch in EXTRA:                       # ink x0..x1 -> (x0 - 3, x0 - 3 + width - 3), the rule of B o e O E
        x0, _, x1, _ = G.bbox(extra(f, ch))
        return (x0 - 3, x0 - 3 + (x1 - x0 + 1) - 3)
    import unicodedata
    return f.widths[ord(unicodedata.normalize('NFD', ch)[0]) - 32]


def scaled_width(lr, k):
    l, r = lr
    nl = round(l * k)
    nr = nl + max(1, round((r - l) * k))
    if nr == 0:                       # right == 0 makes the game use its default width (0x1c71f8)
        nr = 1
    return (nl, nr)


def plan():
    slots = json.load(open(os.path.join(WORK, 'font_slots.json')))
    want = [('n', ch) for ch in ACCENTS + PUNCT] + [(lv, ch) for lv in LEVELS for ch in CBASE] + [('n', ch) for ch in SYMBOLS]
    want += [('n', ch) for ch in EXTRA] + [(lv, ch) for lv in LEVELS for ch in EXTRA]
    assert len(want) <= len(slots), (len(want), len(slots))
    return list(zip(want, slots))


def build_font(name, assignment):
    f = fnt.Fnt(open(os.path.join(WORK, 'ps2', f'{name}.fnt'), 'rb').read())
    glyphs = [f.glyph(i, 'lsb8') for i in range(f.count)]
    widths = list(f.widths) + [(0, 0)] * (f.count - len(f.widths))     # (x, 0) = game default width
    for (lv, ch), idx in assignment:
        m = base_map(f, ch)
        lr = base_width(f, ch)
        if lv != 'n':
            m = G.condensed(m, LEVELS[lv])
            lr = scaled_width(lr, LEVELS[lv])
            if lr[1] - lr[0] > 1 + TIGHTEN[lv] and lr[1] - TIGHTEN[lv] != 0:
                lr = (lr[0], lr[1] - TIGHTEN[lv])
            if ch in '1!':            # the game adds 4 to the advance of '!' and '1' only (0x1c7244)
                lr = (lr[0], lr[1] + round(4 * LEVELS[lv]))
        elif lr[1] == 0:
            lr = (lr[0], 1)
        glyphs[idx] = G.to_glyph(m)
        widths[idx] = lr
    used = {idx for _, idx in assignment}
    slots = json.load(open(os.path.join(WORK, 'font_slots.json')))
    blank = G.to_glyph([[0] * G.S for _ in range(G.S)])
    for idx in slots:                                          # unused Korean glyphs: blank them (smaller file)
        if idx not in used and idx < f.count:
            glyphs[idx] = blank
    out = fnt.build(f, glyphs, widths)
    check = fnt.Fnt(out)
    assert all(check.glyph(i, 'lsb8') == glyphs[i] for i in range(f.count))
    return out, len(f.b), widths


def main():
    assignment = plan()
    os.makedirs(os.path.join(WORK, 'out', 'fonts'), exist_ok=True)
    fmap = {'n': {}, 'c1': {}, 'c2': {}, 'widths': {}, 'adv': {}}
    for name in ('font0', 'font1'):
        data, old, widths = build_font(name, assignment)
        open(os.path.join(WORK, 'out', 'fonts', f'{name}.fnt'), 'wb').write(data)
        print(f'{name}: {old} -> {len(data)} bytes')
        if name == 'font0':
            for (lv, ch), idx in assignment:
                fmap[lv][ch] = idx
            # width (right - left + 1) of every ASCII glyph + every new glyph, for layout
            for i, (l, r) in enumerate(widths):
                fmap['widths'][i] = r - l + 1                       # layout units used by hd2ps2 wrapping
                fmap['adv'][i] = r - l if r else None               # game advance (0x1c7088); None = default
    json.dump(fmap, open(os.path.join(WORK, 'out', 'fontmap.json'), 'w', encoding='utf-8'), ensure_ascii=False)
    print(len(assignment), 'glyphs added')


if __name__ == '__main__':
    main()
