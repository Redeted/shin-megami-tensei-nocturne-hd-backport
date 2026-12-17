"""Merciful difficulty (from Nocturne HD) for the PS2 ELF: a third MODE SELECT option and HD's Merciful rules.

HD (GameAssembly.dll, plain code) keeps the difficulty in a
config value (0 Merciful, 1 Normal, 2 Hard). Event flag 0xaf2 is ON for Merciful and Normal, so Merciful behaves
like Normal plus its own branches. Here Merciful = flag 0xaf2 (Normal rules) + flag MERC (0xaf9, used nowhere in
the ELF data or the scripts), saved with the game like every event flag. Ported rules:

  skill HP/MP damage (HD nbGetKoukaHp/Mp = PS2 0x266350/0x266878; unit index < 4 = player side)
      Normal: enemy attacker x0.7 (PS2 already)   Merciful: enemy attacker x0.3, player -> enemy x2.25,
      player -> player x0.25
  battle rewards (HD nbGetExpMakaItem = PS2 0x269448): Merciful EXP x3, Macca x5
  random encounters (HD fldProcess.ProcRandomEncountCheck = PS2 0x123cc0..): Merciful counts 0.3 of the distance
      walked (after the damage-floor and moon updates, which keep the full distance, as in HD)

MODE SELECT (mselProc, work = *(gp-0x442c), cursor at +0x54): rows top to bottom MERCIFUL, NORMAL, HARD. The
cursor keeps the PS2 values (0 Normal = default, 1 Hard) and adds 2 Merciful; row = (cursor + 1) % 3, so up/down
stay a plain -1/+1 with a wrap of 3. The choice the new-game setup reads (gp-0x4428: 0 Normal, 1 Hard) gets 2 for
Merciful; the setup (0x121560) sets 0xaf2 for 0 and 2 and MERC for 2. Labels: title/mslct_bg.tmx's label strip is
rebuilt as two 32-row bands (dim at v 448, bright at v 480), 3 slots of 168 px. Help: a 3-line table for Merciful
(HD TSELHELP_L0009) next to the Normal/Hard tables. Save list: header byte 7 = 2 and the slot label shows MERCIFUL.

  apply(elf_bytes, lang) -> new elf bytes            (run after voicehook)
  texture(lang)                                      writes work/out/LANG/dds3/title/mslct_bg.tmx
usage: merciful.py SRC_ELF DST_ELF LANG
"""
import os, sys, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT
import elfext as X, voicehook as VH, elfpatch as P, msgmatch as M

MERC = 0xaf9                    # new event flag: Merciful
NORMAL_FLAG = 0xaf2             # PS2: set = Normal rules (also set for Merciful), clear = Hard
FLAG_SET, FLAG_CLEAR = 0x1e0ed0, 0x1e0f10
FLAGS_GP = -0x5750              # *(gp-0x5750) + 0x840: event flag bit array
CHOICE_GP, WORK_GP = -0x4428, -0x442c
SPRITE, TEXT = 0x107da0, 0x2286c0
NORMAL_HELP, HARD_HELP = 0x342ff8, 0x343008
ROW_Y = (0x91, 0xb3, 0xd5)      # MERCIFUL, NORMAL, HARD (old NORMAL/HARD were 0xa2/0xc6, 30 px sprites)
SLOT_W, LABEL_H = 168, 0x1e
SLOT_U = (0, 168, 336)          # texture x of the MERCIFUL / NORMAL / HARD slots
DIM_V, BRIGHT_V = 448, 480
HELP_Y = (0x52, 0x5e, 0x6a)
HELP_COLOR = 0x64618780

