"""Text <-> PS2 font codes for the extended font (see fontbuild.py).

  width(s, level)        layout width in font units (sum of right - left + 1)
  to_bytes(s, level)     PS2 string bytes ('n' = normal, 'c1'/'c2' = condensed glyphs)
  fit(s, limit)          bytes of the narrowest level needed for s to fit `limit` (normal if it fits)
  msg(s)                 message-script text with [x 0xHI 0xLO] for non-ASCII glyphs
"""
import os, json, unicodedata

WORK = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'work')
_P = os.path.join(WORK, 'out', 'fontmap.json')
MAP = json.load(open(_P, encoding='utf-8')) if os.path.exists(_P) else None
W = {int(k): v for k, v in MAP['widths'].items()} if MAP else {}
SPACE = 5
# non-breaking space (HD de 'weg\u00a0...', fr 'fusion\u00a0!'): hd2ps2.to_ascii maps U+00A0/U+202F to this
# private-use stand-in, which no wrapper treats as whitespace (Python's split() does split on U+00A0);
# it measures and is written as a plain space
NB = '\ue000'


def supported(ch):
    return MAP is not None and ch in MAP['n']


def glyph(ch, level='n'):
    """glyph index or None (plain ASCII at normal level returns None: written as the byte itself)"""
    if level == 'n':
        return MAP['n'].get(ch) if ord(ch) >= 0x7F else None
    g = MAP[level].get(ch)
    if g is None and ord(ch) >= 0x7F:
        g = MAP['n'].get(ch)              # no condensed copy (pad buttons □ △): the normal glyph
    return g


def code(idx):
    return bytes((0x80 + idx // 128, 0x80 + idx % 128))


def ch_width(ch, level='n'):
    g = glyph(ch, level) if MAP else None
    if g is not None:
        return W[g]
    if ch == ' ' or ch == NB:
        return SPACE
    o = ord(ch) - 32
    return W.get(o, 12) if 0 <= o < 95 else 12


def width(s, level='n'):
    return sum(ch_width(c, level) for c in s)


# On-screen pixels (fitted on the camp item list, 640-wide frame): each glyph advances
# 1.069 x (right - left) + 2.22 px (the game adds 4 more for '!' and '1'), a space 5.9 px.
PX_UNIT, PX_GLYPH, PX_SPACE = 1.069, 2.22, 5.9
ADV = {int(k): v for k, v in MAP['adv'].items()} if MAP and 'adv' in MAP else {}


def px(s, level='n'):
    """approximate drawn width in screen pixels"""
    t = 0.0
    for c in s:
        if c == ' ' or c == NB:
            t += PX_SPACE
            continue
        g = glyph(c, level)
        if g is None:
            g = ord(c) - 32
        a = ADV.get(g)
        a = 12 if a is None else a
        t += PX_UNIT * a + PX_GLYPH + (4 if g in (1, 17) else 0)
    return t


def fit_px(s, limit):
    """-> (bytes, level): normal glyphs if s fits `limit` pixels, else the first condensed level that does"""
    for lv in ('n', 'c1', 'c2'):
        if px(s, lv) <= limit:
            return to_bytes(s, lv), lv
    return to_bytes(s, 'c2'), 'c2!'


def to_bytes(s, level='n'):
    out = bytearray()
    for c in s:
        if c == NB:
            out.append(0x20)
            continue
        g = glyph(c, level)
        if g is not None:
            out += code(g)
        elif ord(c) < 0x7F:
            out.append(ord(c))
        else:
            raise ValueError(f'no glyph for {c!r}')
    return bytes(out)


def fit(s, limit):
    """-> (bytes, level) choosing the first level whose width fits"""
    for lv in ('n', 'c1', 'c2'):
        if width(s, lv) <= limit:
            return to_bytes(s, lv), lv
    return to_bytes(s, 'c2'), 'c2!'


def msg(s):
    out = []
    for c in s:
        if c == NB:
            out.append(' ')
            continue
        g = glyph(c) if ord(c) >= 0x7F else None
        if g is not None:
            b = code(g)
            out.append(f'[x 0x{b[0]:02X} 0x{b[1]:02X}]')
        else:
            out.append(c)
    return ''.join(out)
