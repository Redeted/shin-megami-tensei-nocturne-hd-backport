"""EE code for voiced message pages: a page that holds the message code [f 0 25 N] plays sound/VO/XXXX (see voicepack.py).

The game already streams ADPCM files from DDS3 through the sound driver (sdfAdpcm on the IOP): the staff roll plays
STAFF.ADB, some events MDD_*.ADB, with adpcmPlay(name, volume) = 0x2c2120 (name relative to /sound/; refused while
the EE still has a stream file open, flag -0x27a8(gp)) and adpcmStop() = 0x2c2180. Three hooks:

  A  message layout, unknown-code path (0x1c8ca0, once per page when the page opens): code 0xF219 -> PENDING = N+1
     (0xF21A: page that closes by itself, never cut; 0xF21B: start at once, for battle where no script runs)
  B  script interpreter entry (0x10a998, every script step, every frame): if PENDING: stop the clip that plays
     (PLAYING), else, once the driver has closed the previous stream, adpcmPlay("VO/XXXX") and PENDING = 0
  C  MSG command, message dismissed by the player (0x1cd360): cancel PENDING and stop the clip that plays

The code sits in elfext's extra segment. No assembler is needed: the few instructions are encoded here.

  apply(elf_bytes, volume=0x7f) -> new elf bytes
"""
import os, sys, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import elfext as X

CODE = 0xF219                   # [f 0 25 N]: first byte 0xF0 | (1 arg + 1), second byte 25
CODE_AUTO = 0xF21A              # [f 0 26 N]: same, for a page that closes without input (its clip is never cut)
AUTO = 0x8000                   # PENDING flag for CODE_AUTO
CODE_NOW = 0xF21B               # [f 0 27 N]: start at once from hook A (battle: no script runs, so hook B never does)
ADPCM_PLAY, ADPCM_STOP, BUSY_GP = 0x2c2120, 0x2c2180, -0x27a8
SITE_A, BACK_A = 0x1c8ca0, 0x1c8cac
SITE_B, BACK_B = 0x10a998, 0x10a9a0
SITE_C, BACK_C = 0x1cd360, 0x1cd368
ORIG = {  # va: original word (checked before patching)
    0x1c8ca0: 0x2502ffff,   # addiu v0,t0,-1
    0x1c8ca4: 0x00021040,   # sll v0,v0,1
    0x1c8ca8: 0x00621821,   # addu v1,v1,v0
    0x10a998: 0x27bdffd0,   # addiu sp,sp,-0x30
    0x10a99c: 0xffb10008,   # sd s1,8(sp)
    0x1cd360: 0xa0400010,   # sb zero,0x10(v0)
    0x1cd364: 0x24020001,   # addiu v0,zero,1
}

R = {n: i for i, n in enumerate('zero at v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 s0 s1 s2 s3 s4 s5 s6 s7 '
                                 't8 t9 k0 k1 gp sp fp ra'.split())}


