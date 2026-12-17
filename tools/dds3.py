"""Read-only access to the US PS2 Nocturne ISO: ISO9660 root dir + DDS3.DDT/DDS3.IMG.

DDT: tree of 12-byte LE entries <u32 name_off, u32 data, s32 size>, root at offset 0.
  dir:  size = -child_count, data = byte offset of first child entry in the DDT
  file: size = byte length,  data = 2048-byte sector index into DDS3.IMG
"""
import os
import struct

SECTOR = 2048


class Iso:
    def __init__(self, path):
        self.path = path
        self.f = open(path, 'rb')
        self.f.seek(16 * SECTOR)
        pvd = self.f.read(SECTOR)
        assert pvd[1:6] == b'CD001', 'not an ISO9660 image'
        root = pvd[156:156 + 34]
        self.root = self._dir(struct.unpack_from('<I', root, 2)[0], struct.unpack_from('<I', root, 10)[0])

    def _dir(self, lba, size):
        self.f.seek(lba * SECTOR)
        d = self.f.read(size)
        out, i = {}, 0
        while i < len(d):
            L = d[i]
            if L == 0:
                i = (i // SECTOR + 1) * SECTOR
                continue
            nl = d[i + 32]
            nm = d[i + 33:i + 33 + nl].decode('ascii', 'replace').split(';')[0]
            out[nm.upper()] = (struct.unpack_from('<I', d, i + 2)[0], struct.unpack_from('<I', d, i + 10)[0], d[i + 25])
            i += L
        return out

    def entry(self, name):
        return self.root[name.upper()]

    def read_file(self, name):
        lba, size, _ = self.entry(name)
        self.f.seek(lba * SECTOR)
        return self.f.read(size)


class DDS3:
    def __init__(self, iso: Iso, ddt_bytes=None):
        self.iso = iso
        self.ddt = bytearray(ddt_bytes if ddt_bytes is not None else iso.read_file('DDS3.DDT'))
        self.img_lba = iso.entry('DDS3.IMG')[0]
        self.files = {}  # lower path -> (entry_off, sector, size, real path)
        self._walk(0, '')

    def _name(self, o):
        return self.ddt[o:self.ddt.index(b'\0', o)].decode('ascii', 'replace')

    def _walk(self, off, path):
        no, data, size = struct.unpack_from('<IIi', self.ddt, off)
        p = (path + '/' + self._name(no)) if path else self._name(no)
        if size < 0:
            for k in range(-size):
                self._walk(data + 12 * k, p)
        else:
            self.files[p.lower()] = (off, data, size, p)

    def children(self, dir_off):
        """[(name, entry offset)] of a directory entry"""
        _, data, size = struct.unpack_from('<IIi', self.ddt, dir_off)
        assert size < 0
        return [(self._name(struct.unpack_from('<I', self.ddt, data + 12 * k)[0]), data + 12 * k) for k in range(-size)]

    def add(self, new):
        """Add files that are not in the DDT: new = [(path, sector, size)]. The game looks names up by binary search
        (strcmp) over a directory's children, which sit in one block: every directory that gains a child gets a new,
        sorted copy of its block appended (the old block stays, unused; every other offset is unchanged), new
        directories get their own blocks. -> new DDT bytes"""
        ddt = self.ddt
        tree = {}
        for path, sec, size in new:
            *dirs, leaf = path.split('/')
            t = tree
            for d in dirs:
                t = t.setdefault(d, {})
            t[leaf] = (sec, size)

        def name(s):
            off = len(ddt)
            ddt.extend(s.encode('ascii') + b'\0')
            return off

        def block(entries):
            """entries: [(name bytes, name_off, data, size)] -> offset of the sorted block"""
            entries.sort(key=lambda e: e[0])
            ddt.extend(b'\0' * ((-len(ddt)) % 4))
            off = len(ddt)
            for _, no, data, size in entries:
                ddt.extend(struct.pack('<IIi', no, data, size))
            return off

        def new_dir(sub):
            ents = []
            for n, node in sub.items():
                if isinstance(node, dict):
                    data, cnt = new_dir(node)
                    ents.append((n.encode(), name(n), data, -cnt))
                else:
                    ents.append((n.encode(), name(n), node[0], node[1]))
            return block(ents), len(ents)

        def walk(dir_off, sub):
            have = {n: o for n, o in self.children(dir_off)}
            add = []
            for n, node in sub.items():
                if n in have:
                    assert isinstance(node, dict), f'{n}: already on disc'
                    walk(have[n], node)
                elif isinstance(node, dict):
                    data, cnt = new_dir(node)
                    add.append((n.encode(), name(n), data, -cnt))
                else:
                    add.append((n.encode(), name(n), node[0], node[1]))
            if add:
                old = [(n.encode(),) + struct.unpack_from('<IIi', ddt, o) for n, o in self.children(dir_off)]
                assert [e[0] for e in old] == sorted(e[0] for e in old), 'directory not in strcmp order'
                ents = old + add
                off = block(ents)
                struct.pack_into('<Ii', ddt, dir_off + 4, off, -len(ents))

        walk(0, tree)
        return bytes(ddt)

    def read(self, path):
        off, sec, size, _ = self.files[path.lower()]
        self.iso.f.seek((self.img_lba + sec) * SECTOR)
        return self.iso.f.read(size)

    def glob(self, pred):
        return sorted((v for v in self.files.values() if pred(v[3])), key=lambda v: v[1])

    def extract(self, pred, outdir):
        n = 0
        for off, sec, size, p in self.glob(pred):
            dst = os.path.join(outdir, *p.split('/'))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            with open(dst, 'wb') as w:
                w.write(self.read(p))
            n += 1
        return n


if __name__ == '__main__':
    import sys
    iso, outdir, *exts = sys.argv[1:]
    d = DDS3(Iso(iso))
    exts = tuple(e.lower() for e in exts)
    print(d.extract(lambda p: p.lower().endswith(exts), outdir), 'files')
