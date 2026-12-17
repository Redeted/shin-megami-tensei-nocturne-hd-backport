"""Place names stored in fixed-size ELF records (no pointers, so elftext/elfpatch never see them).

  AREA, BASYO, FLOOR: arrays of {u16 group; u16 index; char name[24]} (stride 28) in the same order as the HD
      rows, whose ids are <ASSET><group>_L<index> (FLOOR groups 103/104/110 are 3/4/10 on PS2); an array ends at
      a (0, 0) header. Names are shown in the field (area banner), on the map, in the save files...
  FLDTERM: plain char[] tables indexed by row number: FLDNM (map titles, char[26]) and NMLNM/SMLNM (terminal
      and save names, char[32]).
  ETC:PANELMES: field action prompts ("x Open Door", Talk, Examine, Climb Ladder...), char[16] at 0x3094f0 + 16*n
      (row 0 is a dummy "A"). Not in the FLDALL.TBL range: the game reads the ELF copy.

The game does not use the ELF copy: at field start it loads fld/f/bin/FLDALL.TBL over va 0x30a670 (the file is
the same bytes as the ELF up to 0x312050, past the last table), so the patched range is also written into that
file under work/out/LANG/dds3. The ELF copy is patched too, for consistency.

Each record's name is replaced in place with the HD translation of the same row id; names that do not fit in
the record get the language's SHORT form (abbreviations chosen by hand, listed below); a name with no short
form that still does not fit is reported and keeps the English. PS2 placeholders ("Large Map 1", "Reserve")
are left alone. Run after elfpack, on work/out/LANG/SLUS_209.11.

usage: python elfrecords.py LANG
"""
import os, re, sys, json, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M
import charmap as C
import hd2ps2 as H
import langtext as LT

WORK = M.WORK
DELTA = 0xFF000

# (asset, first record va, stride, layout)  'hdr': u16 group, u16 index, then the name;  'idx': row L<n> at base + n*stride
# 'idx' tables also give their last row number: HD appends rows (e.g. FLDNM 60/61) that are past the PS2 table
TABLES = [('AREA', 0x30ab6c, 28, 'hdr'), ('BASYO', 0x30d72c, 28, 'hdr'), ('FLOOR', 0x30fbd0, 28, 'hdr'),
          ('FLDTERM:FLDNM', 0x30a670, 26, ('idx', 46)), ('FLDTERM:NMLNM', 0x311450, 32, ('idx', 31)),
          ('FLDTERM:SMLNM', 0x311850, 32, ('idx', 63)),
          ('ETC:PANELMES', 0x3094f0, 16, ('idx', 11))]   # field action prompts (x Open Door, Talk, Examine...)
PLACEHOLDER = re.compile(r'^(Large Map \d.*|Reserve|)$')

# translations too long for their record (bytes; an accent costs 2): language -> {HD text: short form}
SHORT = {'es': {
    'Estación de Yoyogi-Koen': 'Est. de Yoyogi-Koen',
    'Estación de Kasumigaseki': 'Est. de Kasumigaseki',
    'Estación de Higashi-Ikebukuro': 'Est. Higashi-Ikebukuro',
    'Instalación subterránea': 'Instalación subt.',
    'Vestíbulo del centro médico': 'Vest. del C. médico',
    'Intersección de Hachiko': 'Cruce de Hachiko',
    'Centro comercial subterráneo (S1)': 'C. comercial subt. (S1)',
    'Centro comercial subterráneo (S2)': 'C. comercial subt. (S2)',
    'S15: Planta del núcleo verdadero': 'S15: Núcleo verdadero',
    'Vestíbulo principal (S1)': 'Vest. principal (S1)',
    'Vestíbulo principal (P1)': 'Vest. principal (P1)',
    'Pasillo del santuario interior': 'Pasillo del sagrario',
    'Centro médico de Shinjuku': 'C. médico de Shinjuku',
    'Gimnasio Nacional de Yoyogi': 'Gimnasio Nac. de Yoyogi',
    'Estadio de atletismo de Yoyogi': 'Estadio de Yoyogi',
    'Museo de arte occidental': 'Museo arte occidental',
    'Ciudad electrónica de Akihabara': 'Ciudad elec. Akihabara',
    'Paso subterráneo: salida Waseda': 'P. subt.: salida Waseda',
    'Paso subterráneo: salida Harumi': 'P. subt.: salida Harumi',
    'Acceso a centro comercial subterráneo': 'Acceso a C. comercial',
    'Sala del tesoro amarillo': 'Sala tesoro amarillo',
    'Gran paso subterráneo de Ginza': 'Gran paso subt. de Ginza',
    'Gran paso subterráneo de Ginza A': 'Gran paso subt. de Ginza A',
    'Gran paso subterráneo de Ginza B': 'Gran paso subt. de Ginza B',
    'Marunouchi-Chiyoda (Torre de Kagutsuchi)': 'Torre de Kagutsuchi',
}}