class Asm:
    def __init__(self, base):
        self.base, self.words, self.labels, self.fix = base, [], {}, []

    @property
    def pc(self):
        return self.base + 4 * len(self.words)

    def label(self, n):
        self.labels[n] = self.pc

    def w(self, x):
        self.words.append(x & 0xFFFFFFFF)

    def r(self, fn, rs=0, rt=0, rd=0, sa=0):
        self.w((R[rs] if isinstance(rs, str) else rs) << 21 | (R[rt] if isinstance(rt, str) else rt) << 16
               | (R[rd] if isinstance(rd, str) else rd) << 11 | sa << 6 | fn)

    def i(self, op, rs, rt, imm):
        self.w(op << 26 | R[rs] << 21 | R[rt] << 16 | (imm & 0xFFFF))

    # instructions
    def nop(self): self.w(0)
    def addu(self, d, s, t): self.r(0x21, s, t, d)
    def or_(self, d, s, t): self.r(0x25, s, t, d)
    def sll(self, d, t, sa): self.r(0x00, 0, t, d, sa)
    def srl(self, d, t, sa): self.r(0x02, 0, t, d, sa)
    def move(self, d, s): self.addu(d, s, 'zero')
    def mfhi(self, d): self.r(0x10, 0, 0, d)
    def mthi(self, s): self.r(0x11, s, 0, 0)
    def mflo(self, d): self.r(0x12, 0, 0, d)
    def mtlo(self, s): self.r(0x13, s, 0, 0)
    def addiu(self, t, s, imm): self.i(0x09, s, t, imm)
    def andi(self, t, s, imm): self.i(0x0C, s, t, imm)
    def ori(self, t, s, imm): self.i(0x0D, s, t, imm)
    def lui(self, t, imm): self.i(0x0F, 'zero', t, imm)
    def lw(self, t, off, s): self.i(0x23, s, t, off)
    def lbu(self, t, off, s): self.i(0x24, s, t, off)
    def sb(self, t, off, s): self.i(0x28, s, t, off)
    def sw(self, t, off, s): self.i(0x2B, s, t, off)
    def ld(self, t, off, s): self.i(0x37, s, t, off)
    def sd(self, t, off, s): self.i(0x3F, s, t, off)

    def j(self, target): self.w(0x02 << 26 | (target >> 2) & 0x3FFFFFF)
    def jal(self, target): self.w(0x03 << 26 | (target >> 2) & 0x3FFFFFF)

    def _br(self, op, s, t, lab):
        self.fix.append((len(self.words), lab))
        self.i(op, s, t, 0)

    def beq(self, s, t, lab): self._br(0x04, s, t, lab)
    def bne(self, s, t, lab): self._br(0x05, s, t, lab)
    def b(self, lab): self.beq('zero', 'zero', lab)

    def hi(self, va): return ((va + 0x8000) >> 16) & 0xFFFF
    def lo(self, va): return va & 0xFFFF

    def blob(self):
        for k, lab in self.fix:
            off = (self.labels[lab] - (self.base + 4 * k + 4)) >> 2
            assert -0x8000 <= off < 0x8000
            self.words[k] = (self.words[k] & 0xFFFF0000) | (off & 0xFFFF)
        return struct.pack(f'<{len(self.words)}I', *self.words)


def j_word(target):
    return 0x02 << 26 | (target >> 2) & 0x3FFFFFF


def next_va(d):
    seg = X.segment(d)
    return X.EXT_VA if seg is None else seg[1][2] + seg[1][4]


