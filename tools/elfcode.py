"""Strings that the code addresses directly with lui/addiu pairs (no pointer table): the save/load
screens and the memory-card messages. elfpatch places the new strings and calls patch() to repoint
the instruction pairs.

A PS2 message is a list of line strings, each drawn by its own call (e.g. 0x151d30(x, y, colour, text),
12 px apart). The HD row is rewrapped into the same number of line slots; unused slots get "".
A pair is only repointed when it is dedicated: the lui's register is not touched between lui and
addiu, and no branch lands between them. If any site of a message fails, the message stays English.
Old strings are freed for reuse only when every reference to them is one of the patched pairs.

  plan(d, lang) -> [Msg]        d = original ELF bytes
  patch(d, msgs, where)         where = {new bytes: va}
  check(lang)                   print the plan (python elfcode.py es)
"""
import os, sys, struct, re
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M, hd2ps2 as H, charmap as C, langtext as LT

DELTA = 0xFF000
TEXT_LO, TEXT_HI = 0x100000, 0x2f5628           # first PT_LOAD (code)
BOX = 446                                       # widest original popup line (charmap.px units)
REG_MARK = b'\x85\xc1'                          # the PS2 font's (R) glyph

S, ST, E = 'common_{l}:SAVE_{L}', 'common_steam_{l}:SAVE_STEAM_{L}', 'common_{l}:ETC_{L}'
# (asset, row, [line string VAs], width budget)
MESSAGES = [
    (S, 5, [0x5281d8, 0x528210, 0x528228, 0x528260], BOX),            # no memory card (save)
    (S, 6, [0x528280, 0x5282b8, 0x5282d0, 0x528308, 0x528330, 0x528340], BOX),   # no memory card (load)
    (S, 7, [0x528360, 0x528390], BOX),                                  # not formatted
    (S, 8, [0x5283b8, 0x5283f0, 0x528428], BOX),                        # not a memory card (save)
    (S, 9, [0x528448, 0x528480, 0x5284b8, 0x5284e0, 0x5284f0], BOX),    # not a memory card (load)
    (S, 10, [0x528510, 0x528548], BOX),                                 # now checking
    (S, 11, [0x528560], BOX),                                           # format?
    (ST, 0, [0x528578], BOX),                                           # cancel save?
    (ST, 1, [0x528598], BOX),                                           # now loading
    (ST, 2, [0x5285a8], BOX),                                           # now saving
    (S, 12, [0x5285b8], BOX),                                           # now formatting
    (ST, 3, [0x5285c8], BOX),                                           # load failed
    (ST, 4, [0x5285d8], BOX),                                           # save failed
    (S, 13, [0x5285e8], BOX),                                           # format failed
    (S, 14, [0x5285f8, 0x528608], BOX),                                 # do not remove
    (S, 15, [0x5286a0, 0x5286c0, 0x5286e8], BOX),                       # overwrite?
    # S 16 'Will you create a new file?' (0x528708): no reference in the code, unused
    (ST, 6, [0x528728], BOX),                                           # load completed
    (ST, 7, [0x528738], BOX),                                           # save completed
    (S, 17, [0x528748], BOX),                                           # format completed
    (ST, 8, [0x528760], BOX), (ST, 9, [0x528770], BOX), (ST, 10, [0x528780], BOX),
    (ST, 11, [0x528790], BOX), (ST, 12, [0x5287a0], BOX),               # loading file N
    (S, 18, [0x5287b0], BOX),                                           # is this okay?
    (ST, 13, [0x5287c0], BOX),                                          # select a file to load (header)
    (ST, 14, [0x5287d8], BOX),                                          # select a save location (header)
    (S, 19, [0x5287f0], 200), (S, 20, [0x528800], 200), (S, 22, [0x528810], 200),   # slot labels
    (S, 23, [0x528820, 0x528850, 0x528888], BOX),                       # no save data on card
    (S, 24, [0x5288a0, 0x5288c0], BOX),                                 # no save files for SMT
    (ST, 15, [0x5288e0, 0x5288f0, 0x528918], BOX),                      # save new cycle?
    (S, 25, [0x528940], BOX),                                           # return to title?
    (S, 0, [0x5516c8], 60), (S, 1, [0x5516d0], 60),                     # Yes / No
    (S, 21, [0x5516d8], 200),                                           # No File
    (S, 27, [0x5516e8], 80),                                            # cycle
    (E, 47, [0x54f098], 100), (E, 48, [0x54f0a0], 100),                 # NORMAL / HARD (save slot)
    # PS2-only messages (HD dropped this save code, so it has no rows): hand translations from HAND below
    ('HAND:nospace', 0, [0x528638, 0x528658, 0x528678, 0x528690], BOX),           # save: insufficient space
    ('HAND:overwrite', 0, [0x528960, 0x528978, 0x5289a0], BOX),                    # save over a file: sure?
    ('HAND:bootnocard', 0, [0x5289b0, 0x5289e8, 0x528a10, 0x528a28, 0x528a60, 0x528a88], BOX),  # boot: no card
    ('HAND:bootnospace', 0, [0x528aa0, 0x528ac0, 0x528af0, 0x528b08, 0x528b20, 0x528b58, 0x528b80], BOX),
    ('HAND:noname', 0, [0x529428], 110),                                            # '- no name -'
]
KEEP_CASE = {(S, 27): str.lower}               # PS2 shows "cycle 2" in lower case

