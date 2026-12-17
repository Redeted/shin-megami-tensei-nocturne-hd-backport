"""In-game difficulty option (Nocturne HD's Config > DIFFICULTY) for the PS2 Config screen (Ajustes).

A 5th row, DIFFICULTY (HD CONFIG_L0013), goes between AUTO MEMORY and BACK. Left/right choose MERCIFUL / NORMAL /
HARD (HD DDS3CONFIGHELP_L0016..18) and set the event flags right away: 0xaf2 (Normal rules) and 0xaf9 (Merciful,
see merciful.py), which every difficulty site reads live and the save keeps. As in HD, any of the three can be
picked at any time. Run after merciful.py.

PS2 Config:
  input 0x29cc98: list (work+0x1c, cursor = lh 0x3e + lbu 0x40) made by 0x2418b8(list, 4, 4) at 0x29ca1c;
        pad 0x20 (left button, verified in game) 0x29cd68, 0x80 (right) 0x29cda0, confirm acts on row 3 (BACK) at 0x29cd40
  draw 0x29c700: 0x29c438(x 0, y, 0, help lines, row, value, alpha) per row; value from 0x29ba80(row, cfg)
  row 0x29c438: frame + label (0x29c2b0, label table 0x528f28), rows < 3: ON/OFF sprites (0x29c0e8),
        help bands + help text 0x29bb08 -> raw BMD reader 0x1c8498(row, 0x528d68)
Changes: 5 rows of 2 help lines each, 0x210 apart from y 0x268 (BACK stays where it was); our own help BMD
(the 3 old rows reflowed to 2 lines from HD, then MERCIFUL / NORMAL / HARD help as messages 3..5, shown for the
current choice); a 5-entry label table; the options drawn as text with the label font (0x1ca258), the current
one in the ON/OFF highlight colour.

  apply(elf_bytes, lang) -> (new elf bytes, symbols)
usage: cfgdiff.py SRC_ELF DST_ELF LANG
"""
import os, sys, struct, json, subprocess, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT
import elfext as X, voicehook as VH, elfpatch as P, msgmatch as M, hd2ps2 as H, charmap as C, merciful as MC

MERC, NORMAL_FLAG = MC.MERC, MC.NORMAL_FLAG
FLAG_SET, FLAG_CLEAR = MC.FLAG_SET, MC.FLAG_CLEAR
FLAG_WORD = 0x840 + (NORMAL_FLAG >> 5) * 4            # both flags live in this word
assert NORMAL_FLAG >> 5 == MERC >> 5
CFG_GP, CFG_OFF = -0x5750, 0x11ab8                    # config bits: *(gp-0x5750) + 0x11ab8
GETTER, ROW_DRAW, OPT_SPRITES, HELP_DRAW = 0x29ba80, 0x29c438, 0x29c0e8, 0x29bb08
FADE, TEXT, TEXT_SET, TEXT_END = 0x29b948, 0x1ca258, 0x1c7e38, 0x1c6ff8
LABELS = 0x528f28
ROW = 3                                               # the new row; BACK moves to 4
ROW_Y = (0x268, 0x478, 0x688, 0x898, 0xaa8)
ROW_LINES = (2, 2, 2, 2, 1)
HELP_BOX = (350, 2)        # charmap.px, lines: help text starts at window x 115, bands end near 530 (1.16 px/unit)
# option text: window x = 78 + units / 14.2 (label at 0x340 -> x 78); label font = 1.11 window px per charmap.px
X_UNITS, X0, LABEL_PX = 14.2, 78, 1.11
OPT_COL, OPT_RIGHT, OPT_GAP = 292, 535, 16            # ON/OFF column, right limit, gap after the label (window px)
CHOSEN, DIM = 0x76a5a900, 0x3f3e5000                  # RGBA (A from the fade): ON/OFF highlight / dim grey