# original words of every patched site (the ELF must be unpatched there)
ORIG = {
    0x2287d8: 0x28420002, 0x2287dc: 0x24020001, 0x2287e8: 0x28420002,       # cursor wrap 0..1
    0x229884: 0x54400006, 0x229888: 0x24020001,                             # confirm: cursor != 0 -> Hard
    0x22988c: 0x24040af2, 0x229890: 0x0c0783b4,                             # confirm: Normal -> set 0xaf2
    0x228988: 0x8d840054, 0x22898c: 0x10800006,                             # MODE SELECT labels + help
    0x2667ac: 0x0c0783d4, 0x2667b0: 0x24040af2,                             # skill HP damage, Normal x0.7
    0x266c0c: 0x0c0783d4, 0x266c10: 0x24040af2,                             # skill MP damage
    0x269580: 0x8ea200a4, 0x269584: 0x8ea300a0,                             # EXP / Macca added
    0x123f50: 0x8c620004, 0x123f54: 0x2842000a,                             # field: distance -> encounters
    0x121560: 0x0c08a922, 0x121564: 0x00000000,                             # new game: difficulty flags
    0x154ec8: 0x24020001, 0x154ecc: 0x10000004,                             # save header byte 7
    0x1567d4: 0x0c04ad6c,                                                   # save slot NORMAL/HARD label
}


class Asm(VH.Asm):
    def slti(self, t, s, imm): self.i(0x0A, s, t, imm)
    def xori(self, t, s, imm): self.i(0x0E, s, t, imm)
    def lb(self, t, off, s): self.i(0x20, s, t, off)
    def _f(self, w): self.w(w)
    def mtc1(self, t, fs): self.w(0x44800000 | VH.R[t] << 16 | fs << 11)
    def mfc1(self, t, fs): self.w(0x44000000 | VH.R[t] << 16 | fs << 11)
    def cvt_s_w(self, fd, fs): self.w(0x46800020 | fs << 11 | fd << 6)
    def cvt_w_s(self, fd, fs): self.w(0x46000024 | fs << 11 | fd << 6)
    def mul_s(self, fd, fs, ft): self.w(0x46000002 | ft << 16 | fs << 11 | fd << 6)

    def flag(self, n, reg='v0'):
        """reg = event flag n (0/1); touches reg only"""
        self.lw(reg, FLAGS_GP, 'gp')
        self.lw(reg, 0x840 + (n >> 5) * 4, reg)
        self.srl(reg, reg, n & 31)
        self.andi(reg, reg, 1)

    def fconst(self, x, f=1):
        """f<f> = x (float); uses at"""
        bits = struct.unpack('<I', struct.pack('<f', x))[0]
        self.lui('at', bits >> 16)
        self.ori('at', 'at', bits & 0xFFFF)
        self.mtc1('at', f)

    def la(self, reg, va):
        self.lui(reg, self.hi(va))
        self.addiu(reg, reg, self.lo(va))


def hd_rows(lang):
    data = LT.hd_text(lang)
    return [r[1] for r in data[f'common_{lang}:ETC_{lang.upper()}']['rows']]


def strings(lang):
    """-> (3 encoded help lines, encoded save-slot label)"""
    rows = hd_rows(lang)
    lim = P.MEASURED_LIMITS['MODESEL']
    lines = P.reflow(' '.join(M.strip_hd(x).strip() for x in rows[16].split('\n')), 3, lim)   # TSELHELP_L0009
    lines = [P.encode(x, lang, lim) for x in lines] + [b''] * (3 - len(lines))
    label = P.encode(M.strip_hd(rows[46]).upper(), lang, 100)                                   # TSELHELP_L0019
    return lines, label


