"""SMT3 (PS2) .fnt font: read / rebuild.

layout (US font/font0.fnt):
  0x00 u32 header size (0x24) | 0x04 u32 ? | 0x0E u16 glyph count | 0x10 u16 w, h | 0x14 u16 bytes/glyph
  0x24 palette (16 x RGBA)    | 0x64 u32 width-table bytes, then (s8 left, s8 right) per glyph
  then (at a fixed slot, 0xc3c here) the compressed block:
     u32 hdr(0x20) dictBytes compBytes bitCount glyphBytes glyphCount posTableBytes rawBytes
     dict: nodes (u16 id, u16 left, u16 right); left == 0 -> leaf, value = right
     u32 bit position of each glyph; then the Huffman bit stream
Pixels are 4bpp, two per byte.
"""
import struct, sys


class Fnt:
    def __init__(self, b):
        self.b = b
        self.count = struct.unpack_from('<H', b, 0xE)[0]
        self.w, self.h = struct.unpack_from('<HH', b, 0x10)
        self.gbytes = struct.unpack_from('<H', b, 0x14)[0]
        # layout as the loader 0x1c6bc0 walks it: header, palette (byte 0xA x 64), [u32 size + width
        # table, u32 size + second table] if byte 0x16, glyph-cache slots (count x u32, zero in the file),
        # compressed block. Header 0x18: offset of the EUC-KR code table (font0) or the file size.
        p = struct.unpack_from('<I', b, 0)[0] + b[0xA] * 64
        self.wt_off = p
        ws = struct.unpack_from('<I', b, p)[0] if b[0x16] else 0
        self.widths = [struct.unpack_from('<bb', b, p + 4 + 2 * i) for i in range(ws // 2)]
        if b[0x16]:
            t2 = p + 4 + ws
            n2 = struct.unpack_from('<I', b, t2)[0]
            self.table2 = b[t2 + 4:t2 + 4 + n2]
            p = t2 + 4 + n2
        self.cbase = p + 4 * self.count
        assert struct.unpack_from('<I', b, self.cbase)[0] == 0x20, 'unexpected font layout'
        (self.hs, self.ds, self.cs, self.bits, gsz, self.gcnt, self.pts, self.usz) = \
            struct.unpack_from('<8I', b, self.cbase)
        dic = b[self.cbase + self.hs:self.cbase + self.hs + self.ds]
        self.nodes = [struct.unpack_from('<3H', dic, 6 * i) for i in range(self.ds // 6)]
        pt = self.cbase + self.hs + self.ds
        self.pos = list(struct.unpack_from(f'<{self.gcnt}I', b, pt))
        self.data = b[pt + self.pts:]

    def glyph(self, i, order='lsb16'):
        """-> bytes (gbytes) of glyph i"""
        nodes = self.nodes
        root = len(nodes) - 1
        bit = self.pos[i]
        out = bytearray()
        d = self.data
        while len(out) < self.gbytes:
            n = root
            while nodes[n][1] != 0:
                if order == 'msb8':
                    v = (d[bit >> 3] >> (7 - (bit & 7))) & 1
                elif order == 'lsb8':
                    v = (d[bit >> 3] >> (bit & 7)) & 1
                else:  # lsb16 / msb16 words
                    wv = struct.unpack_from('<H', d, (bit >> 4) * 2)[0]
                    v = (wv >> (bit & 15)) & 1 if order == 'lsb16' else (wv >> (15 - (bit & 15))) & 1
                bit += 1
                n = nodes[n][1] if v == 0 else nodes[n][2]
                n = self._index(n)
            out.append(nodes[n][2])
        return bytes(out)

    def _index(self, node_id):
        if not hasattr(self, '_ix'):
            self._ix = {nd[0]: k for k, nd in enumerate(self.nodes) if k}
        return self._ix[node_id]


def huffman_nodes(freq):
    """freq {byte: count} -> node list in the game's layout: [root copy, leaves (id, 0, value)..., internals..., root]"""
    import heapq, itertools
    syms = sorted(freq)
    nodes = [None]
    leaf_id = {}
    for s in syms:
        nodes.append((len(nodes), 0, s)); leaf_id[s] = len(nodes) - 1
    cnt = itertools.count()
    heap = [(freq[s], next(cnt), leaf_id[s]) for s in syms]
    heapq.heapify(heap)
    if len(heap) == 1:
        f, _, a = heap[0]
        heap = [(f, next(cnt), a), (0, next(cnt), a)]
    while len(heap) > 1:
        f1, _, a = heapq.heappop(heap)
        f2, _, b = heapq.heappop(heap)
        nid = len(nodes)
        nodes.append((nid, a, b))
        heapq.heappush(heap, (f1 + f2, next(cnt), nid))
    nodes[0] = nodes[-1]
    return nodes


def codes_of(nodes):
    """leaf value -> bit list (0 = left child, 1 = right)"""
    out = {}
    def walk(n, path):
        nid, l, r = nodes[n]
        if l == 0:
            out[r] = path; return
        walk(l, path + [0]); walk(r, path + [1])
    walk(len(nodes) - 1, [])
    return out


def encode(glyphs, nodes):
    """-> (bit positions per glyph + end, packed bytes), LSB-first"""
    codes = codes_of(nodes)
    bits, pos = [], []
    for g in glyphs:
        pos.append(len(bits))
        for b in g:
            bits += codes[b]
    pos.append(len(bits))
    out = bytearray((len(bits) + 7) // 8)
    for i, v in enumerate(bits):
        if v:
            out[i >> 3] |= 1 << (i & 7)
    return pos, bytes(out), len(bits)


def build(f, glyphs, widths):
    """New font bytes from a parsed original `f`, a full glyph list and (left, right) per glyph.
    Rebuilds the layout the loader expects (see Fnt.__init__) and keeps font0's code table."""
    import collections
    b0 = f.b
    widths = list(widths) + [(0, 0)] * (len(widths) % 2)          # 4-byte multiple: the next u32 is read with lw
    out = bytearray(b0[:f.wt_off])
    out += struct.pack('<I', 2 * len(widths)) + b''.join(struct.pack('<bb', l, r) for l, r in widths)
    out += struct.pack('<I', len(f.table2)) + f.table2
    assert len(out) % 4 == 0
    out += b'\0' * (4 * len(glyphs))                              # glyph-cache slots
    struct.pack_into('<H', out, 0xE, len(glyphs))
    freq = collections.Counter(x for g in glyphs for x in g)
    nodes = huffman_nodes(freq)
    pos, data, nbits = encode(glyphs, nodes)
    dic = b''.join(struct.pack('<3H', *n) for n in nodes)
    out += struct.pack('<8I', 0x20, len(dic), len(data), nbits, f.gbytes, len(glyphs) + 1, 4 * len(pos),
                       f.gbytes * len(glyphs))
    out += dic + struct.pack(f'<{len(pos)}I', *pos) + data
    out += b'\0' * (-len(out) % 16)
    o18, o04 = struct.unpack_from('<I', b0, 0x18)[0], struct.unpack_from('<I', b0, 0x04)[0]
    if 0 < o18 < len(b0):                                         # code table after the glyph data
        code = bytearray(b0[o18:o18 + 2 * f.count])
        code += b'\0' * (2 * len(glyphs) - len(code))
        n18 = len(out)
        out += code
    else:
        n18 = len(out) if o18 else 0
    struct.pack_into('<I', out, 0x18, n18)
    struct.pack_into('<I', out, 0x04, (n18 - (o18 - o04)) if o18 else o04)
    return bytes(out)


def ascii_art(g, w=24, h=24):
    px = []
    for byte in g:
        px += [byte & 15, byte >> 4]
    rows = []
    for y in range(h):
        rows.append(''.join(' .:-=+*#%@@@@@@@'[px[y * w + x]] for x in range(w)))
    return '\n'.join(rows)


if __name__ == '__main__':
    f = Fnt(open(sys.argv[1], 'rb').read())
    i = int(sys.argv[2]) if len(sys.argv) > 2 else 33
    for order in ('msb8', 'lsb8', 'lsb16', 'msb16'):
        try:
            print(order); print(ascii_art(f.glyph(i, order)))
        except Exception as e:
            print(order, 'ERR', e)
