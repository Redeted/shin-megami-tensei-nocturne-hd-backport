"""Extra loadable segment for SLUS_209.11, placed right after .bss, with the heap start moved past it.

crt0 (0x100100) clears .bss 0x551b80..0x5a0330 with its own constants, then calls SetupHeap(_end) with
lui/addiu at 0x100180/0x100188; newlib's sbrk pointer starts from the data word at va 0x52c2a8. Both
heap starts move past the segment; .bss clearing is untouched. In play the heap tops out near
0x1edf000, far below the stack, so a segment of a few hundred KB is safe.
The ELF has 3 program headers followed by zeros up to the first segment (0x1000): a 4th is added there.

  append(d, blob, align=4) -> (new_elf_bytes, va)    create or grow the segment
"""
import struct

DELTA = 0xFF000                 # va = file offset + DELTA in the original segments
END = 0x5a0330                  # original _end
EXT_VA = 0x5a0340
HEAP_LUI, HEAP_ADDIU = 0x100180 - DELTA, 0x100188 - DELTA
SBRK_INIT = 0x52c2a8 - DELTA


def phdrs(d):
    phoff, = struct.unpack_from('<I', d, 0x1C)
    n, = struct.unpack_from('<H', d, 0x2C)
    return [(phoff + 32 * i, list(struct.unpack_from('<8I', d, phoff + 32 * i))) for i in range(n)]


def segment(d):
    """(phdr offset, phdr fields) of our segment, or None"""
    for po, p in phdrs(d):
        if p[0] == 1 and p[2] == EXT_VA:
            return po, p
    return None


def heap_start(d):
    lui, = struct.unpack_from('<I', d, HEAP_LUI)
    addiu, = struct.unpack_from('<I', d, HEAP_ADDIU)
    assert lui >> 16 == 0x3c04 and addiu >> 16 == 0x2484, 'unexpected crt0'
    lo = addiu & 0xFFFF
    return ((lui & 0xFFFF) << 16) + (lo - 0x10000 if lo & 0x8000 else lo)


def set_heap(d, end):
    hi, lo = ((end + 0x8000) >> 16) & 0xFFFF, end & 0xFFFF
    struct.pack_into('<I', d, HEAP_LUI, 0x3c040000 | hi)
    struct.pack_into('<I', d, HEAP_ADDIU, 0x24840000 | lo)
    struct.pack_into('<I', d, SBRK_INIT, end)


def append(d, blob, align=4):
    d = bytearray(d)
    seg = segment(d)
    if seg is None:
        assert heap_start(d) == END and struct.unpack_from('<I', d, SBRK_INIT)[0] == END
        phoff, = struct.unpack_from('<I', d, 0x1C)
        n, = struct.unpack_from('<H', d, 0x2C)
        po = phoff + 32 * n                              # one more header in the zero gap before 0x1000
        assert po + 32 <= min(p[1] for _, p in phdrs(d) if p[0] == 1) and not any(d[po:po + 32])
        struct.pack_into('<H', d, 0x2C, n + 1)
        off = (len(d) + 0xFFF) & ~0xFFF
        off += (EXT_VA - off) & 0xFFF                    # offset == vaddr (mod page)
        d += b'\0' * (off - len(d))
        p = [1, off, EXT_VA, EXT_VA, 0, 0, 6, 0x1000]
    else:
        po, p = seg
        assert p[1] + p[4] == len(d), 'segment must be at the end of the file'
    pad = (-(p[2] + p[4])) % align
    va = p[2] + p[4] + pad
    d += b'\0' * pad + blob
    p[4] = p[5] = p[4] + pad + len(blob)
    struct.pack_into('<8I', d, po, *p)
    set_heap(d, (p[2] + p[4] + 0x3F) & ~0x3F)
    return bytes(d), va


def va2off(d, va):
    for _, p in phdrs(d):
        if p[0] == 1 and p[2] <= va < p[2] + p[4]:
            return p[1] + va - p[2]
    raise ValueError(f'va {va:#x} not in a loaded segment')