def build(base, d, lang):
    u32 = lambda va: struct.unpack_from('<I', d, va - X.DELTA)[0]
    help_lines, label = strings(lang)
    blank = u32(NORMAL_HELP + 4)                       # the Normal table's blank-glyph line
    data = bytearray()
    table_off = len(data); data += bytes(12)
    offs = []
    for s in help_lines:
        offs.append(len(data)); data += s + b'\0'
    label_off = len(data); data += label + b'\0'
    while len(data) % 16:
        data += b'\0'
    for i, (o, s) in enumerate(zip(offs, help_lines)):
        struct.pack_into('<I', data, table_off + 4 * i, base + o if s else blank)
    MERC_HELP, LABEL = base + table_off, base + label_off

    a = Asm(base + len(data))
    sym = {}

    # skill damage: replaces "jal flagtest(0xaf2)" and the Normal x0.7 block. back = the min-1 / exit code.
    def damage(name, val, atk, tgt, back):
        sym[name] = a.pc
        a.flag(NORMAL_FLAG); a.beq('v0', 'zero', name + 'out'); a.nop()          # Hard: unchanged
        a.flag(MERC); a.bne('v0', 'zero', name + 'm'); a.nop()
        a.slti('at', atk, 4); a.bne('at', 'zero', name + 'out'); a.nop()          # Normal, player attacker
        a.fconst(0.7); a.b(name + 'mul'); a.nop()
        a.label(name + 'm')
        a.slti('at', atk, 4); a.beq('at', 'zero', name + 'enemy'); a.nop()
        a.slti('at', tgt, 4); a.beq('at', 'zero', name + 'foe'); a.nop()
        a.fconst(0.25); a.b(name + 'mul'); a.nop()                                 # player -> player
        a.label(name + 'foe'); a.fconst(2.25); a.b(name + 'mul'); a.nop()          # player -> enemy
        a.label(name + 'enemy'); a.fconst(0.3)                                     # enemy attacker
        a.label(name + 'mul')
        a.mtc1(val, 0); a.cvt_s_w(0, 0); a.mul_s(0, 0, 1); a.cvt_w_s(1, 0); a.mfc1(val, 1)
        a.label(name + 'out')
        a.j(back); a.nop()

    damage('HP', 's0', 's5', 's1', 0x2667e4)
    damage('MP', 's1', 's5', 's0', 0x266c44)

    # rewards: s0 = EXP, a1 = Macca of this enemy, about to be added to [s5+0xa4] / [s5+0xa0]
    sym['EXP'] = a.pc
    a.flag(MERC); a.beq('v0', 'zero', 'exp_out'); a.nop()
    a.sll('v0', 's0', 1); a.addu('s0', 's0', 'v0')                                  # EXP x3
    a.sll('v0', 'a1', 2); a.addu('a1', 'a1', 'v0')                                  # Macca x5
    a.label('exp_out')
    a.lw('v0', 0xa4, 's5'); a.lw('v1', 0xa0, 's5')
    a.j(0x269588); a.nop()

    # encounters: f20 = distance walked this frame (v1 must survive)
    sym['ENC'] = a.pc
    a.flag(MERC); a.beq('v0', 'zero', 'enc_out'); a.nop()
    a.fconst(0.3, 0); a.mul_s(20, 20, 0)
    a.label('enc_out')
    a.lw('v0', 4, 'v1'); a.slti('v0', 'v0', 0xa)
    a.j(0x123f58); a.nop()

    # new game: choice 0 Normal, 1 Hard, 2 Merciful (the function saved ra; jal is fine here)
    sym['NG'] = a.pc
    a.lw('v0', CHOICE_GP, 'gp'); a.addiu('at', 'zero', 1)
    a.beq('v0', 'at', 'ng_merc'); a.nop()
    a.jal(FLAG_SET); a.addiu('a0', 'zero', NORMAL_FLAG)
    a.label('ng_merc')
    a.lw('v0', CHOICE_GP, 'gp'); a.addiu('at', 'zero', 2)
    a.bne('v0', 'at', 'ng_clr'); a.nop()
    a.jal(FLAG_SET); a.addiu('a0', 'zero', MERC)
    a.b('ng_out'); a.nop()
    a.label('ng_clr')
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', MERC)
    a.label('ng_out')
    a.j(0x121578); a.nop()

    # MODE SELECT confirm: v0 = cursor (0 Normal, 1 Hard, 2 Merciful). The original clears 0xaf2 for any cursor
    # but 0, and the new-game setup (NG) can run before the confirm, so Merciful came out as Hard. Set both flags
    # here; the caller's frame keeps ra, this stub saves its own.
    sym['CONF'] = a.pc
    a.addiu('sp', 'sp', -0x10); a.sd('ra', 0, 'sp'); a.sd('s0', 8, 'sp')
    a.move('s0', 'v0'); a.addiu('at', 'zero', 1)
    a.bne('s0', 'at', 'conf_n'); a.nop()
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', NORMAL_FLAG)                  # Hard
    a.b('conf_m'); a.nop()
    a.label('conf_n')
    a.jal(FLAG_SET); a.addiu('a0', 'zero', NORMAL_FLAG)                    # Normal, Merciful
    a.label('conf_m')
    a.addiu('at', 'zero', 2)
    a.bne('s0', 'at', 'conf_c'); a.nop()
    a.jal(FLAG_SET); a.addiu('a0', 'zero', MERC)
    a.b('conf_out'); a.nop()
    a.label('conf_c')
    a.jal(FLAG_CLEAR); a.addiu('a0', 'zero', MERC)
    a.label('conf_out')
    a.ld('ra', 0, 'sp'); a.ld('s0', 8, 'sp')
    a.w(0x03e00008)                                                            # jr ra
    a.addiu('sp', 'sp', 0x10)

    # save header byte 7: 1 Normal, 2 Merciful (0 Hard is the other path); v1 = header
    sym['SAVEHDR'] = a.pc
    a.flag(MERC); a.addiu('v0', 'v0', 1); a.sb('v0', 7, 'v1')
    a.j(0x154ee0); a.nop()

    # save slot label: called instead of the text draw 0x12b5b0 on the NORMAL path; v1 = slot header
    sym['LBL'] = a.pc
    a.lb('at', 7, 'v1'); a.xori('at', 'at', 2)
    a.bne('at', 'zero', 'lbl_go'); a.nop()
    a.la('a3', LABEL)
    a.label('lbl_go')
    a.j(0x12b5b0); a.nop()

    # MODE SELECT labels and help. In: s0 = blinking colour of the selected label; the frame (0x40) has the
    # 8-byte argument slots at sp+0..0x20; s0 is saved by the function, everything else used here is scratch.
    sym['DRAW'] = a.pc
    for row, (cval, u) in enumerate(((2, SLOT_U[0]), (0, SLOT_U[1]), (1, SLOT_U[2]))):
        a.lw('t4', WORK_GP, 'gp'); a.lw('t5', 0x54, 't4')
        a.addiu('at', 'zero', cval)
        a.lui('t6', 0x8080); a.ori('t6', 't6', 0x8080); a.addiu('t1', 'zero', DIM_V)
        a.bne('t5', 'at', f'row{row}'); a.nop()
        a.move('t6', 's0'); a.addiu('t1', 'zero', BRIGHT_V)
        a.label(f'row{row}')
        for k in (0, 8, 0x10, 0x18):
            a.sw('t6', k, 'sp')
        a.lw('v0', 0x40, 't4'); a.sw('v0', 0x20, 'sp')
        a.addiu('a0', 'zero', 0x26); a.addiu('a1', 'zero', ROW_Y[row])
        a.addiu('a2', 'zero', SLOT_W); a.addiu('a3', 'zero', LABEL_H)
        a.addiu('t0', 'zero', u); a.addiu('t2', 'zero', SLOT_W); a.addiu('t3', 'zero', LABEL_H)
        a.jal(SPRITE); a.nop()
    a.lw('t4', WORK_GP, 'gp'); a.lw('t5', 0x54, 't4')
    a.la('s0', NORMAL_HELP)
    a.beq('t5', 'zero', 'help'); a.nop()
    a.la('s0', HARD_HELP)
    a.addiu('at', 'zero', 1)
    a.beq('t5', 'at', 'help'); a.nop()
    a.la('s0', MERC_HELP)
    a.label('help')
    for i, y in enumerate(HELP_Y):
        a.addiu('a0', 'zero', 0xef); a.addiu('a1', 'zero', y)
        a.lui('a2', HELP_COLOR >> 16); a.ori('a2', 'a2', HELP_COLOR & 0xFFFF)
        a.lw('a3', 4 * i, 's0')
        a.jal(TEXT); a.nop()
    a.j(0x228b68); a.nop()                     # epilogue: ld s0; ld ra; jr ra; addiu sp,0x40

    sym.update(MERC_HELP=MERC_HELP, LABEL=LABEL)
    return bytes(data) + a.blob(), sym