ORIG = {
    0x29ca1c: 0x24050004, 0x29ca20: 0x24060004,       # list: 4 rows, 4 visible
    0x29cd40: 0x24020003,                             # confirm: BACK row
    0x29cd9c: 0x24020003, 0x29cdc8: 0x24020003,       # left/right: no toggle on BACK
    0x29cd68: 0x3c02002f, 0x29cd6c: 0x80435834,       # right
    0x29cda0: 0x80435835, 0x29cda4: 0x0463001c,       # left
    0x29c754: 0x8f85a8b0, 0x29c758: 0x3c100001, 0x29c75c: 0x0000202d, 0x29c760: 0x36101ab8,
    0x29c764: 0x3c110053, 0x29c768: 0x00b02821, 0x29c76c: 0x0c0a6ea0,   # draw: the 4 row calls start here
    0x29c494: 0x28f10003,                             # row < 3: options + help
    0x29c4d0: 0x0c0a703a,                             # jal 0x29c0e8 (ON/OFF sprites)
    0x29c5bc: 0x0c0a6ec2,                             # jal 0x29bb08 (help text)
    0x29bb60: 0x3c050053, 0x29bb64: 0x24a58d68,       # help BMD 0x528d68
    0x29c3c4: 0x3c080053, 0x29c3cc: 0x8d088f28,       # label table 0x528f28
}


class Asm(MC.Asm):
    def subu(self, d, s, t): self.r(0x23, s, t, d)
    def jr(self, s): self.r(0x08, s)
    def bgez(self, s, lab): self._br(0x01, s, 1, lab)
    def bltz(self, s, lab): self._br(0x01, s, 0, lab)

    def _br(self, op, s, t, lab):
        self.fix.append((len(self.words), lab))
        self.w(op << 26 | VH.R[s] << 21 | (VH.R[t] if isinstance(t, str) else t) << 16)

    def diff(self):
        """v0 = 0 Merciful, 1 Normal, 2 Hard; uses v1"""
        n = f'dv{len(self.words)}'
        self.lw('v1', MC.FLAGS_GP, 'gp'); self.lw('v1', FLAG_WORD, 'v1')
        self.srl('v0', 'v1', MERC & 31); self.andi('v0', 'v0', 1)
        self.bne('v0', 'zero', n); self.move('v0', 'zero')
        self.srl('v1', 'v1', NORMAL_FLAG & 31); self.andi('v1', 'v1', 1)
        self.addiu('v0', 'zero', 2); self.subu('v0', 'v0', 'v1')
        self.label(n)


# --- text --------------------------------------------------------------------------------------------------

def hd_rows(lang):
    data = LT.hd_text(lang)
    U, rows = lang.upper(), {}
    for k in (f'common_{lang}:DDS3CONFIGHELP_{U}', f'common_steam_{lang}:DDS3CONFIGHELP_STEAM_{U}',
              f'common_{lang}:CONFIG_{U}'):
        for r in data.get(k, {}).get('rows', []):
            rows.setdefault(r[0], r[1])
    return rows


def text(lang):
    """-> (label, [3 option words], [6 help entries as lists of msg-syntax lines])"""
    rows, en = hd_rows(lang), hd_rows('en')
    get = lambda k: rows.get(k) or en[k]
    label = M.strip_hd(get('CONFIG_L0013')).strip()
    words = [M.strip_hd(get(f'DDS3CONFIGHELP_L{i:04d}')).strip().upper() for i in (16, 17, 18)]
    H.HELP_BOX = HELP_BOX
    helps = []
    for i in (0, 1, 2, 11, 12, 13):
        H.HELP_LOG.clear()
        ls = H.help_lines(get(f'DDS3CONFIGHELP_L{i:04d}'))
        if H.HELP_LOG[-1][1] == 'c2!':
            print(f'  cfgdiff: help L{i:04d} does not fit {HELP_BOX}:', ls)
        helps.append([l if '[' in l else C.msg(H.to_ascii(l)) for l in ls])
    return label, words, helps


