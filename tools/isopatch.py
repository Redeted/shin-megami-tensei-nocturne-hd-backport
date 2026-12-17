"""Patch DDS3 files (and optionally the ELF) into a copy of the US Nocturne ISO.

Every replacement file is APPENDED after the end of DDS3.IMG, i.e. into the DUMMY.DAT padding that
follows it on the disc. Original IMG sectors are never touched, so the output can be re-patched any
number of times: the DDT is always rebuilt from the ORIGINAL disc's DDT. The ISO directory records of
DDS3.IMG (grows) and DUMMY.DAT (moves/shrinks) are updated so the file system stays consistent.

usage: isopatch.py ORIGINAL.iso OUT.iso DDS3_DIR [--add DDS3_DIR2 ...] [--elf SLUS_209.11] [--movies DIR] [--sdfix]
       DDS3_DIR mirrors disc paths (e.g. DDS3_DIR/fld/f/f001/f001.bf); --add: more such trees (the voice clips)
       Files that are not on the disc are added (dds3.DDS3.add); the grown DDT then moves after the appended data
       and its ISO9660 record follows (the game reads it whole, malloc'ed by its size, at boot).
       --movies: files named like MOVIE/ on the disc (E616.IPS, from movie.py) are written over the originals in
       place; each must fit in the original's sectors
       --sdfix: patch USERIRX/SDFSDMAN.IRX in place (sdfix.py: mono ADPCM streams play clean; needed by mono voices)
"""
import os, sys, struct, shutil, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dds3 import Iso, DDS3, SECTOR