# hand translations for 'HAND:key' messages, worded like HD's own SAVE rows; a language without an entry stays English
MC = 'Memory Card (8MB) (para PlayStation®2)'
HAND = {
    'nospace': {'es': 'No hay suficiente espacio.\nSe necesitan al menos 171 KB\npara guardar los datos\nde este juego.'},
    'overwrite': {'es': 'Si decides guardar,\nse sobrescribirán los datos previos.\n¿Estás seguro?'},
    'bootnocard': {'es': f'No hay ninguna {MC}\nen el espacio MEMORY CARD 1.\nPara guardar, necesitas una\n{MC}\n'
                         'con al menos 171 KB libres.\n¿Quieres empezar de todos modos?'},
    'bootnospace': {'es': f'No hay suficiente espacio en la\n{MC}\ndel espacio MEMORY CARD 1.\n'
                          f'Para guardar, necesitas una\n{MC}\ncon al menos 171 KB libres.\n'
                          '¿Quieres empezar de todos modos?'},
    'noname': {'es': '- sin nombre -'},
}


class Msg:
    """lines[i] replaces olds[i] (va, size); sites[i] = [(lui va, addiu va)]; free[i]: old bytes reusable;
    need_hi[i]: the new address must keep this upper half (a site whose lui is shared), else None"""
    def __init__(self, asset, row, olds, lines, sites, free, need_hi):
        self.asset, self.row, self.olds, self.lines, self.sites, self.free = asset, row, olds, lines, sites, free
        self.need_hi = need_hi


def hi_of(va):
    return ((va + 0x8000) >> 16) & 0xFFFF


def _words(d):
    return struct.unpack_from(f'<{(TEXT_HI - TEXT_LO) // 4}I', d, TEXT_LO - DELTA)


def _branch_targets(w):
    t = set()
    for n, x in enumerate(w):
        op, pc = x >> 26, TEXT_LO + 4 * n
        imm = x & 0xFFFF
        simm = imm - 0x10000 if imm & 0x8000 else imm
        if op in (1, 4, 5, 6, 7, 0x14, 0x15, 0x16, 0x17):
            t.add(pc + 4 + 4 * simm)
        elif op in (2, 3):
            t.add(((pc + 4) & 0xF0000000) | ((x & 0x3FFFFFF) << 2))
    return t


def _is_branch(x):
    op = x >> 26
    return op in (1, 2, 3, 4, 5, 6, 7, 0x14, 0x15, 0x16, 0x17) or (op == 0 and (x & 0x3F) in (8, 9))


def code_refs(d):
    """-> ({va: [(lui_va, lo_va, dedicated)]}) for every lui + addiu/ori pair in the code"""
    w = _words(d)
    targets = _branch_targets(w)
    out = {}
    for n, x in enumerate(w):
        op = x >> 26
        if op not in (9, 13):
            continue
        rs, rt = (x >> 21) & 31, (x >> 16) & 31
        imm = x & 0xFFFF
        lo = imm - 0x10000 if (imm & 0x8000 and op == 9) else imm
        for k in range(n - 1, max(-1, n - 32), -1):
            p = w[k]
            if p >> 26 == 15 and (p >> 16) & 31 == rs:
                va = ((p & 0xFFFF) << 16) + lo & 0xFFFFFFFF
                mid = w[k + 1:n]
                ok = True
                for j, q in enumerate(mid):
                    qop = q >> 26
                    if _is_branch(q) and k + 1 + j != n - 1:
                        ok = False                       # only a branch whose delay slot is the addiu
                    if qop == 0:
                        regs = ((q >> 21) & 31, (q >> 16) & 31, (q >> 11) & 31)
                    elif qop in (2, 3):
                        regs = ()
                    elif qop == 15:
                        regs = ((q >> 16) & 31,)
                    else:
                        regs = ((q >> 21) & 31, (q >> 16) & 31)
                    if rs in regs:
                        ok = False                       # register read or written in between
                if any(TEXT_LO + 4 * k < tg <= TEXT_LO + 4 * n for tg in targets):
                    ok = False
                out.setdefault(va, []).append((TEXT_LO + 4 * k, TEXT_LO + 4 * n, ok))
                break
            if (p >> 26 in (9, 13, 15, 0x23) and (p >> 16) & 31 == rs) or (p >> 26 == 0 and (p >> 11) & 31 == rs):
                break                                    # register redefined: not from a lui
            if p >> 26 == 3:
                break
    return out


def data_refs(d, vas):
    """aligned data words equal to one of `vas` (outside the code)"""
    vas, hit = set(vas), set()
    for i in range(TEXT_HI - DELTA, len(d) - 3, 4):
        v = struct.unpack_from('<I', d, i)[0]
        if v in vas:
            hit.add(v)
    return hit


