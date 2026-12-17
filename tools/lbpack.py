"""Field packs (fld/*/f###/f###_0xx.LB): the game runs the field script from the packed, compressed BF
chunk, not from the loose f###.bf. Every LB holding a BF chunk gets the compiled script re-packed.

LB layout: chunks aligned to 0x40, each [01, compressed?, type, 00][u32 16 + data size][tag[4]][u32 unpacked
size] + data; then an END0 record (ff 00 00 00 10 00 00 00 'END0' ...) padded to 0x40.

Compression (checked against all 2,834 compressed chunks on the US disc, byte exact): a token byte
t = op << 4 | n. Ops come in pairs: even op = count n (1..15; n == 0: u16 count follows), odd op = count 16 + n.
  0/1 literal bytes      2/3 zeros            4/5 one byte (follows) repeated
  6/7 copy from u8 distance (follows)        8/9 copy from u16 distance (follows)
  a/b bytes each followed by a zero byte (the data bytes follow)
The stream ends with 0xff.

usage: lbpack.py LANG        -> work/out/LANG/dds3/fld/.../f###_0xx.lb for every compiled f###.bf
       lbpack.py --selftest  -> decode every chunk on the disc, round-trip the 50 field scripts
"""
import os, sys, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

ALIGN = 0x40


# ---------------------------------------------------------------- codec
def decompress(c, size):
    out, i = bytearray(), 0
    while len(out) < size:
        t = c[i]; i += 1
        op, n = t >> 4, t & 15
        if op >= 0xC:
            raise ValueError(f'unknown token {t:#x} at {i - 1}')
        if op & 1:
            m = 16 + n
        elif n:
            m = n
        else:
            m = c[i] | c[i + 1] << 8; i += 2
        k = op >> 1
        if k == 0:
            out += c[i:i + m]; i += m
        elif k == 1:
            out += bytes(m)
        elif k == 2:
            out += bytes([c[i]]) * m; i += 1
        elif k in (3, 4):
            if k == 3:
                dist = c[i]; i += 1
            else:
                dist = c[i] | c[i + 1] << 8; i += 2
            if not 0 < dist <= len(out):
                raise ValueError('bad distance')
            for _ in range(m):
                out.append(out[-dist])
        else:
            for j in range(m):
                out += bytes((c[i + j], 0))
            i += m
    if len(out) != size or c[i:i + 1] != b'\xff':
        raise ValueError('size or terminator mismatch')
    return bytes(out)


def _count(op, m):
    """token bytes for an even op with count m (1..65535)"""
    if m <= 15:
        return bytes([op << 4 | m])
    if m <= 31:
        return bytes([(op + 1) << 4 | (m - 16)])
    return bytes([op << 4]) + struct.pack('<H', m)


def compress(data):
    data = bytes(data)
    n = len(data)
    out = bytearray()
    lit = bytearray()
    heads, prev = {}, [0] * n            # 3-byte hash chains

    def add(pos):
        if pos + 3 <= n:
            h = data[pos:pos + 3]
            prev[pos] = heads.get(h, -1)
            heads[h] = pos

    def flush():
        p = 0
        while p < len(lit):
            m = min(len(lit) - p, 0xFFFF)
            out.extend(_count(0, m)); out.extend(lit[p:p + m]); p += m
        lit.clear()

    i = 0
    while i < n:
        best = (0, None)                 # (saving, (kind, out_len, extra))
        b = data[i]
        # runs
        j = i
        while j < n and data[j] == b and j - i < 0xFFFF:
            j += 1
        run = j - i
        if b == 0 and run >= 2:
            cost = len(_count(2, run))
            best = max(best, (run - cost, ('z', run, None)), key=lambda x: x[0])
        elif run >= 3:
            cost = len(_count(4, run)) + 1
            best = max(best, (run - cost, ('r', run, b)), key=lambda x: x[0])
        # interleaved zeros: x 00 x 00 ...
        k = 0
        while i + 2 * k + 1 < n and data[i + 2 * k + 1] == 0 and k < 0xFFFF:
            k += 1
        if k >= 2:
            cost = len(_count(0xA, k)) + k
            best = max(best, (2 * k - cost, ('i', 2 * k, k)), key=lambda x: x[0])
        # back-reference
        if i + 3 <= n:
            cand, depth, bl, bd = heads.get(data[i:i + 3], -1), 0, 0, 0
            while cand >= 0 and depth < 96:
                dist = i - cand
                if dist > 0xFFFF:
                    break
                L = 0
                while i + L < n and data[cand + L] == data[i + L] and L < 0xFFFF:
                    L += 1
                if L > bl or (L == bl and dist < bd):
                    bl, bd = L, dist
                cand = prev[cand]; depth += 1
            if bl >= 3:
                cost = len(_count(6 if bd <= 255 else 8, bl)) + (1 if bd <= 255 else 2)
                best = max(best, (bl - cost, ('b', bl, bd)), key=lambda x: x[0])
        if best[0] <= 0:
            lit.append(b); add(i); i += 1
            continue
        flush()
        kind, L, x = best[1]
        if kind == 'z':
            out += _count(2, L)
        elif kind == 'r':
            out += _count(4, L) + bytes([x])
        elif kind == 'i':
            out += _count(0xA, x) + bytes(data[i + 2 * q] for q in range(x))
        else:
            out += (_count(6, L) + bytes([x])) if x <= 255 else (_count(8, L) + struct.pack('<H', x))
        for q in range(i, i + L):
            add(q)
        i += L
    flush()
    out.append(0xFF)
    return bytes(out)