def help_bmd(helps):
    """compile the 6 help entries -> BMD bytes (raw-reader layout: offsets from base + 0x20)"""
    src = ''.join(f'[msg cfg_{i:02d}]\n[f 0 8 65278][f 0 6 65025]' + '[n]'.join(ls) + '[n][e]\n\n'
                  for i, ls in enumerate(helps))
    with tempfile.TemporaryDirectory() as tmp:
        msg, out = os.path.join(tmp, 'cfg.msg'), os.path.join(tmp, 'cfg.bmd')
        open(msg, 'w', encoding='utf-8').write(src)
        for _ in range(2):                         # the compiler fails now and then for no reason
            r = subprocess.run([H.ASC, '-Compile', '-In', msg, '-Library', 'SMT3', '-OutFormat', 'V1', '-Out', out],
                               capture_output=True)
            if os.path.exists(out):
                return open(out, 'rb').read()
    raise SystemExit('cfgdiff: help BMD did not compile: ' + r.stdout.replace(b'\0', b'').decode('utf-8', 'replace'))


def option_layout(lang, label, words):
    """-> (label bytes, [(x units, bytes, option index or -1)]): the three words with ' / ' between"""
    lab = P.encode(label, lang, P.MEASURED_LIMITS['CONFIG'])
    label_end = X0 + C.px(H.to_ascii(label)) * LABEL_PX
    plain = [H.to_ascii(w) for w in words]
    for lv in ('n', 'c1', 'c2'):
        ws = [C.px(w, lv) * LABEL_PX for w in plain]
        sep = C.px(' / ') * LABEL_PX
        total = sum(ws) + 2 * sep
        x = max(label_end + OPT_GAP, min(OPT_COL, OPT_RIGHT - total))
        if x + total <= OPT_RIGHT:
            break
    else:
        print(f'  cfgdiff: options overflow by {x + total - OPT_RIGHT:.0f} px ({lang})')
    items = []
    for i, (w, wpx) in enumerate(zip(plain, ws)):
        items.append((x, C.to_bytes(w, lv), i))
        x += wpx
        if i < 2:
            items.append((x, b' / ', -1))
            x += sep
    units = lambda sx: int(round(0x340 + (sx - X0) * X_UNITS))
    return lab, [(units(sx), b, i) for sx, b, i in items], lv


# --- code ---------------------------------------------------------------------------------------------------