def build(base, volume):
    """-> (blob, {name: va})"""
    data = bytearray()
    PENDING, PLAYING, NAME, HEX = base, base + 4, base + 8, base + 16
    SAVE = base + 40                                  # register save area of the play-now path (8-byte slots)
    SAVED = 'v0 v1 a0 a1 a2 a3 t0 t1 t2 t3 t4 t5 t6 t7 t8 t9 ra'.split()
    data += struct.pack('<II', 0, 0) + b'VO/0000\0' + b'0123456789ABCDEF' + bytes(8) + bytes(8 * (len(SAVED) + 2))
    a = Asm(base + len(data))
    sym = {}

    # A: page layout, unknown message code. In: a0 = code, t0 = args + 1 (halfwords), v1 = offset of the first
    # arg byte in the text at 0x10(s1). The site's own first instruction (addiu v0,t0,-1) runs in the j delay slot.
    # [f 0 25 N] -> PENDING = N+1; [f 0 26 N] (page closes without input) -> PENDING = (N+1) | 0x8000.
    # The non-matching path may only touch at (the site's registers are live).
    sym['A'] = a.pc
    a.sll('v0', 'v0', 1)
    a.ori('at', 'zero', CODE)
    a.beq('a0', 'at', 'A_go'); a.nop()
    a.ori('at', 'zero', CODE_AUTO)
    a.beq('a0', 'at', 'A_go'); a.nop()
    a.ori('at', 'zero', CODE_NOW)
    a.bne('a0', 'at', 'A_out'); a.nop()
    a.label('A_go')
    a.lw('t1', 0x10, 's1')
    a.addu('t1', 't1', 'v1')
    a.lbu('t2', 0, 't1')
    a.lbu('t3', 1, 't1')
    a.addiu('t2', 't2', -1)
    a.addiu('t3', 't3', -1)
    a.sll('t3', 't3', 8)
    a.or_('t2', 't2', 't3')
    a.addiu('t2', 't2', 1)
    a.ori('at', 'zero', CODE_AUTO)
    a.bne('a0', 'at', 'A_st'); a.nop()
    a.ori('t2', 't2', AUTO)
    a.label('A_st')
    a.ori('at', 'zero', CODE_NOW)
    a.beq('a0', 'at', 'A_now'); a.nop()
    a.lui('at', a.hi(PENDING))
    a.sw('t2', a.lo(PENDING), 'at')
    a.label('A_out')
    a.addu('v1', 'v1', 'v0')
    a.j(BACK_A); a.nop()

    # play now (code 27): every caller-saved register and HI/LO kept, then like B without the wait: if no stream is
    # open, adpcmPlay and PLAYING = 2 (never cut by C or B); if one is, the line is skipped (it cannot wait here)
    a.label('A_now')
    for k, r in enumerate(SAVED):
        a.lui('at', a.hi(SAVE + 8 * k)); a.sd(r, a.lo(SAVE + 8 * k), 'at')
    a.mfhi('t0'); a.lui('at', a.hi(SAVE + 8 * len(SAVED))); a.sd('t0', a.lo(SAVE + 8 * len(SAVED)), 'at')
    a.mflo('t0'); a.lui('at', a.hi(SAVE + 8 * len(SAVED) + 8)); a.sd('t0', a.lo(SAVE + 8 * len(SAVED) + 8), 'at')
    a.lw('t3', BUSY_GP, 'gp')
    a.bne('t3', 'zero', 'N_done'); a.nop()
    a.addiu('t0', 't2', -1)
    a.andi('t0', 't0', 0x7FFF)
    a.lui('t2', a.hi(NAME)); a.addiu('t2', 't2', a.lo(NAME))
    a.lui('t3', a.hi(HEX)); a.addiu('t3', 't3', a.lo(HEX))
    for k, sh in enumerate((12, 8, 4, 0)):
        if sh:
            a.srl('t4', 't0', sh); a.andi('t4', 't4', 15)
        else:
            a.andi('t4', 't0', 15)
        a.addu('t4', 't4', 't3')
        a.lbu('t4', 0, 't4')
        a.sb('t4', 3 + k, 't2')
    a.move('a0', 't2')
    a.jal(ADPCM_PLAY); a.ori('a1', 'zero', volume)
    a.bne('v0', 'zero', 'N_done'); a.nop()
    a.ori('t1', 'zero', 2)
    a.lui('at', a.hi(PLAYING)); a.sw('t1', a.lo(PLAYING), 'at')
    a.lui('at', a.hi(PENDING)); a.sw('zero', a.lo(PENDING), 'at')
    a.label('N_done')
    a.lui('at', a.hi(SAVE + 8 * len(SAVED))); a.ld('t0', a.lo(SAVE + 8 * len(SAVED)), 'at'); a.mthi('t0')
    a.lui('at', a.hi(SAVE + 8 * len(SAVED) + 8)); a.ld('t0', a.lo(SAVE + 8 * len(SAVED) + 8), 'at'); a.mtlo('t0')
    for k, r in enumerate(SAVED):
        a.lui('at', a.hi(SAVE + 8 * k)); a.ld(r, a.lo(SAVE + 8 * k), 'at')
    a.b('A_out'); a.nop()

    # B: script step. a0 = script context, kept. PLAYING: 0 none, 1 clip of a page the player closes, 2 clip of a
    # page that closes by itself (never cut: a new page waits until it has finished streaming).
    sym['B'] = a.pc
    a.lui('at', a.hi(PENDING))
    a.lw('t0', a.lo(PENDING), 'at')
    a.beq('t0', 'zero', 'B_ret'); a.nop()
    a.addiu('sp', 'sp', -0x20)
    a.sd('ra', 0, 'sp'); a.sd('a0', 8, 'sp'); a.sd('s0', 0x10, 'sp')
    a.move('s0', 't0')
    a.lui('at', a.hi(PLAYING))
    a.lw('t1', a.lo(PLAYING), 'at')
    a.beq('t1', 'zero', 'B_try'); a.nop()
    a.ori('t2', 'zero', 2)
    a.bne('t1', 't2', 'B_stop'); a.nop()
    a.lw('t3', BUSY_GP, 'gp')
    a.bne('t3', 'zero', 'B_out'); a.nop()          # auto clip still streaming: wait for it
    a.lui('at', a.hi(PLAYING))
    a.sw('zero', a.lo(PLAYING), 'at')
    a.b('B_try'); a.nop()
    a.label('B_stop')
    a.lui('at', a.hi(PLAYING))
    a.sw('zero', a.lo(PLAYING), 'at')
    a.jal(ADPCM_STOP); a.nop()
    a.b('B_out'); a.nop()
    a.label('B_try')
    a.lw('t1', BUSY_GP, 'gp')
    a.bne('t1', 'zero', 'B_out'); a.nop()
    a.addiu('t0', 's0', -1)
    a.andi('t0', 't0', 0x7FFF)
    a.lui('t2', a.hi(NAME)); a.addiu('t2', 't2', a.lo(NAME))
    a.lui('t3', a.hi(HEX)); a.addiu('t3', 't3', a.lo(HEX))
    for k, sh in enumerate((12, 8, 4, 0)):
        if sh:
            a.srl('t4', 't0', sh); a.andi('t4', 't4', 15)
        else:
            a.andi('t4', 't0', 15)
        a.addu('t4', 't4', 't3')
        a.lbu('t4', 0, 't4')
        a.sb('t4', 3 + k, 't2')
    a.move('a0', 't2')
    a.jal(ADPCM_PLAY); a.ori('a1', 'zero', volume)
    a.bne('v0', 'zero', 'B_out'); a.nop()          # refused: try again on the next step
    a.lui('at', a.hi(PENDING))
    a.sw('zero', a.lo(PENDING), 'at')
    a.srl('t1', 's0', 15)
    a.andi('t1', 't1', 1)
    a.addiu('t1', 't1', 1)                          # 1, or 2 for an auto page
    a.lui('at', a.hi(PLAYING))
    a.sw('t1', a.lo(PLAYING), 'at')
    a.label('B_out')
    a.ld('ra', 0, 'sp'); a.ld('a0', 8, 'sp'); a.ld('s0', 0x10, 'sp')
    a.addiu('sp', 'sp', 0x20)
    a.label('B_ret')
    a.addiu('sp', 'sp', -0x30)                      # the site's own two instructions
    a.j(BACK_B); a.sd('s1', 8, 'sp')

    # C: a MSG command's page has ended (the game runs this for pages the player closes AND for pages that close
    # by themselves). v0 = window status pointer (its sb ran in the j delay slot), free until the final li;
    # ra is reloaded by the caller. Uses only at, t0, v0.
    #   pending clip of an auto page (not started yet) -> keep it
    #   auto clip playing and nothing pending          -> its own page ended without input: keep playing
    #   otherwise (the player closed a page)           -> cancel the pending clip, stop the one that plays
    sym['C'] = a.pc
    a.lui('at', a.hi(PENDING))
    a.lw('t0', a.lo(PENDING), 'at')
    a.andi('v0', 't0', AUTO)
    a.bne('v0', 'zero', 'C_out'); a.nop()
    a.lui('at', a.hi(PLAYING))
    a.lw('v0', a.lo(PLAYING), 'at')
    a.addiu('v0', 'v0', -2)
    a.bne('v0', 'zero', 'C_norm'); a.nop()
    a.beq('t0', 'zero', 'C_out'); a.nop()
    a.label('C_norm')
    a.lui('at', a.hi(PENDING))
    a.sw('zero', a.lo(PENDING), 'at')
    a.lui('at', a.hi(PLAYING))
    a.lw('t0', a.lo(PLAYING), 'at')
    a.beq('t0', 'zero', 'C_out'); a.nop()
    a.sw('zero', a.lo(PLAYING), 'at')
    a.jal(ADPCM_STOP); a.nop()
    a.label('C_out')
    a.j(BACK_C); a.addiu('v0', 'zero', 1)

    sym.update(PENDING=PENDING, PLAYING=PLAYING, NAME=NAME)
    return bytes(data) + a.blob(), sym


def apply(d, volume=0x7f):
    d = bytes(d)
    for va, w in ORIG.items():
        cur, = struct.unpack_from('<I', d, va - X.DELTA)
        assert cur == w, f'{va:#x}: {cur:#010x}, expected {w:#010x} (already patched?)'
    base = (next_va(d) + 15) & ~15
    blob, sym = build(base, volume)
    d, va = X.append(d, blob, 16)
    assert va == base, (hex(va), hex(base))
    d = bytearray(d)
    put = lambda va, w: struct.pack_into('<I', d, va - X.DELTA, w)
    put(SITE_A, j_word(sym['A'])); put(SITE_A + 4, ORIG[SITE_A])            # j A ; addiu v0,t0,-1
    put(SITE_B, j_word(sym['B'])); put(SITE_B + 4, 0)                       # j B ; nop
    put(SITE_C, j_word(sym['C'])); put(SITE_C + 4, ORIG[SITE_C])            # j C ; sb zero,0x10(v0)
    return bytes(d), sym


if __name__ == '__main__':
    src, dst = sys.argv[1:3]
    d, sym = apply(open(src, 'rb').read())
    open(dst, 'wb').write(d)
    print({k: hex(v) for k, v in sym.items()})