# ---------------------------------------------------------------- LB container
def chunks(b):
    """-> ([(head4, tag, data, usize)], trailer bytes from the END0 record on)"""
    out, off = [], 0
    while off + 16 <= len(b) and b[off] == 1:
        cs, tag, us = struct.unpack_from('<I4sI', b, off + 4)
        out.append((bytes(b[off:off + 4]), tag, bytes(b[off + 16:off + cs]), us))
        off = (off + cs + ALIGN - 1) & ~(ALIGN - 1)
    return out, bytes(b[off:])


def build(chs, trailer):
    out = bytearray()
    for head, tag, data, us in chs:
        out += head + struct.pack('<I', 16 + len(data)) + tag + struct.pack('<I', us) + data
        out += bytes(-len(out) % ALIGN)
    return bytes(out + trailer)


def replace_bf(lb, bf):
    chs, trailer = chunks(lb)
    hit = 0
    for k, (head, tag, data, us) in enumerate(chs):
        if tag.rstrip(b'\0') == b'BF':
            assert head[1] == 1, 'BF chunk not compressed'
            c = compress(bf)
            assert decompress(c, len(bf)) == bf
            chs[k] = (head, tag, c, len(bf)); hit += 1
    assert hit == 1, f'{hit} BF chunks'
    new = build(chs, trailer)
    back = [(t, decompress(c, u)) for _, t, c, u in chunks(new)[0] if t.rstrip(b'\0') == b'BF']
    assert back == [(chs[k][1], bf) for k in range(len(chs)) if chs[k][1].rstrip(b'\0') == b'BF']
    return new


# ---------------------------------------------------------------- tool
def _disc():
    import msgmatch as M
    from dds3 import Iso, DDS3
    from paths import ISO
    return M, DDS3(Iso(ISO))


def bf_packs(d):
    """[(lb path, loose bf path)] for every LB on the disc with a BF chunk"""
    res = []
    for p in sorted(x for x in d.files if x.endswith('.lb') and x.startswith('fld/')):
        off, size = d.files[p][1], d.files[p][2]
        head = d.read(p)
        if any(t.rstrip(b'\0') == b'BF' for _, t, _, _ in chunks(head)[0]):
            res.append((p, p.rsplit('/', 1)[0] + '/' + p.split('/')[-2] + '.bf'))
    return res


def selftest():
    M, d = _disc()
    n = 0
    for p in sorted(x for x in d.files if x.endswith('.lb')):
        for head, tag, data, us in chunks(d.read(p))[0]:
            if head[1] == 1:
                decompress(data, us); n += 1
    print(n, 'compressed chunks decode')
    grow = []
    for lb, bfp in bf_packs(d):
        raw = d.read(bfp)
        orig = d.read(lb)
        new = replace_bf(orig, raw)
        c0 = [x for x in chunks(orig)[0] if x[1].startswith(b'BF')][0][2]
        c1 = compress(raw)
        assert decompress(c1, len(raw)) == raw
        others0 = [x for x in chunks(orig)[0] if not x[1].startswith(b'BF')]
        others1 = [x for x in chunks(new)[0] if not x[1].startswith(b'BF')]
        assert others0 == others1
        grow.append(len(c1) - len(c0))
    print(len(grow), 'field scripts round-trip; our compressor vs original: '
          f'{sum(grow):+d} bytes total, worst {max(grow):+d}, best {min(grow):+d}')


def main(lang):
    M, d = _disc()
    src = os.path.join(M.WORK, 'out', lang, 'dds3')
    done = 0
    for lb, bfp in bf_packs(d):
        f = os.path.join(src, *bfp.split('/'))
        if not os.path.exists(f):
            continue
        bf = open(f, 'rb').read()
        orig = d.read(lb)
        new = replace_bf(orig, bf)
        dst = os.path.join(src, *lb.split('/'))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        open(dst, 'wb').write(new)
        done += 1
        print(f'{lb}: {len(orig)} -> {len(new)} bytes')
    print(done, 'field packs rebuilt')


if __name__ == '__main__':
    if sys.argv[1] == '--selftest':
        selftest()
    else:
        main(sys.argv[1])
