"""Pack rewritten embedded BMDs back into the (already elfpatch'ed) SLUS_209.11.

Every rewritten BMD keeps its header + dialog table at its original address (code and pointer tables
reference that). Offsets stay unrelocated (flag 0x1C = 0): raw readers add base+0x20 themselves, the
relocator walks the relocation table we rebuild. Dialog bodies go into the free space of all rewritten
slots, always above their own header and never more than MAX_GAP past the previous piece, so every
relocation-table step stays encodable (see bmdbin).

A BMD that cannot be placed (isolated slot too small) keeps its original PS2 bytes.

usage: elfpack.py LANG   (reads work/out/LANG/SLUS_209.11 + work/out/LANG/elfbmd/*.bmd, rewrites the ELF)
"""
import os, sys, glob, copy, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bmdbin, elfbmd, elfext, msgmatch as M

DELTA = 0xFF000
MAX_GAP = 0xF000
# read only through the raw reader 0x1c8498 (never relocated): skill, item, magatama, action help, config help.
# Their bodies go to the extra segment (elfext) and their slots join the pool of the others.
RAW = {0x2e9ca8, 0x2f49e0, 0x2f8350, 0x2f8fc8, 0x429d68}
# relocated files whose only reference is one `lui a0 / addiu a0` pair (negotiation help, 0x26cc58..):
# moved whole (header too) into the extra segment, the code pair repointed.
MOVED = {0x3ef8b0: (0x26cc58, 0x26cc60), 0x3f00c8: (0x26cc78, 0x26cc80),
         0x246160: (0x22cc34, 0x22cc3c),    # compendium messages (CMPMESDATA): isolated slot, full in de
         # battle AI messages: section 3 of the battle AI flowscript (FLW0 at va 0x4f0800); the loader (0x109b48)
         # takes base + entry offset, so the entry is repointed. Its own slot is the highest packed one and was full
         # once the boss lines got voice codes (3 dialogs fell back to English)
         0x423af0: ('flw', 0x4f0800, 3)}
# negotiation files (4 per demon personality: FLOW, QUESTION, AISYO, INFO): their headers are referenced only by
# the personality pointer table PTABLE (no code builds these addresses), so they may move as a whole. Their slots
# form one pool and each file is packed in it header + body together; the table words are repointed. With fixed
# headers the growth of a long language (de: +52 KB) piled up past the 0xF000 reach and 51 files stayed English.
NEG_LO, NEG_HI = 0x2fc2f0, 0x3e3710
PTABLE = (0x4e3b00, 0x4e3e00)


def table_refs(d, va):
    """addresses of the PTABLE words equal to va"""
    return [a for a in range(PTABLE[0], PTABLE[1], 4) if struct.unpack_from('<I', d, a - DELTA)[0] == va]


def base_of(d, off):
    """current header address of the BMD carved at off (moved negotiation files: from PTABLE)"""
    if NEG_LO <= off <= NEG_HI:
        orig = open(elfbmd.ELF, 'rb').read()
        refs = table_refs(orig, off + DELTA)
        return struct.unpack_from('<I', d, refs[0] - DELTA)[0]
    return off + DELTA


class Pool:
    def __init__(self, chunks, gap_free=None):
        """gap_free(a, b): True if the bytes between two chunks are padding; such neighbours merge"""
        self.free = []
        for c in sorted([list(c) for c in chunks]):
            if self.free and gap_free and 0 <= c[0] - self.free[-1][1] <= 16 and gap_free(self.free[-1][1], c[0]):
                self.free[-1][1] = max(self.free[-1][1], c[1])
            else:
                self.free.append(c)

    def alloc(self, n, align, lo, hi=None):
        """lowest address >= lo (and <= hi if given) where n bytes fit"""
        for c in self.free:
            a = (max(c[0], lo) + align - 1) & ~(align - 1)
            if hi is not None and a > hi:
                return None
            if a + n <= c[1]:
                if a > c[0]:
                    self.free.append([c[0], a])          # keep the part below for others
                c[0] = a + n
                self.free.sort()
                return a
        return None

    def total(self):
        return sum(b - a for a, b in self.free)


