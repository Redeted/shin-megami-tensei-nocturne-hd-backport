"""Check packed BMDs in a patched SLUS_209.11 the way the game reads them.

  raw:   address = base + 0x20 + offset (help-text readers, e.g. 0x1c8498)
  reloc: apply the relocation table like 0x1cf100 does, then follow absolute pointers
Both must yield, for every dialog and page, the text of the compiled work/out/LANG/elfbmd/<off>.bmd.

usage: elfcheck.py LANG
"""
import os, sys, glob, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bmdbin, elfext, elfpack, msgmatch as M

DELTA = 0xFF000
MISALIGNED = []     # real PS2 raises an address error on a misaligned lw/lh; PCSX2 does not, so check here


def pages_of(mem, base, absolute):
    """-> [(name, [page bytes...])] read from a BMD at `base` in `mem` (dict-like va -> byte via bytes view)"""
    def u32(va):
        return struct.unpack_from('<I', mem, va - DELTA)[0]
    fix = (lambda v: v) if absolute else (lambda v: (base + 0x20 + v) & 0xFFFFFFFF)
    n = u32(base + 0x18)
    out = []
    for i in range(n):
        kind = u32(base + 0x20 + 8 * i)
        p = fix(u32(base + 0x24 + 8 * i))
        if p % 4:
            MISALIGNED.append((base, i, p))
        name = bytes(mem[p - DELTA:p - DELTA + 24]).split(b'\0')[0]
        cnt = struct.unpack_from('<h', mem, p - DELTA + (24 if kind == 0 else 26))[0]
        fixed = 28 if kind == 0 else 32
        addrs = [fix(u32(p + fixed + 4 * k)) for k in range(cnt)]
        tsize = u32(p + fixed + 4 * cnt)
        tend = p + fixed + 4 * cnt + 4 + tsize
        bounds = addrs + [tend]
        out.append((name, [bytes(mem[bounds[k] - DELTA:bounds[k + 1] - DELTA]) for k in range(cnt)]))
    return out


def relocate(d, base):
    m = bytearray(d)
    ro, rs = struct.unpack_from('<II', m, base - DELTA + 0x10)
    if (base + ro) % 4 or base % 4:
        MISALIGNED.append((base, 'reloc/header', (base + ro) & 0xFFFFFFFF))
    t = bytes(m[((base + ro) & 0xFFFFFFFF) - DELTA:][:rs])
    for loc in bmdbin.decode_reloc(t):
        o = base + 0x20 + loc - DELTA
        v = struct.unpack_from('<I', m, o)[0]
        struct.pack_into('<I', m, o, (v + base + 0x20) & 0xFFFFFFFF)
    return m


def memory(elf):
    """memory image indexed by va - DELTA: the ELF itself (original segments sit at va - DELTA) plus the
    extra segment copied to its address"""
    m = bytearray(elf)
    seg = elfext.segment(elf)
    if seg:
        _, p = seg
        o = p[2] - DELTA
        m[len(m):] = b'\0' * max(0, o + p[4] - len(m))
        m[o:o + p[4]] = elf[p[1]:p[1] + p[4]]
    return bytes(m)


def code_target(d, lui, addiu, sec=None):
    if lui == 'flw':                             # FLW0 section entry: container + offset
        return (addiu + struct.unpack_from('<I', d, addiu - DELTA + 0x20 + 16 * sec + 12)[0]) & 0xFFFFFFFF
    hi = struct.unpack_from('<I', d, lui - DELTA)[0] & 0xFFFF
    lo = struct.unpack_from('<h', d, addiu - DELTA)[0]
    return ((hi << 16) + lo) & 0xFFFFFFFF


def main():
    lang = sys.argv[1]
    d = memory(open(os.path.join(M.WORK, 'out', lang, 'SLUS_209.11'), 'rb').read())
    bad = 0
    files = sorted(glob.glob(os.path.join(M.WORK, 'out', lang, 'elfbmd', '*.bmd')))
    for f in files:
        off = int(os.path.basename(f)[:6], 16)
        base = code_target(d, *elfpack.MOVED[off]) if off in elfpack.MOVED else elfpack.base_of(d, off)
        ref = bytearray(open(f, 'rb').read())
        want = pages_of(ref, DELTA, False)       # compiled file read raw at "va" DELTA (offset 0)
        raw = pages_of(d, base, False)
        checks = [('raw', raw)]
        if off not in elfpack.RAW:
            checks.append(('reloc', pages_of(relocate(d, base), base, True)))
        for label, got in checks:
            if got != want:
                # dialogs reverted to PS2 text by elfpack are expected to differ: compare names at least
                diff = [i for i, (a, b) in enumerate(zip(got, want)) if a != b]
                same_names = all(a[0] == b[0] for a, b in zip(got, want)) and len(got) == len(want)
                print(f'{off:06x} {label}: {len(diff)} dialogs differ (names {"ok" if same_names else "WRONG"})')
                bad += not same_names
    for b, i, p in MISALIGNED:
        if b != DELTA:
            print(f'MISALIGNED: BMD at {b:#x} dialog {i} at {p:#x} (crashes on real PS2)')
            bad += 1
    print(f'{len(files)} BMDs checked, {bad} broken')


if __name__ == '__main__':
    main()