def encode(s, level='n'):
    parts = s.split('®')
    return REG_MARK.join(C.to_bytes(H.to_ascii(p), level) if C.MAP else H.to_ascii(p).encode('ascii')
                         for p in parts)


def width(s, level='n'):
    return C.px(H.to_ascii(s.replace('®', 'O')), level) if C.MAP else 7 * len(s)


def _fit_line(x, budget, levels):
    for lv in levels:
        if width(x, lv) <= budget:
            return encode(x, lv), lv
    return None


def _fill(words, budget, lv):
    lines, cur = [], ''
    for wd in words:
        t = (cur + ' ' + wd).strip()
        if cur and width(t, lv) > budget:
            lines.append(cur); cur = wd
        else:
            cur = t
    return lines + [cur]


def wrap(text, n, budget):
    """-> (list of n encoded lines, most condensed level used) or None.
    HD's own line breaks first, each line condensed only as far as it needs; then a free reflow."""
    levels = ['n'] + ([k for k in ('c1', 'c2') if C.MAP and k in C.MAP])
    paras = [p.strip() for p in text.split('\n') if p.strip()]
    flow = {lv: _fill(' '.join(paras).split(), budget, lv) for lv in levels}
    # preference: HD breaks (up to 80 %), free reflow at full width, reflow 80 %, then anything at 65 %
    tries = [(paras, levels[:2]), (flow['n'], levels[:1])] + \
            [(flow[lv], levels[:i + 1]) for i, lv in enumerate(levels) if i] + [(paras, levels)]
    for lines, allowed in tries:
        if len(lines) > n:
            continue
        fit = [_fit_line(x, budget, allowed) for x in lines]
        if all(fit):
            return [b for b, _ in fit] + [b''] * (n - len(lines)), max((lv for _, lv in fit), key=levels.index)
    return None


def plan(d, lang):
    data = M.load_lang(lang) if hasattr(M, 'load_lang') else None
    if data is None:
        import json
        data = LT.hd_text(lang)
    refs = code_refs(d)
    olds_all = [va for _, _, vas, _ in MESSAGES for va in vas]
    in_data = data_refs(d, olds_all)
    out, report = [], []
    for tmpl, row, vas, budget in MESSAGES:
        if tmpl.startswith('HAND:'):
            asset, h = tmpl, HAND[tmpl[5:]].get(lang) or LT.get(lang, 'elfcode').get(tmpl[5:])
        else:
            asset = tmpl.format(l=lang, L=lang.upper())
            rows = data.get(asset, {}).get('rows', [])
            h = rows[row][1] if row < len(rows) else None
        if not h or H.is_placeholder(h, lang):
            report.append((asset, row, 'no HD text')); continue
        h = '\n'.join(M.strip_hd(x) for x in h.split('\n')).strip()      # keep HD's line breaks
        if (tmpl, row) in KEEP_CASE:
            h = KEEP_CASE[(tmpl, row)](h)
        sites = [refs.get(va, []) for va in vas]
        if not all(sites):
            report.append((asset, row, 'no code reference found')); continue
        # a pair that is not dedicated (shared lui, branch into it) can still be repointed by its low half
        # alone, if the new string keeps the old upper half
        need_hi = [None if all(ok for *_, ok in st) else hi_of(va) for st, va in zip(sites, vas)]
        w = wrap(h, len(vas), budget)
        if w is None:
            report.append((asset, row, f'does not fit {len(vas)} line(s) of {budget}')); continue
        lines, lv = w
        olds = [(va, len(d[va - DELTA:d.index(b'\0', va - DELTA)]) + 1) for va in vas]
        free = [va not in in_data for va in vas]
        out.append(Msg(asset, row, olds, lines, [[(a, b) for a, b, _ in s] for s in sites], free, need_hi))
        if lv != 'n':
            report.append((asset, row, f'condensed ({lv})'))
    return out, report


def patch(d, msgs, where):
    """repoint every lui/addiu pair of `msgs` to where[line bytes]"""
    for m in msgs:
        for line, sites, need in zip(m.lines, m.sites, m.need_hi):
            va = where[line] if need is None else where[(line, need)]
            assert need is None or hi_of(va) == need, (hex(va), hex(need))
            for lui, lo in sites:
                o1, o2 = lui - DELTA, lo - DELTA
                x1, x2 = struct.unpack_from('<II', d, o1)[0], struct.unpack_from('<I', d, o2)[0]
                if x2 >> 26 == 13:                       # ori: zero-extended low half
                    hi, low = va >> 16, va & 0xFFFF
                else:
                    hi, low = ((va + 0x8000) >> 16) & 0xFFFF, va & 0xFFFF
                if need is None:
                    struct.pack_into('<I', d, o1, (x1 & 0xFFFF0000) | hi)
                struct.pack_into('<I', d, o2, (x2 & 0xFFFF0000) | low)


def check(lang):
    import elftext as ET
    d = ET.load()
    msgs, report = plan(d, lang)
    for m in msgs:
        n = sum(len(s) for s in m.sites)
        print(f'{m.asset.split(":")[1]:14s} {m.row:3d} {n} site(s)', [x.decode('latin1') for x in m.lines])
    for r in report:
        print('NOTE', *r)


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    check(sys.argv[1])
