"""Minimal reader/writer for SMT3 (V1, little endian) message binaries, split across memory.

Two kinds of readers exist in SLUS_209.11:
  * raw readers (e.g. help text, 0x1c8498) use the offsets as stored: address = base + 0x20 + offset;
  * the relocator (0x1cf100) adds base + 0x20 to every field listed in the relocation table, once
    (flag byte 0x1C), and later code uses absolute pointers.
An offset is just a u32 added to base + 0x20, so a dialog may live anywhere above its header as long
as (a) offsets are stored unrelocated and (b) the relocation table lists every pointer field.
Relocation-table steps are at most 0xFFFC bytes, so consecutive pointer fields must stay within reach.
"""
import struct

HDR = 0x20
SEQ_BASE, SEQ_MAX = 2, 33
MAX_STEP = 0xFFFC


class Bmd:
    def __init__(self, b):
        self.raw = b
        assert b[8:12] == b'MSG1' and b[0x1C] == 0, 'expects an unrelocated V1 file'
        self.head = bytearray(b[:HDR])
        n = struct.unpack_from('<I', b, 0x18)[0]
        self.dialogs = []                              # (kind, blob, [(pos_in_blob, rel_to_text)], text_pos)
        self.alias = {}                                # dialog index -> earlier index sharing the same body
        seen = {}
        for i in range(n):
            kind, off = struct.unpack_from('<II', b, HDR + 8 * i)
            if off in seen:
                self.alias[i] = seen[off]
            seen.setdefault(off, i)
            self.dialogs.append((kind, *self._dialog(b, kind, off)))
        sp = HDR + 8 * n
        self.sp_arr, self.sp_count, self.sp_ext, self.sp_res = struct.unpack_from('<IIII', b, sp)
        self.speakers = []
        for k in range(self.sp_count):
            o = struct.unpack_from('<I', b, HDR + self.sp_arr + 4 * k)[0]
            e = b.index(b'\0', HDR + o)
            self.speakers.append(b[HDR + o:e + 1])
        ro, rs = struct.unpack_from('<II', b, 0x10)
        self.reloc = b[ro:ro + rs]

    @staticmethod
    def _dialog(b, kind, off):
        p = HDR + off
        if kind == 0:
            cnt = struct.unpack_from('<h', b, p + 24)[0]
            fixed = 28
        else:
            cnt = struct.unpack_from('<h', b, p + 26)[0]
            fixed = 32
        addrs = list(struct.unpack_from(f'<{cnt}I', b, p + fixed))
        tsize = struct.unpack_from('<I', b, p + fixed + 4 * cnt)[0]
        text_pos = fixed + 4 * cnt + 4
        blob = bytearray(b[p:p + text_pos + tsize])
        ptrs = [(fixed + 4 * k, a - (off + text_pos)) for k, a in enumerate(addrs)]
        return blob, ptrs, text_pos

    def table_size(self):
        """bytes that must stay at the base address: header + dialog table + speaker header"""
        return HDR + 8 * len(self.dialogs) + 16

    def pieces(self):
        """blobs to place, in order: ('dlg', i, bytes) ... ('spk', k, bytes) ... ('arr', 0, nbytes)"""
        out = [('dlg', i, d[1]) for i, d in enumerate(self.dialogs) if i not in self.alias]
        out += [('spk', k, s) for k, s in enumerate(self.speakers)]
        out.append(('arr', 0, bytes(4 * len(self.speakers))))     # always present (may be empty)
        return out

    def emit(self, base, where, place_reloc, raw_size=None):
        """where[(kind, idx)] -> absolute address of each piece; place_reloc(nbytes) -> address for the
        relocation table. Returns {addr: bytes}; raises ValueError if a relocation step is out of reach.
        raw_size: the file is only ever read raw (never relocated): no relocation table, pieces may be
        anywhere, header size field set to raw_size."""
        rel = lambda a: (a - base - HDR) & 0xFFFFFFFF
        out, locs = {}, []
        table = bytearray(self.head)
        for i, (kind, blob, ptrs, text_pos) in enumerate(self.dialogs):
            if i in self.alias:
                table += struct.pack('<II', kind, rel(where[('dlg', self.alias[i])]))
                locs.append(8 * i + 4)
                continue
            a = where[('dlg', i)]
            blob = bytearray(blob)
            for pos, r in ptrs:
                struct.pack_into('<I', blob, pos, rel(a + text_pos + r))
                locs.append(rel(a + pos))
            out[a] = bytes(blob)
            table += struct.pack('<II', kind, rel(a))
            locs.append(8 * i + 4)
        names = [where[('spk', k)] for k in range(len(self.speakers))]
        for k, s in enumerate(self.speakers):
            out[names[k]] = s
        a = where[('arr', 0)]
        if names:
            out[a] = struct.pack(f'<{len(names)}I', *[rel(x) for x in names])
        locs += [rel(a + 4 * k) for k in range(len(names))]
        arr = rel(a)
        locs.append(8 * len(self.dialogs))
        table += struct.pack('<IIII', arr, self.sp_count, self.sp_ext, self.sp_res)
        if raw_size is not None:
            struct.pack_into('<II', table, 0x10, 0, 0)
            struct.pack_into('<I', table, 4, raw_size)
            out[base] = bytes(table)
            return out
        rt = encode_reloc(sorted(locs))
        reloc_at = place_reloc(len(rt))
        out[reloc_at] = rt
        struct.pack_into('<II', table, 0x10, (reloc_at - base) & 0xFFFFFFFF, len(rt))
        end = max(a + len(b) for a, b in out.items())
        struct.pack_into('<I', table, 4, max(end - base, len(table)))
        out[base] = bytes(table)
        return out


def encode_reloc(locs):
    """Atlus relocation table (port of RelocationTableEncoding.Encode). locs: sorted, relative to base+0x20."""
    out, prev, i = bytearray(), 0, 0
    while i < len(locs):
        run = 0
        while i + run < len(locs) and locs[i + run] == prev + 4 * (run + 1):
            run += 1
        if run < SEQ_BASE:
            d = locs[i] - prev
            if d < 0 or d > MAX_STEP:
                raise ValueError(f'relocation step {d:#x} out of range')
            if d & 1 == 0 and (d >> 1) <= 0xFF:
                out.append(d >> 1)
            else:
                out += bytes(((d & 0xFF) + 1, (d >> 8) & 0xFF))
            prev += d
            i += 1
            continue
        while run >= SEQ_BASE:
            c = min(run, SEQ_MAX)
            out.append(((c - SEQ_BASE) << 3) | 7)
            prev += 4 * c
            run -= c
            i += c
    return bytes(out)


def decode_reloc(t):
    locs, prev, i = [], 0, 0
    while i < len(t):
        r = t[i]
        if r & 1:
            if r & 7 == 7:
                for _ in range(SEQ_BASE + ((r & 0xF8) >> 3)):
                    prev += 4; locs.append(prev)
                i += 1
                continue
            r = (r - 1) | (t[i + 1] << 8); i += 1
        else:
            r <<= 1
        prev += r; locs.append(prev); i += 1
    return locs
