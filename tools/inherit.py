"""Manual skill inheritance (Nocturne HD's 'Random Skills' / 'Select Skills') on the PS2 fusion result tab.

On the Cathedral result tab (Resultado), with skills inherited:
  Square    re-roll the inherited skills: same count, picked again from the parents' pool (repeatable)
  Triangle  choose them: Up/Down select an inherited skill (drawn yellow), Left/Right swap it with the next /
            previous skill of the pool; Cross, Circle or Triangle leave. Confirming the fusion stores what the
            tab shows (verified: the stock demon gets the edited set).
A legend under the skill boxes shows the two buttons (HD GUIDE_L0037/38), and in choose mode HD's
"Which skill will you inherit?" (e800 MES_DATA_L0036). Needs the font with the button glyphs (fontbuild.py).

PS2:
  roll 0x1ff4d0; unit record +0x38 count, +0x3a 8 skill slots, +0x86 pool of 24; pick 0x1ff428,
  pool->skills 0x1fec68, pool count 0x1fee30. Fusion work *(gp-0x46a0): +0x411c the shown result,
  +0x1650a tab page (3 = Resultado); last-inherited list *(gp-0x4668) (u16 ids, count byte +0x10).
  Result tab input 0x202b98 (menu codes from 0x2411b0), its tail 0x2413a0 plays the sound for the code.
  Skill slots 0x237f70 (called at 0x2389b8), per-slot colour step 0x238130; redraw 0x23ad00.
Hooks: 0x202b9c mask += Square/Triangle/d-pad; 0x202bb4 -> input hook; 0x238130 -> highlight;
0x2389b8 -> skill draw + legend.  Run after cfgdiff.py.

  apply(elf_bytes, lang) -> (new elf bytes, symbols)
usage: inherit.py SRC_ELF DST_ELF LANG
"""
import os, sys, struct, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT
import elfext as X, voicehook as VH, msgmatch as M, hd2ps2 as H, charmap as C, cfgdiff as CD

WORK_GP, LAST_GP = -0x46a0, -0x4668
REC, PAGE = 0x411c, 0x650a                     # PAGE is at work + 0x10000 + 0x650a; 3 = Resultado
POOL_N, PICK, MOVE, REDRAW = 0x1fee30, 0x1ff428, 0x1fec68, 0x23ad00
# menu codes from 0x2411b0 (verified in game: the Down key gives 0x20, the Left key 0x40)
SQUARE, TRIANGLE, CROSS, CIRCLE, UP, DOWN, LEFT, RIGHT, BUZZ = 8, 4, 1, 2, 0x10, 0x20, 0x40, 0x80, 0x8000
YELLOW = 0xe0c84000                           # RRGGBB00, alpha byte added like 0x235ff8
TEXT, TEXT_SET, TEXT_END = 0x1ca258, 0x1c7e38, 0x1c6ff8
LEGEND_X, LEGEND_Y, LEGEND_RGBA = 0xe0, 0xd00, 0xa09dc380   # x 14.2 units per window px: left edge of the boxes
LEGEND_PX = 450                               # charmap px that fit between the left edge and the screen edge
ORIG = {0x2389b8: 0x0c08dfdc, 0x202b9c: 0x24040303, 0x202bb4: 0x3050ffff, 0x202bb8: 0x1211007b,
        0x238130: 0x26b50002}


def hd_text(lang):
    """-> {'main': legend, 'edit': prompt} from HD (English where a language lacks a line)"""
    out = {}
    for lg in (lang, 'en'):
        data = LT.hd_text(lg)
        U = lg.upper()
        g = dict(r[:2] for r in data.get(f'common_{lg}:GUIDE_{U}', {}).get('rows', []))
        m = dict(r[:2] for r in data.get(f'e800_{lg}:MES_DATA_{U}', {}).get('rows', []))
        if 'GUIDE_L0037' in g and 'GUIDE_L0038' in g:
            out.setdefault('main', f"□ {g['GUIDE_L0037']}   △ {g['GUIDE_L0038']}")
        if m.get('MES_DATA_L0036'):
            out.setdefault('edit', m['MES_DATA_L0036'])
    return {k: H.to_ascii(v) for k, v in out.items()}