def build(base, d, lang):
    u32 = lambda va: struct.unpack_from('<I', d, va - X.DELTA)[0]
    label, words, helps = text(lang)
    lab, items, lv = option_layout(lang, label, words)
    bmd = help_bmd(helps)

    data = bytearray()
    def put(b, align=4):
        data.extend(b'\0' * ((-len(data)) % align))
        o = len(data); data.extend(b)
        return base + o
    BMD = put(bmd, 16)
    table = [u32(LABELS + 8 * r + k) for r in range(4) for k in (0, 4)]       # (str, n) x 4 as the ELF has them
    LABEL_STR = put(lab + b'\0')
    STRS = [put(b + b'\0') for _, b, _ in items]
    TABLE = put(struct.pack('<10I', *table[:6], LABEL_STR, 3, *table[6:8]), 16)
    data.extend(b'\0' * ((-len(data)) % 16))

    a = Asm(base + len(data))
    sym = dict(BMD=BMD, TABLE=TABLE)

    # rows: replaces the 4 calls of the draw function; a0 = alpha
    sym['ROWS'] = a.pc
    a.addiu('sp', 'sp', -0x30); a.sd('ra', 0x20, 'sp'); a.sd('s2', 0x10, 'sp')
    a.move('s2', 'a0')
    for r, (y, n) in enumerate(zip(ROW_Y, ROW_LINES)):
        if r < 3:
            a.lw('a1', CFG_GP, 'gp'); a.lui('at', CFG_OFF >> 16); a.ori('at', 'at', CFG_OFF & 0xFFFF)
            a.addu('a1', 'a1', 'at')
            a.jal(GETTER); a.addiu('a0', 'zero', r)
            a.move('t1', 'v0')
        elif r == ROW:
            a.diff(); a.move('t1', 'v0')
        else:
            a.addiu('t1', 'zero', -1)
        a.move('a0', 'zero'); a.addiu('a1', 'zero', y); a.move('a2', 'zero'); a.addiu('a3', 'zero', n)
        a.addiu('t0', 'zero', r); a.move('t2', 's2')
        a.jal(ROW_DRAW); a.nop()
    a.ld('s2', 0x10, 'sp'); a.ld('ra', 0x20, 'sp')
    a.jr('ra'); a.addiu('sp', 'sp', 0x30)

    # options: instead of the ON/OFF sprites; a0 x, a1 y, a2 depth, a3 row, t0 value, t1 alpha
    sym['OPTS'] = a.pc
    a.addiu('at', 'zero', ROW)
    a.beq('a3', 'at', 'opts'); a.nop()
    a.j(OPT_SPRITES); a.nop()
    a.label('opts')
    a.addiu('sp', 'sp', -0x50)
    for k, r in enumerate(('s0', 's1', 's2', 's3', 's4', 's5')):
        a.sd(r, 8 * k, 'sp')
    a.sd('ra', 0x40, 'sp')
    a.move('s0', 'a0'); a.move('s1', 'a1'); a.move('s2', 'a2'); a.move('s3', 't0'); a.move('s4', 't1')
    a.jal(FADE); a.nop()
    a.move('s5', 'v0')
    for k, ((xu, _, idx), sva) in enumerate(zip(items, STRS)):
        a.lui('a3', DIM >> 16); a.ori('a3', 'a3', DIM & 0xFFFF)
        if idx >= 0:
            a.addiu('at', 'zero', idx)
            a.bne('s3', 'at', f'col{k}'); a.nop()
            a.lui('a3', CHOSEN >> 16); a.ori('a3', 'a3', CHOSEN & 0xFFFF)
            a.label(f'col{k}')
        a.or_('a3', 'a3', 's5')
        a.addiu('a0', 's0', xu); a.addiu('a1', 's1', 8); a.move('a2', 's2')
        a.la('t0', sva); a.move('t1', 'zero')
        a.jal(TEXT); a.nop()
        a.sw('v0', 0x30, 'sp')
        a.move('a0', 'v0'); a.addiu('a1', 'zero', 1)
        a.jal(TEXT_SET); a.move('a2', 's4')
        a.jal(TEXT_END); a.lw('a0', 0x30, 'sp')
    for k, r in enumerate(('s0', 's1', 's2', 's3', 's4', 's5')):
        a.ld(r, 8 * k, 'sp')
    a.ld('ra', 0x40, 'sp')
    a.jr('ra'); a.addiu('sp', 'sp', 0x50)

    # help text: row 3 shows message 3 + current choice
    sym['HELPW'] = a.pc
    a.addiu('at', 'zero', ROW)
    a.bne('a3', 'at', 'help_go'); a.nop()
    a.diff(); a.addiu('a3', 'v0', ROW)
    a.label('help_go')
    a.j(HELP_DRAW); a.nop()

    # pad 0x20 handler (from 0x29cd68; the LEFT button, it moves toward MERCIFUL); s0 = cursor row, s2 = sound
    sym['PAD20'] = a.pc
    a.lui('v0', 0x2f); a.lb('v1', 0x5834, 'v0')
    a.bgez('v1', 'skip'); a.nop()
    a.addiu('at', 'zero', ROW)
    a.beq('s0', 'at', 'dright'); a.nop()
    a.j(0x29cd78); a.nop()
    a.label('dright')
    a.b('change'); a.addiu('a0', 'zero', -1)

    # pad 0x80 handler (from 0x29cda0, v0 = 0x2f0000; the RIGHT button, toward HARD)
    sym['PAD80'] = a.pc
    a.lb('v1', 0x5835, 'v0')
    a.bgez('v1', 'skip'); a.nop()
    a.addiu('at', 'zero', ROW)
    a.beq('s0', 'at', 'dleft'); a.nop()
    a.j(0x29cdac); a.nop()
    a.label('dleft')
    a.b('change'); a.addiu('a0', 'zero', 1)

    a.label('skip')
    a.move('s2', 'zero')
    a.j(0x29ce18); a.nop()

    # a0 = -1 / +1: new choice -> flags (the handler saved ra; jal is fine)
    a.label('change')
    a.diff(); a.addu('v0', 'v0', 'a0')
    a.bltz('v0', 'skip'); a.nop()
    a.slti('at', 'v0', 3)
    a.beq('at', 'zero', 'skip'); a.nop()
    a.beq('v0', 'zero', 'to_merc'); a.addiu('at', 'zero', 1)
    a.beq('v0', 'at', 'to_normal'); a.nop()
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', NORMAL_FLAG)                       # Hard
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', MERC)
    a.j(0x29ce18); a.nop()
    a.label('to_merc')
    a.jal(FLAG_SET); a.addiu('a0', 'zero', NORMAL_FLAG)
    a.jal(FLAG_SET); a.addiu('a0', 'zero', MERC)
    a.j(0x29ce18); a.nop()
    a.label('to_normal')
    a.jal(FLAG_SET); a.addiu('a0', 'zero', NORMAL_FLAG)
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', MERC)
    a.j(0x29ce18); a.nop()

    info = dict(label=label, words=words, level=lv, x=[hex(x) for x, _, _ in items], help_lines=helps)
    return bytes(data) + a.blob(), sym, info