def encode(s):
    t = H.to_ascii(M.strip_hd(s).strip())
    return C.to_bytes(t) if C.MAP else t.encode('ascii')


def hd_rows(lang, asset):
    """row id -> (English, translation)"""
    base, _, sub = asset.partition(':')
    en = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))[f'common_en:{base}_EN']
    tr = LT.hd_text(lang)[
        f'common_{lang}:{base}_{lang.upper()}']
    return {r[0]: (r[1], t[1]) for r, t in zip(en['rows'], tr['rows']) if r[0].startswith(sub)}


def records(d, asset, base, stride, layout, rows):
    """yield (file offset of the name, room in bytes incl. NUL, PS2 English, row id)"""
    if layout == 'hdr':
        order = list(rows)
        for k, rid in enumerate(order):
            off = base - DELTA + stride * k
            g, i = struct.unpack_from('<HH', d, off)
            if (g, i) == (0, 0):
                break
            hg, hi = map(int, re.match(r'[A-Za-z]+(\d+)_L(\d+)$', rid).groups())
            if (g, i) != (hg % 100, hi):
                raise SystemExit(f'{asset}: record {k} is ({g},{i}), HD row {rid}: layout changed')
            yield off + 4, stride - 4, d[off + 4:off + stride].split(b'\0')[0], rid
    else:
        last = layout[1]
        for rid in rows:
            n = int(rid.rsplit('_L', 1)[1])
            if not 1 <= n <= last:
                continue
            off = base - DELTA + stride * n
            old = d[off:off + stride].split(b'\0')[0]
            # same row number but another place (HD reused Sub-Terminal 62/63 for new areas): skip
            if not set(re.findall(r'[a-z]{3,}', old.decode('latin1').lower())) & \
                    set(re.findall(r'[a-z]{3,}', rows[rid][0].lower())):
                continue
            yield off, stride, old, rid


def main(lang):
    path = os.path.join(WORK, 'out', lang, 'SLUS_209.11')
    d = bytearray(open(path, 'rb').read())
    short = dict(LT.get(lang, 'short'), **SHORT.get(lang, {}))
    done = kept = 0
    for asset, base, stride, layout in TABLES:
        rows = hd_rows(lang, asset)
        for off, room, old, rid in list(records(d, asset, base, stride, layout, rows)):
            en, tr = rows[rid]
            old_t = old.decode('latin1')
            if PLACEHOLDER.match(old_t.strip()) or not tr.strip() or H.is_placeholder(tr, lang):
                continue
            txt = M.strip_hd(tr).strip()
            b = encode(txt)
            if len(b) >= room and txt in short:
                b = encode(short[txt])
            if len(b) >= room:
                print(f'  {asset} {rid} {txt!r}: {len(b)} bytes, room {room - 1}; kept {old_t!r}')
                kept += 1
                continue
            if old_t.endswith(' ') and len(b) + 1 < room:      # PS2 pads some map titles with a space
                b += b' '
            d[off:off + room] = b + bytes(room - len(b))
            done += 1
    open(path, 'wb').write(d)
    print(f'{done} place names written, {kept} kept -> {path}')
    write_tbl(lang, d)


TBL, TBL_VA, TBL_SAME_TO = 'fld/f/bin/FLDALL.TBL', 0x30a670, 0x312050


def write_tbl(lang, d):
    import dds3, tmxtext
    orig_elf = open(os.path.join(WORK, 'ps2', 'SLUS_209.11'), 'rb').read()
    tbl = bytearray(dds3.DDS3(dds3.Iso(tmxtext.ISO)).read(TBL))
    lo, hi = TBL_VA - DELTA, TBL_SAME_TO - DELTA
    if bytes(tbl[:hi - lo]) != orig_elf[lo:hi]:
        raise SystemExit(f'{TBL} no longer matches the ELF at {TBL_VA:#x}: layout changed')
    tbl[:hi - lo] = d[lo:hi]
    dst = os.path.join(WORK, 'out', lang, 'dds3', *TBL.split('/'))
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    open(dst, 'wb').write(tbl)
    print(f'  -> {dst}')


if __name__ == '__main__':
    main(sys.argv[1] if len(sys.argv) > 1 else 'es')