def dir_record_offsets(iso: Iso, rlba=None, rsize=None):
    """-> {NAME: absolute byte offset of its directory record} for the root directory (or the one given)"""
    if rlba is None:
        iso.f.seek(16 * SECTOR)
        pvd = iso.f.read(SECTOR)
        rlba = struct.unpack_from('<I', pvd, 156 + 2)[0]
        rsize = struct.unpack_from('<I', pvd, 156 + 10)[0]
    iso.f.seek(rlba * SECTOR)
    d = iso.f.read(rsize)
    out, i = {}, 0
    while i < len(d):
        L = d[i]
        if L == 0:
            i = (i // SECTOR + 1) * SECTOR
            continue
        nl = d[i + 32]
        nm = d[i + 33:i + 33 + nl].decode('ascii', 'replace').split(';')[0].upper()
        out[nm] = rlba * SECTOR + i
        i += L
    return out


def _pvd(iso):
    iso.f.seek(16 * SECTOR)
    return iso.f.read(SECTOR)


def put_both(f, off, value):
    f.seek(off)
    f.write(struct.pack('<I', value) + struct.pack('>I', value))


def patch(orig_path, out_path, files, elf=None, movies=(), sdfix=False):
    orig = Iso(orig_path)
    base = DDS3(orig)
    if not os.path.exists(out_path):
        print('copying ISO ->', out_path)
        shutil.copyfile(orig_path, out_path)
    ddt = bytearray(base.ddt)
    img_lba, img_size, _ = orig.entry('DDS3.IMG')
    dum_lba, dum_size, _ = orig.entry('DUMMY.DAT')
    assert dum_lba == img_lba + (img_size + SECTOR - 1) // SECTOR, 'DUMMY.DAT does not follow DDS3.IMG'
    room = dum_size // SECTOR
    cursor = (img_size + SECTOR - 1) // SECTOR       # relative IMG sector index for appended data
    start = cursor
    recs = dir_record_offsets(orig)
    for attempt in range(30):      # a fresh 4 GB copy is often held briefly by antivirus scanning
        try:
            f = open(out_path, 'r+b'); break
        except PermissionError:
            time.sleep(2)
    else:
        raise SystemExit(f'cannot open {out_path} for writing (in use by PCSX2?)')
    with f:
        new = []
        for rel, data in files:
            key = rel.lower()
            n = (len(data) + SECTOR - 1) // SECTOR
            if cursor - start + n > room - 1:
                raise SystemExit('out of DUMMY.DAT room')
            f.seek((img_lba + cursor) * SECTOR)
            f.write(data + b'\0' * (n * SECTOR - len(data)))
            if key in base.files:
                struct.pack_into('<Ii', ddt, base.files[key][0] + 4, cursor, len(data))
            else:
                new.append((rel, cursor, len(data)))
            cursor += n
        img_end = cursor
        ddt_lba, ddt_size, _ = orig.entry('DDS3.DDT')
        if new:
            # new files: the DDT grows and no longer fits before DDS3.IMG; it moves after the appended data
            base.ddt = ddt
            ddt = bytearray(base.add(new))
            n = (len(ddt) + SECTOR - 1) // SECTOR
            if cursor - start + n > room - 1:
                raise SystemExit('out of DUMMY.DAT room')
            ddt_lba = img_lba + cursor
            cursor += n
            print(f'{len(new)} new files, DDT {ddt_size} -> {len(ddt)} bytes, moved to LBA {ddt_lba}')
        f.seek(ddt_lba * SECTOR)
        f.write(bytes(ddt) + b'\0' * ((-len(ddt)) % SECTOR))
        put_both(f, recs['DDS3.DDT'] + 2, ddt_lba)
        put_both(f, recs['DDS3.DDT'] + 10, len(ddt))
        used = cursor - start
        # directory records: IMG grows, DUMMY moves up and shrinks
        put_both(f, recs['DDS3.IMG'] + 10, img_size + (img_end - start) * SECTOR if img_size % SECTOR == 0 else img_end * SECTOR)
        put_both(f, recs['DUMMY.DAT'] + 2, dum_lba + used)
        put_both(f, recs['DUMMY.DAT'] + 10, dum_size - used * SECTOR)
        if movies:
            m_lba, m_size, _ = orig.entry('MOVIE')
            mdir = orig._dir(m_lba, m_size)
            mrecs = dir_record_offsets(orig, m_lba, m_size)
            for name, data in movies:
                lba, size, _ = mdir[name.upper()]
                if (len(data) + SECTOR - 1) // SECTOR > (size + SECTOR - 1) // SECTOR:
                    raise SystemExit(f'{name}: {len(data)} bytes, larger than the original ({size})')
                f.seek(lba * SECTOR)
                f.write(data + b'\0' * ((-len(data)) % SECTOR))
                put_both(f, mrecs[name.upper()] + 10, len(data))
            print(f'{len(movies)} movies written in place')
        if sdfix:
            import sdfix as _sdfix
            u_lba, u_size, _ = orig.entry(_sdfix.PATH[0])
            ulba, usize, _ = orig._dir(u_lba, u_size)[_sdfix.PATH[1]]
            orig.f.seek(ulba * SECTOR)
            fixed = _sdfix.patch(orig.f.read(usize))
            f.seek(ulba * SECTOR)
            f.write(fixed)
            print('SDFSDMAN.IRX: mono stream fix written in place')
        if elf is not None:
            e_lba, e_size, _ = orig.entry('SLUS_209.11')
            data = open(elf, 'rb').read()
            if len(data) != e_size:
                # the ELF may grow (elfext's extra segment): it is the last file, the sectors after it are
                # empty up to the UDF anchor in the last sector. Only the ISO9660 record is updated (the PS2
                # and PCSX2 read ISO9660; the UDF bridge already disagrees for DDS3.IMG).
                vol_end = struct.unpack_from('<I', _pvd(orig), 80)[0]
                assert e_lba + (len(data) + SECTOR - 1) // SECTOR <= vol_end - 1, 'ELF too large'
                lbas = []
                for off in recs.values():
                    orig.f.seek(off + 2)
                    lbas.append(struct.unpack('<I', orig.f.read(4))[0])
                assert max(lbas) == e_lba, 'ELF is not the last file'
                put_both(f, recs['SLUS_209.11'] + 10, len(data))
            f.seek(e_lba * SECTOR)
            f.write(data + b'\0' * ((-len(data)) % SECTOR))
    print(f'{len(files)} files appended, {used} sectors ({used * SECTOR / 1048576:.1f} MiB) of {room} used')


if __name__ == '__main__':
    orig, out, ddir = sys.argv[1:4]
    elf = sys.argv[sys.argv.index('--elf') + 1] if '--elf' in sys.argv else None
    dirs = [ddir] + [sys.argv[i + 1] for i, a in enumerate(sys.argv) if a == '--add']
    files = {}
    for dd in dirs:
        for dp, _, fs in os.walk(dd):
            for fn in fs:
                p = os.path.join(dp, fn)
                files[os.path.relpath(p, dd).replace('\\', '/')] = open(p, 'rb').read()
    files = list(files.items())
    movies = []
    if '--movies' in sys.argv:
        md = sys.argv[sys.argv.index('--movies') + 1]
        movies = [(fn, open(os.path.join(md, fn), 'rb').read()) for fn in sorted(os.listdir(md))]
    patch(orig, out, sorted(files), elf, movies, '--sdfix' in sys.argv)
