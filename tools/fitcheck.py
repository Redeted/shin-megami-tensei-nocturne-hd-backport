"""Width check of a language build's script text against the PS2 boxes (font units, charmap.width).

Reads every message script hd2ps2 / elfbmd wrote for LANG (work/out/LANG/src/**/*.msg|.flow and
work/out/LANG/elfbmd/*.msg) and reports
  sel    choice options wider than the widest option of the original US game (SEL_LIMIT), which is the
         widest the choice window was designed for (hd2ps2 joins an option into one line: nothing wraps it)
  line   message lines wider than MAX_W + 6 (hd2ps2 wraps to MAX_W; anything past it came from a fixed line)
  lines  message pages with more than 3 lines
  spk    speaker names wider than the widest US speaker name
usage: fitcheck.py LANG [--all]     (default: the 40 widest offenders per kind; --all lists every one)
"""
import os, re, sys, glob, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import charmap as C, hd2ps2 as H

WORK = H.WORK
GLYPH = re.compile(r'\[x 0x([0-9A-F]{2}) 0x([0-9A-F]{2})\]')
FUNC = re.compile(r'\[f [^\]]*\]')
INV = None


def decode(t):
    """msg text -> plain unicode (glyph codes back to characters, functions dropped; names count as NAME_W)"""
    global INV
    if INV is None:
        INV = {}
        for lv in ('n', 'c1', 'c2'):
            for ch, i in C.MAP[lv].items():
                INV[(0x80 + i // 128, 0x80 + i % 128)] = (ch, lv)
    t = GLYPH.sub(lambda m: '\x00%s\x00' % '\x01'.join(INV.get((int(m.group(1), 16), int(m.group(2), 16)), ('?', 'n'))), t)
    return t


def width(t):
    """font units of one line; [f 0 3] item names and [f 0 10..13] person names at hd2ps2's VAR_W / NAME_W"""
    w = 0
    for m in re.finditer(r'\[f 0 (\d+)[^\]]*\]|\x00([^\x01]*)\x01(\w+)\x00|(.)', decode(t), re.S):
        if m.group(1):
            f = int(m.group(1))
            w += H.VAR_W if f == 3 else (H.NAME_W if f in (10, 11, 12, 13) else 0)
        elif m.group(2) is not None:
            w += C.ch_width(m.group(2), m.group(3))
        else:
            w += C.ch_width(m.group(4))
    return w


def blocks(path):
    s = open(path, encoding='utf-8', errors='replace').read()
    for m in re.finditer(r'^\[(msg|sel) (\S+)([^\n]*)\n(.*?)(?=^\[(?:msg|sel) |\Z)', s, re.M | re.S):
        kind, name, rest, body = m.groups()
        rest = rest.strip()
        spk = rest[1:-2] if rest.startswith('[') and rest.endswith(']]') else None     # [msg NAME [speaker]]
        pages = [p for p in body.split('[e]') if p.strip()]
        yield kind, name, spk, pages


def scan(paths):
    out = collections.defaultdict(list)
    for p in paths:
        for kind, name, spk, pages in blocks(p):
            if spk and not spk.startswith('[f'):
                out['spk'].append((width(spk), p, name, 0, spk))
            for i, pg in enumerate(pages):
                body = re.sub(r'\[f 0 (4|5|7|8|18|25)[^\]]*\]', '', pg).strip()
                if kind == 'sel':
                    out['sel'].append((width(body.replace('[n]', ' ')), p, name, i, body))
                else:
                    ls = [x for x in body.split('[n]') if re.sub(r'\[f [^\]]*\]', '', x).strip()]   # codes only: no line
                    for x in ls:
                        out['line'].append((width(x), p, name, i, x))
                    out['lines'].append((len(ls), p, name, i, body))
    return out


def files(root):
    return [f for f in glob.glob(os.path.join(root, '**', '*.msg'), recursive=True)] + \
           [f for f in glob.glob(os.path.join(root, '**', '*.flow'), recursive=True)]


def limits():
    us = scan(files(os.path.join(WORK, 'ps2', 'src')))
    return max(w for w, *_ in us['sel']), max(w for w, *_ in us['spk'])


def show(t):
    return re.sub('\x00([^\x01]*)\x01[a-z0-9]+\x00', r'\1', decode(t))


def main(lang, show_all):
    """an entry is reported when it is over the US limit AND wider (longer) than the same entry of the verified
    Spanish build (es fitted on screen, so being no worse than es means it fits like es did); for line widths and
    line counts the widest / longest es entry of the same file is also accepted (special boxes: compendium...)"""
    sel_lim, spk_lim = limits()
    def load(lg):
        roots = [os.path.join(WORK, 'out', lg, 'src'), os.path.join(WORK, 'out', lg, 'elfbmd')]
        got = scan([f for r in roots for f in files(r)])
        key = lambda x: (os.path.relpath(x[1], os.path.join(WORK, 'out', lg)).replace('\\', '/'), x[2], x[3])
        return {k: {key(x): x for x in v} for k, v in got.items()}
    got = load(lang)
    ref = load('es') if lang != 'es' else {}
    rep = {'sel': (sel_lim, 6), 'line': (H.MAX_W + 6, 6), 'lines': (3, 0), 'spk': (spk_lim, 6)}
    file_max = collections.defaultdict(int)          # line / lines: the tested Spanish file's own maximum is fine
    for kind in ('line', 'lines'):
        for k, x in ref.get(kind, {}).items():
            file_max[kind, k[0]] = max(file_max[kind, k[0]], x[0])
    for kind, (lim, slack) in rep.items():
        hits = []
        for k, x in got.get(kind, {}).items():
            if x[0] <= max(lim, file_max.get((kind, k[0]), 0) + (slack if kind == 'line' else 0)):
                continue
            r = ref.get(kind, {}).get(k)
            if r is not None and x[0] <= r[0] + slack:
                continue
            hits.append((x, r))
        hits.sort(key=lambda h: -h[0][0])
        print(f'== {kind}: {len(hits)} over {lim} and worse than es')
        for (w, p, name, i, t), r in (hits if show_all else hits[:40]):
            rel = os.path.relpath(p, os.path.join(WORK, 'out', lang)).replace('\\', '/')
            print(f'  {w:4} (es {r[0] if r else "-":>4}) {rel} {name}#{i}: {show(t)[:110]}')


if __name__ == '__main__':
    main(sys.argv[1], '--all' in sys.argv)