def apply(d, lang):
    d = bytes(d)
    for va, w in ORIG.items():
        cur, = struct.unpack_from('<I', d, va - X.DELTA)
        assert cur == w, f'{va:#x}: {cur:#010x}, expected {w:#010x} (already patched?)'
    base = (VH.next_va(d) + 15) & ~15
    blob, sym, info = build(base, d, lang)
    d, va = X.append(d, blob, 16)
    assert va == base, (hex(va), hex(base))
    d = bytearray(d)
    put = lambda va, w: struct.pack_into('<I', d, va - X.DELTA, w)
    j, jal = VH.j_word, lambda t: 0x03 << 26 | (t >> 2) & 0x3FFFFFF
    hi, lo = lambda v: ((v + 0x8000) >> 16) & 0xFFFF, lambda v: v & 0xFFFF
    put(0x29ca1c, 0x24050005); put(0x29ca20, 0x24060005)             # 5 rows, 5 visible
    for site in (0x29cd40, 0x29cd9c, 0x29cdc8):
        put(site, 0x24020004)                                       # BACK is row 4
    put(0x29cd68, j(sym['PAD20'])); put(0x29cd6c, 0)
    put(0x29cda0, j(sym['PAD80'])); put(0x29cda4, 0)
    # draw: jal ROWS (a0 = alpha); then s1 = 0x528d60, s0 = 0x340000 as the old code left them; on at 0x29c818
    for k, w in enumerate((jal(sym['ROWS']), 0x0240202d, 0x3c110053, 0x26318d60, 0x3c100034,
                           j(0x29c818), 0)):
        put(0x29c754 + 4 * k, w)
    put(0x29c494, 0x28f10004)                                       # slti s1,a3,4
    put(0x29c4d0, jal(sym['OPTS']))
    put(0x29c5bc, jal(sym['HELPW']))
    put(0x29bb60, 0x3c050000 | hi(sym['BMD'])); put(0x29bb64, 0x24a50000 | lo(sym['BMD']))
    put(0x29c3c4, 0x3c080000 | hi(sym['TABLE'])); put(0x29c3cc, 0x8d080000 | lo(sym['TABLE']))
    return bytes(d), sym, info


def check(d, sym):
    """read the help BMD back the way 0x1c8498 does"""
    import elfcheck
    mem = bytearray(d)                                   # va - DELTA addressing, extra segment loaded at its va
    for _, (typ, off, va, _, fsz, *_r) in X.phdrs(d):
        if typ == 1 and va - X.DELTA != off:
            mem.extend(b'\0' * max(0, va - X.DELTA + fsz - len(mem)))
            mem[va - X.DELTA:va - X.DELTA + fsz] = d[off:off + fsz]
    pages = elfcheck.pages_of(mem, sym['BMD'], False)
    assert len(pages) == 6 and not elfcheck.MISALIGNED, (len(pages), elfcheck.MISALIGNED)
    return [(n.decode(), [p.split(b'\0')[0] for p in ps]) for n, ps in pages]


if __name__ == '__main__':
    src, dst, lang = sys.argv[1:4]
    d, sym, info = apply(open(src, 'rb').read(), lang)
    for n, ps in check(d, sym):
        print(' ', n, ps)
    open(dst, 'wb').write(d)
    print({k: hex(v) for k, v in sym.items()})
    print({k: v for k, v in info.items() if k != 'help_lines'})