def apply(d, lang):
    d = bytes(d)
    for va, w in ORIG.items():
        cur, = struct.unpack_from('<I', d, va - X.DELTA)
        assert cur == w, f'{va:#x}: {cur:#010x}, expected {w:#010x} (already patched?)'
    base = (VH.next_va(d) + 15) & ~15
    blob, sym = build(base, d, lang)
    d, va = X.append(d, blob, 16)
    assert va == base, (hex(va), hex(base))
    d = bytearray(d)
    put = lambda va, w: struct.pack_into('<I', d, va - X.DELTA, w)
    j, jal = VH.j_word, lambda t: 0x03 << 26 | (t >> 2) & 0x3FFFFFF
    put(0x2287d8, 0x28420003); put(0x2287e8, 0x28420003)       # slti v0,v0,3
    put(0x2287dc, 0x24020002)                                   # cursor < 0 -> 2
    # confirm: lw v0,0x54(a2) (kept) ; jal CONF ; sw v0,-0x4428(gp) (choice = cursor) ; b 0x2298b0 ; li a1,0x7f
    put(0x229884, jal(sym['CONF'])); put(0x229888, 0xaf82bbd8)
    put(0x22988c, 0x10000008); put(0x229890, 0x2405007f)
    put(0x228988, j(sym['DRAW'])); put(0x22898c, 0x00628025)    # j DRAW ; or s0,v1,v0 (the colour)
    for site, name in ((0x2667ac, 'HP'), (0x266c0c, 'MP'), (0x269580, 'EXP'), (0x123f50, 'ENC'),
                       (0x121560, 'NG'), (0x154ec8, 'SAVEHDR')):
        put(site, j(sym[name])); put(site + 4, 0)
    put(0x1567d4, jal(sym['LBL']))
    return bytes(d), sym