def main():
    lang = sys.argv[1]
    out_elf = os.path.join(M.WORK, 'out', lang, 'SLUS_209.11')
    d = bytearray(open(out_elf, 'rb').read())
    orig = open(elfbmd.ELF, 'rb').read()
    slots = dict(elfbmd.carve(orig))
    new = {}
    for f in sorted(glob.glob(os.path.join(M.WORK, 'out', lang, 'elfbmd', '*.bmd'))):
        off = int(os.path.basename(f)[:6], 16)
        new[off] = bmdbin.Bmd(open(f, 'rb').read())
    partial = {}
    # raw-read files: header + table in place, everything else appended to the extra segment
    seg = elfext.segment(d)
    ext_va = (seg[1][2] + seg[1][4] + 15) & ~15 if seg else elfext.EXT_VA
    ext_blob, raw_out = bytearray(), {}
    for off in sorted(k for k in new if k in RAW):
        m, base = new[off], off + DELTA
        where = {}
        for kind, idx, blob in m.pieces():
            ext_blob += b'\0' * ((-len(ext_blob)) % 4)
            where[(kind, idx)] = ext_va + len(ext_blob)
            ext_blob += blob
        size0 = int.from_bytes(orig[off + 4:off + 8], 'little')
        raw_out[off] = m.emit(base, where, None, raw_size=size0)
    for off in sorted(k for k in new if k in MOVED):
        m = new[off]
        ext_blob += b'\0' * ((-len(ext_blob)) % 16)
        base = ext_va + len(ext_blob)
        ext_blob += b'\0' * m.table_size()
        where = {}
        for kind, idx, blob in m.pieces():
            ext_blob += b'\0' * ((-len(ext_blob)) % 4)
            where[(kind, idx)] = ext_va + len(ext_blob)
            ext_blob += blob

        def reloc_here(n):
            ext_blob.extend(b'\0' * ((-len(ext_blob)) % 4))
            a = ext_va + len(ext_blob)
            ext_blob.extend(b'\0' * n)
            return a
        raw_out[off] = m.emit(base, where, reloc_here)
        if MOVED[off][0] == 'flw':
            _, flw, sec = MOVED[off]
            e = flw - DELTA + 0x20 + 16 * sec
            assert d[flw - DELTA + 8:flw - DELTA + 12] == b'FLW0' and struct.unpack_from('<I', d, e)[0] == 3
            assert flw + struct.unpack_from('<I', d, e + 12)[0] == off + DELTA      # still the PS2 layout
            size = max(va + len(b) for va, b in raw_out[off].items()) - base     # nonzero: the loader skips 0
            struct.pack_into('<II', d, e + 8, size, (base - flw) & 0xFFFFFFFF)
            continue
        lui, addiu = MOVED[off]
        for va, op in ((lui, 0x3c04), (addiu, 0x2484)):
            assert struct.unpack_from('<I', d, va - DELTA)[0] >> 16 == op
        struct.pack_into('<I', d, lui - DELTA, 0x3c040000 | (((base + 0x8000) >> 16) & 0xFFFF))
        struct.pack_into('<I', d, addiu - DELTA, 0x24840000 | (base & 0xFFFF))

    def place(m, base, pool):
        where, last = {}, base + m.table_size()
        for kind, idx, blob in m.pieces():
            a = pool.alloc(len(blob), 4 if kind != 'spk' else 1, last, last + MAX_GAP)
            if a is None:
                raise ValueError(f'no space within reach for {kind} {idx} ({len(blob)} bytes)')
            where[(kind, idx)] = a
            last = max(last, a + len(blob))

        def place_reloc(n):                 # any address: the offset wraps around in 32 bits
            a = pool.alloc(n, 4, 0)
            if a is None:
                raise ValueError('no space for the relocation table')
            return a
        return m.emit(base, where, place_reloc)

    movable = {o for o in new if NEG_LO <= o <= NEG_HI}

    def need(m):
        return ((m.table_size() + 15) & ~15) + sum(len(b) + 3 for _, _, b in m.pieces()) + 16

    def new_base(m, pool):
        """header address for a movable file: the smallest free chunk that holds it whole"""
        n = need(m)
        fit = [c for c in pool.free if c[1] - ((c[0] + 15) & ~15) >= n]
        if not fit:
            raise ValueError(f'no free chunk of {n} bytes')
        c = min(fit, key=lambda c: c[1] - c[0])
        return pool.alloc(m.table_size(), 16, c[0])

    def plan(keys):
        fixed = set(keys) - movable
        pool = Pool([(o + DELTA + ((new[o].table_size() + 3) & ~3), o + DELTA + slots[o]) for o in fixed | (RAW & set(new))]
                    + [(o + DELTA, o + DELTA + slots[o]) for o in (set(MOVED) | (movable & set(keys))) & set(new)],
                    lambda a, b: not any(orig[a - DELTA:b - DELTA]))
        total, outs, fails = pool.total(), {}, {}
        partial.clear()
        order = sorted(fixed) + sorted(movable & set(keys), key=lambda o: -need(new[o]))
        for off in order:
            m, base = new[off], off + DELTA
            m0 = bmdbin.Bmd(orig[off:off + slots[off]])
            reverted = set()
            while True:
                saved = copy.deepcopy(pool.free)
                try:
                    if off in movable:
                        base = new_base(m, pool)
                        bases[off] = base
                    outs[off] = place(m, base, pool)
                    break
                except ValueError as e:
                    pool.free = saved
                    # revert the dialog that grew most to its PS2 bytes and try again
                    grow = [(len(m.dialogs[i][1]) - len(m0.dialogs[i][1]), i) for i in range(len(m.dialogs))
                            if i not in reverted and i not in m.alias
                            and len(m.dialogs[i][1]) > len(m0.dialogs[i][1])]
                    if not grow:
                        fails[off] = str(e); break
                    i = max(grow)[1]
                    m.dialogs[i] = m0.dialogs[i]
                    reverted.add(i)
            if reverted and off in outs:
                partial[off] = sorted(reverted)
        return outs, fails, pool.total(), total

    keys, kept, bases = set(new) - RAW - set(MOVED), {}, {}
    while True:
        outs, fails, left, total = plan(keys)
        if not fails:
            break
        kept.update(fails)
        keys -= set(fails)
    for off in keys | ((RAW | set(MOVED)) & set(new)):
        assert (new[off].table_size() + 3) & ~3 <= slots[off]
        d[off:off + slots[off]] = b'\0' * slots[off]
    moved_n = 0
    for off in movable & keys:
        refs = table_refs(orig, off + DELTA)
        assert refs and all(struct.unpack_from('<I', d, a - DELTA)[0] == off + DELTA for a in refs), hex(off)
        for a in refs:
            struct.pack_into('<I', d, a - DELTA, bases[off])
        moved_n += bases[off] != off + DELTA
    print(f'{len(movable & keys)} negotiation files packed by size ({moved_n} moved), PTABLE repointed')
    if ext_blob:
        d2, va = elfext.append(d, bytes(ext_blob), 16)
        assert va == ext_va, (hex(va), hex(ext_va))
        d = bytearray(d2)
    used = 0
    for off, out in list(outs.items()) + list(raw_out.items()):
        for va, b in out.items():
            if va >= elfext.EXT_VA:
                o = elfext.va2off(d, va)
                d[o:o + len(b)] = b
            else:
                o = va - DELTA
                assert all(x == 0 for x in d[o:o + len(b)]), hex(va)
                d[o:o + len(b)] = b
            used += len(b)
    print(f'{len(raw_out)} BMDs (raw-read bodies + moved files) in the extra segment ({len(ext_blob)} bytes at {ext_va:#x})')
    open(out_elf, 'wb').write(bytes(d))
    print(f'{len(outs)} BMDs packed, {used} bytes placed, {left} of {total} free bytes left -> {out_elf}')
    for k, idx in sorted(partial.items()):
        print(f'  {k:06x}: {len(idx)} dialogs kept their PS2 text (no room): {idx}')
    for k, why in sorted(kept.items()):
        print(f'  {k:06x}: kept PS2 text ({why})')


if __name__ == '__main__':
    main()