class Asm(CD.Asm):
    def lhu(self, t, off, s): self.i(0x25, s, t, off)
    def sh(self, t, off, s): self.i(0x29, s, t, off)
    def slt(self, d, s, t): self.r(0x2A, s, t, d)
    def blez(self, s, lab): self._br(0x06, s, 'zero', lab)
    def bgtz(self, s, lab): self._br(0x07, s, 'zero', lab)
    def li(self, t, v): self.addiu(t, 'zero', v) if -0x8000 <= v < 0x8000 else self.ori(t, 'zero', v)
    def jl(self, lab):                           # jal to a local label
        self.calls.append((len(self.words), lab)); self.w(0x0c000000)
    def jj(self, lab):
        self.calls.append((len(self.words), lab)); self.w(0x08000000)


def build(base, strings):
    a = Asm(base); a.calls = []
    VAR = 'vars'                                  # byte0 edit mode, byte1 cursor, byte2 result tab active

    a.labfix = []
    def la(reg, lab):                            # reg = address of a local label (fixed up after layout)
        a.labfix.append((len(a.words), lab)); a.lui(reg, 0); a.labfix.append((len(a.words), lab)); a.addiu(reg, reg, 0)
    var_addr = lambda reg: la(reg, VAR)

    def page_is_result(fail):                    # uses t0,t1; v1 = work
        a.lw('v1', WORK_GP, 'gp')
        a.lui('t0', 1); a.addu('t0', 't0', 'v1'); a.lb('t0', PAGE, 't0')
        a.li('t1', 3)
        a.bne('t0', 't1', fail); a.nop()

    # ===== input hook at 0x202bb4 (delay slot did andi s0,v0,0xffff; s1 = 2)
    a.label('pre')
    var_addr('t2'); a.li('t0', 1); a.sb('t0', 2, 't2'); a.lbu('t0', 0, 't2')
    a.bne('t0', 'zero', 'edit'); a.nop()
    a.li('t0', SQUARE); a.beq('s0', 't0', 'sq'); a.nop()
    a.li('t0', TRIANGLE); a.beq('s0', 't0', 'tri'); a.nop()
    a.label('orig')                                # replay: beq s0,s1,0x202da8 / slti v0,s0,3
    a.beq('s0', 's1', 'to_da8'); a.slti('v0', 's0', 3)
    a.j(0x202bc0); a.nop()
    a.label('to_da8')
    a.j(0x202da8); a.nop()

    a.label('sq')
    page_is_result('orig')
    a.jl('reroll'); a.nop()
    a.b('redraw'); a.li('s0', CROSS)

    a.label('tri')
    page_is_result('orig')
    a.lw('t0', LAST_GP, 'gp')
    a.beq('t0', 'zero', 'buzz'); a.nop()
    a.lb('t0', 0x10, 't0')
    a.blez('t0', 'buzz'); a.nop()
    a.jl('own'); a.nop()
    var_addr('t2'); a.li('t0', 1); a.sb('t0', 0, 't2'); a.sb('zero', 1, 't2')
    a.b('redraw'); a.li('s0', CROSS)

    # ----- edit mode keys
    a.label('edit')
    a.beq('s0', 'zero', 'done'); a.nop()
    a.lw('t3', LAST_GP, 'gp')
    a.beq('t3', 'zero', 'leave'); a.nop()
    a.lb('t4', 0x10, 't3')                         # n
    a.blez('t4', 'leave'); a.nop()
    a.lbu('t5', 1, 't2')                           # cursor
    a.li('t0', UP); a.beq('s0', 't0', 'up'); a.nop()
    a.li('t0', DOWN); a.beq('s0', 't0', 'down'); a.nop()
    a.li('t0', LEFT); a.beq('s0', 't0', 'left'); a.nop()
    a.li('t0', RIGHT); a.beq('s0', 't0', 'right'); a.nop()
    a.li('t0', SQUARE); a.beq('s0', 't0', 'ereroll'); a.nop()
    a.li('t0', CROSS); a.beq('s0', 't0', 'leave'); a.nop()
    a.li('t0', CIRCLE); a.beq('s0', 't0', 'leave'); a.nop()
    a.li('t0', TRIANGLE); a.beq('s0', 't0', 'leave'); a.nop()
    a.b('done'); a.li('s0', 0)                     # L1/R1 etc. ignored while editing
    a.label('up')
    a.addiu('t5', 't5', -1)
    a.bgez('t5', 'setcur'); a.nop()
    a.b('setcur'); a.addiu('t5', 't4', -1)
    a.label('down')
    a.addiu('t5', 't5', 1)
    a.slt('t0', 't5', 't4')
    a.bne('t0', 'zero', 'setcur'); a.nop()
    a.li('t5', 0)
    a.label('setcur')
    a.b('redraw'); a.sb('t5', 1, 't2')
    a.label('left')
    a.jl('cycle'); a.li('a0', -1)
    a.b('cyc_done'); a.nop()
    a.label('right')
    a.jl('cycle'); a.li('a0', 1)
    a.label('cyc_done')
    a.bltz('v0', 'buzz'); a.nop()
    a.b('redraw'); a.nop()
    a.label('ereroll')
    a.jl('reroll'); a.nop()
    a.b('redraw'); a.li('s0', CROSS)
    a.label('leave')
    var_addr('t2'); a.sb('zero', 0, 't2')
    a.b('redraw'); a.li('s0', CIRCLE)
    a.label('buzz')
    a.b('done'); a.li('s0', BUZZ)
    a.label('redraw')
    a.jal(REDRAW); a.nop()
    a.label('done')
    a.j(0x202ef4); a.nop()

    # ===== reroll(): give the last-rolled skills back to the pool, roll the same count again
    a.label('reroll')
    a.addiu('sp', 'sp', -0x40)
    for k, r in enumerate(('s0', 's1', 's2', 's3', 'ra')): a.sd(r, 8 * k, 'sp')
    a.lw('s3', LAST_GP, 'gp')
    a.beq('s3', 'zero', 'r_out'); a.nop()
    a.jl('own'); a.nop()
    a.lw('s3', LAST_GP, 'gp')
    a.lw('v0', WORK_GP, 'gp'); a.addiu('s2', 'v0', REC)
    a.lb('s0', 0x10, 's3')
    a.blez('s0', 'r_out'); a.nop()
    a.move('s1', 'zero')
    a.label('r_A')
    a.sll('v0', 's1', 1); a.addu('v0', 'v0', 's3'); a.lhu('a0', 0, 'v0')
    a.jl('unlearn'); a.move('a1', 's2')
    a.addiu('s1', 's1', 1)
    a.slt('v0', 's1', 's0')
    a.bne('v0', 'zero', 'r_A'); a.nop()
    a.sb('zero', 0x10, 's3')
    a.label('r_B')
    a.jal(POOL_N); a.move('a0', 's2')
    a.beq('v0', 'zero', 'r_out'); a.nop()
    a.jal(PICK); a.move('a0', 's2')
    a.move('s1', 'v0')
    a.beq('s1', 'zero', 'r_cont'); a.addiu('s0', 's0', -1)
    a.move('a0', 's1')
    a.jal(MOVE); a.move('a1', 's2')
    a.bltz('v0', 'r_cont'); a.nop()
    a.lbu('v1', 0x10, 's3')
    a.sll('v0', 'v1', 1); a.addu('v0', 'v0', 's3'); a.sh('s1', 0, 'v0')
    a.addiu('v1', 'v1', 1); a.sb('v1', 0x10, 's3')
    a.label('r_cont')
    a.bgtz('s0', 'r_B'); a.nop()
    a.label('r_out')
    for k, r in enumerate(('s0', 's1', 's2', 's3', 'ra')): a.ld(r, 8 * k, 'sp')
    a.jr('ra'); a.addiu('sp', 'sp', 0x40)

    # ===== own(): make the last-inherited list ours. *(gp-0x4668) points into the fusion preview table, which the
    # game copies the shown record from again when the same pair is picked again; editing that list in place
    # left it out of step with the fresh copy (a skill stuck as non-inherited). Leaf; t0..t2.
    a.label('own')
    a.lw('t0', LAST_GP, 'gp')
    la('t1', 'lbuf')
    a.beq('t0', 't1', 'own_done'); a.nop()
    for k in range(0, 0x18, 2):
        a.lhu('t2', k, 't0'); a.sh('t2', k, 't1')
    a.sw('t1', LAST_GP, 'gp')
    a.label('own_done')
    a.jr('ra'); a.nop()

    # ===== unlearn(a0 skill, a1 rec): drop it from the skill slots (shift down, count--), append to pool
    a.label('unlearn')
    a.addiu('t0', 'a1', 0x3a); a.li('t1', 8)
    a.label('u_F')
    a.lhu('t2', 0, 't0')
    a.beq('t2', 'a0', 'u_found'); a.nop()
    a.addiu('t1', 't1', -1)
    a.bgtz('t1', 'u_F'); a.addiu('t0', 't0', 2)
    a.jr('ra'); a.nop()
    a.label('u_found')
    a.addiu('t1', 't1', -1)
    a.label('u_S')
    a.blez('t1', 'u_Sd'); a.nop()
    a.lhu('t2', 2, 't0'); a.sh('t2', 0, 't0')
    a.addiu('t1', 't1', -1)
    a.b('u_S'); a.addiu('t0', 't0', 2)
    a.label('u_Sd')
    a.sh('zero', 0, 't0')
    a.lhu('t2', 0x38, 'a1'); a.addiu('t2', 't2', -1); a.sh('t2', 0x38, 'a1')
    a.addiu('t0', 'a1', 0x86); a.li('t1', 24)
    a.label('u_P')
    a.lhu('t2', 0, 't0')
    a.beq('t2', 'zero', 'u_put'); a.nop()
    a.addiu('t1', 't1', -1)
    a.bgtz('t1', 'u_P'); a.addiu('t0', 't0', 2)
    a.jr('ra'); a.nop()
    a.label('u_put')
    a.jr('ra'); a.sh('a0', 0, 't0')

    # ===== cycle(a0 dir): swap the cursor's inherited skill with the next/previous pool candidate
    # leaf; v0 = 0 ok / -1 nothing to swap
    a.label('cycle')
    a.lw('t3', LAST_GP, 'gp')
    var_addr('t2'); a.lbu('t5', 1, 't2')
    a.sll('t5', 't5', 1); a.addu('t5', 't5', 't3')    # t5 = &L[cursor]
    a.lhu('t6', 0, 't5')                                # k
    a.lw('t7', WORK_GP, 'gp'); a.addiu('t7', 't7', REC)  # rec
    a.addiu('t8', 't7', 0x86)                           # pool
    # compact the pool -> t9 = m
    a.li('t9', 0); a.li('t0', 0)
    a.label('c_C')
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8'); a.lhu('t1', 0, 't1')
    a.beq('t1', 'zero', 'c_Cn'); a.nop()
    a.sll('t4', 't9', 1); a.addu('t4', 't4', 't8'); a.sh('t1', 0, 't4')
    a.addiu('t9', 't9', 1)
    a.label('c_Cn')
    a.addiu('t0', 't0', 1)
    a.slti('t1', 't0', 24)
    a.bne('t1', 'zero', 'c_C'); a.nop()
    a.move('t0', 't9')
    a.label('c_Z')                                       # zero the tail
    a.slti('t1', 't0', 24)
    a.beq('t1', 'zero', 'c_Zd'); a.nop()
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8'); a.sh('zero', 0, 't1')
    a.b('c_Z'); a.addiu('t0', 't0', 1)
    a.label('c_Zd')
    a.blez('t9', 'c_fail'); a.nop()
    a.bltz('a0', 'c_left'); a.nop()
    # right: x = pool[0]; pool[i] = pool[i+1]; pool[m-1] = k
    a.lhu('t4', 0, 't8')
    a.li('t0', 0)
    a.label('c_R')
    a.addiu('t1', 't9', -1)
    a.slt('t1', 't0', 't1')
    a.beq('t1', 'zero', 'c_Rd'); a.nop()
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8'); a.lhu('a1', 2, 't1'); a.sh('a1', 0, 't1')
    a.b('c_R'); a.addiu('t0', 't0', 1)
    a.label('c_Rd')
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8')
    a.b('c_swap'); a.sh('t6', 0, 't1')
    a.label('c_left')                                     # x = pool[m-1]; pool[i] = pool[i-1]; pool[0] = k
    a.addiu('t0', 't9', -1)
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8'); a.lhu('t4', 0, 't1')
    a.label('c_L')
    a.blez('t0', 'c_Ld'); a.nop()
    a.sll('t1', 't0', 1); a.addu('t1', 't1', 't8'); a.lhu('a1', -2, 't1'); a.sh('a1', 0, 't1')
    a.b('c_L'); a.addiu('t0', 't0', -1)
    a.label('c_Ld')
    a.sh('t6', 0, 't8')
    a.label('c_swap')                                     # skill slot holding k -> x; L[cursor] = x
    a.sh('t4', 0, 't5')
    a.addiu('t0', 't7', 0x3a); a.li('t1', 8)
    a.label('c_S')
    a.lhu('t2', 0, 't0')
    a.beq('t2', 't6', 'c_Sf'); a.nop()
    a.addiu('t1', 't1', -1)
    a.bgtz('t1', 'c_S'); a.addiu('t0', 't0', 2)
    a.jr('ra'); a.li('v0', 0)
    a.label('c_Sf')
    a.sh('t4', 0, 't0')
    a.jr('ra'); a.li('v0', 0)
    a.label('c_fail')
    a.jr('ra'); a.li('v0', -1)

    # ===== draw hook at 0x238130 (orig addiu s5,s5,2; delay slot lui v1,0x3f done). v0 = skill id, s1 = colour
    a.label('hl')
    a.addiu('s5', 's5', 2)
    var_addr('t7'); a.lbu('t8', 0, 't7')
    a.beq('t8', 'zero', 'hl_back'); a.nop()
    # the screen draws a display copy of the record, so match on the skill id only
    a.lbu('t9', 1, 't7'); a.sll('t9', 't9', 1)
    a.lw('t8', LAST_GP, 'gp'); a.addu('t8', 't8', 't9'); a.lhu('t8', 0, 't8')
    a.bne('t8', 'v0', 'hl_back'); a.nop()
    a.lui('s1', YELLOW >> 16); a.ori('s1', 's1', YELLOW & 0xffff)
    a.beq('s4', 'zero', 'hl_full'); a.li('t8', 0x80)
    a.lbu('t8', 0, 's4')
    a.label('hl_full')
    a.or_('s1', 's1', 't8')
    a.label('hl_back')
    a.j(0x238138); a.nop()

    # ===== legend: wraps the status screen's skill draw (jal 0x237f70 at 0x2389b8). Its stack arguments are
    # read relative to sp, so the call is made with the caller's sp and ra is kept in a static word.
    a.label('draw')
    var_addr('t4'); a.sw('ra', 4, 't4')
    a.jal(0x237f70); a.nop()
    var_addr('t4'); a.lw('ra', 4, 't4')
    a.lbu('t5', 2, 't4')
    a.bne('t5', 'zero', 'd_go'); a.nop()
    a.jr('ra'); a.nop()
    a.label('d_go')
    a.sb('zero', 2, 't4')
    a.addiu('sp', 'sp', -0x20); a.sd('ra', 0, 'sp'); a.sd('s0', 8, 'sp')
    a.lw('a0', 8, 't4'); a.lw('a1', 12, 't4'); a.move('a2', 'zero'); a.lw('a3', 16, 't4')
    a.lbu('t5', 0, 't4')
    a.bne('t5', 'zero', 'd_edit'); a.nop()
    la('t0', 'str_main')
    a.b('d_text'); a.nop()
    a.label('d_edit')
    la('t0', 'str_edit')
    a.label('d_text')
    a.jal(TEXT); a.move('t1', 'zero')
    a.move('s0', 'v0')
    a.move('a0', 'v0'); a.li('a1', 1)
    a.jal(TEXT_SET); a.li('a2', 0x47)              # a2 = layer (the skill names use 0x47), not alpha
    a.jal(TEXT_END); a.move('a0', 's0')
    a.ld('ra', 0, 'sp'); a.ld('s0', 8, 'sp')
    a.jr('ra'); a.addiu('sp', 'sp', 0x20)

    a.label(VAR); a.w(0)                         # byte0 edit, byte1 cursor, byte2 result screen active
    a.w(0)                                       # saved ra
    a.w(LEGEND_X); a.w(LEGEND_Y); a.w(LEGEND_RGBA)
    a.label('lbuf')                              # private last-inherited list: 8 u16 ids, count byte at +0x10
    for _ in range(6): a.w(0)
    for lab, txt in (('str_main', strings['main']), ('str_edit', strings['edit'])):
        a.label(lab)
        b = txt + b'\0'
        b += b'\0' * (-len(b) % 4)
        for k in range(0, len(b), 4): a.w(struct.unpack_from('<I', b, k)[0])
    blob = bytearray(a.blob())
    def put(i, w): struct.pack_into('<I', blob, 4 * i, w)
    for i, lab in a.calls:
        put(i, (struct.unpack_from('<I', blob, 4 * i)[0] & 0xfc000000) | (a.labels[lab] >> 2) & 0x3ffffff)
    for i, lab in a.labfix:
        va, w = a.labels[lab], struct.unpack_from('<I', blob, 4 * i)[0]
        put(i, w | (a.hi(va) if w >> 26 == 0x0F else a.lo(va)))
    L = a.labels
    patches = {0x202b9c: 0x24040000 | (0x303 | SQUARE | TRIANGLE | UP | DOWN | LEFT | RIGHT),
               0x202bb4: 0x08000000 | L['pre'] >> 2, 0x202bb8: 0x3050ffff,
               0x238130: 0x08000000 | L['hl'] >> 2, 0x2389b8: 0x0c000000 | L['draw'] >> 2}
    return bytes(blob), L, patches


def apply(d, lang):
    d = bytes(d)
    for va, w in ORIG.items():
        cur, = struct.unpack_from('<I', d, va - X.DELTA)
        assert cur == w, f'{va:#x}: {cur:#010x}, expected {w:#010x} (already patched?)'
    texts = hd_text(lang)
    enc = {k: C.fit_px(v, LEGEND_PX) for k, v in texts.items()}
    base = (VH.next_va(d) + 15) & ~15
    blob, sym, patches = build(base, {k: b for k, (b, _) in enc.items()})
    d, va = X.append(d, blob, 16)
    assert va == base, (hex(va), hex(base))
    d = bytearray(d)
    for site, w in patches.items():
        struct.pack_into('<I', d, site - X.DELTA, w)
    info = {k: (texts[k], lv) for k, (_, lv) in enc.items()}
    return bytes(d), {k: v for k, v in sym.items() if k in ('pre', 'reroll', 'cycle', 'hl', 'draw', 'vars')}, info


if __name__ == '__main__':
    src, dst, lang = sys.argv[1:4]
    d, sym, info = apply(open(src, 'rb').read(), lang)
    open(dst, 'wb').write(d)
    print({k: hex(v) for k, v in sym.items()})
    print(info)