# --- texture ---------------------------------------------------------------------------------------------

SRC_V = 0x1c7                                   # original label strip: v 455, 30 rows
SRC_DIM_NORMAL, SRC_BRIGHT_NORMAL = 0x0a, 0xf9  # 132-px NORMAL labels (marker + text), dim and bright
SRC_W = 0x84


def texture(lang):
    import dds3, tmxtext as T
    fs = dds3.DDS3(dds3.Iso(T.ISO))
    orig = T.read(fs.read('title/mslct_bg.tmx'))
    out = os.path.join(M.WORK, 'out', lang, 'dds3', 'title', 'mslct_bg.tmx')
    t = T.read(open(out, 'rb').read()) if os.path.exists(out) else T.read(fs.read('title/mslct_bg.tmx'))
    w = t['w']
    px, op = t['px'], orig['px']
    bg = op[(SRC_V + 2) * w + 505]               # strip background, right of the labels
    for y in range(DIM_V, 512):
        px[y * w:(y + 1) * w] = bytes([bg]) * w
    rows = hd_rows(lang)
    en = hd_rows('en')
    words = [M.strip_hd(rows[i]).upper() or M.strip_hd(en[i]) for i in (46, 47, 48)]   # MERCIFUL NORMAL HARD
    for band, src_u in ((DIM_V, SRC_DIM_NORMAL), (BRIGHT_V, SRC_BRIGHT_NORMAL)):
        for slot, word in zip(SLOT_U, words):
            for y in range(LABEL_H):
                so, do = (SRC_V + y) * w + src_u, (band + y) * w + slot
                px[do:do + SRC_W] = op[so:so + SRC_W]
            if word != 'NORMAL':
                box = (slot + 28, band + 4, slot + SLOT_W - 2, band + 26)
                r = T.redraw(t, box, 'NORMAL', word, 'serif_light', 'left', squeeze_first=0.8)
                print(f'  mslct_bg {band} {word!r} {r}')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, 'wb').write(T.write(t))
    return out


if __name__ == '__main__':
    src, dst, lang = sys.argv[1:4]
    d, sym = apply(open(src, 'rb').read(), lang)
    open(dst, 'wb').write(d)
    print({k: hex(v) for k, v in sym.items()})
    print('texture ->', texture(lang))
