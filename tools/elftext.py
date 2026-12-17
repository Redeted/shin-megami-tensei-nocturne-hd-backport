"""Find string pointer tables in SLUS_209.11 and match them to Steam text tables (EN).

ELF: PH1 va 0x100000 <- off 0x1000, PH2 va 0x2f5680 <- off 0x1f6680 (both: va = off + 0xFF000).
Writes work/elf_tables.json: [{asset, ptr_off, count, row0, score}, ...]
"""
import os, sys, json, struct, re, difflib, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M

WORK = M.WORK
ELF = os.path.join(WORK, 'ps2', 'SLUS_209.11')
DELTA = 0xFF000
VA_LO, VA_HI = 0x100000, 0x5a0330


def load():
    return open(ELF, 'rb').read()


def cstr(d, off, limit=400):
    end = d.find(b'\0', off, off + limit)
    return None if end < 0 else d[off:end]


def is_text(b):
    if b is None:
        return False
    if b == b'':
        return True
    return all(32 <= c < 127 or c in (10,) or c >= 0x80 for c in b)


def pointer_runs(d, min_len=6):
    """Runs of consecutive u32 that point at NUL-terminated strings in the image."""
    runs, cur = [], []
    for i in range(0, len(d) - 3, 4):
        v = struct.unpack_from('<I', d, i)[0]
        ok = VA_LO <= v < VA_HI and (v - DELTA) < len(d)
        if ok:
            s = cstr(d, v - DELTA)
            ok = is_text(s) and (s is None or len(s) < 400)
        if ok:
            cur.append(i)
        else:
            if len(cur) >= min_len:
                runs.append((cur[0], len(cur)))
            cur = []
    return runs


def ascii_part(b):
    return re.sub(rb'[\x80-\xff].', b'', b).decode('latin1')


def norm(s):
    return re.sub(r'[^a-z0-9]', '', s.lower())


def merge(found):
    """Join segments of the same asset whose row numbers continue across the gap between them
    (gap entries had no exact text match, but sit at the right row)."""
    found = sorted(found, key=lambda f: f['ptr_off'])
    out = []
    for f in found:
        p = out[-1] if out else None
        if p and p['asset'] == f['asset']:
            gap = (f['ptr_off'] - p['ptr_off']) // 4
            if gap >= p['count'] and p['row0'] + gap == f['row0'] and gap - p['count'] <= 64:
                p['count'] = gap + f['count']
                p['exact'] += f['exact']
                continue
        out.append(dict(f))
    # a segment whose leading rows exactly fill the gap before it starts at row 0 there
    for i, f in enumerate(out):
        prev_end = out[i - 1]['ptr_off'] + 4 * out[i - 1]['count'] if i else None
        if prev_end is not None and 0 < f['row0'] == (f['ptr_off'] - prev_end) // 4:
            f['ptr_off'] = prev_end
            f['count'] += f['row0']
            f['row0'] = 0
    return out


SINGLE_ASSETS = ('CAMP', 'CONFIG', 'SAVE', 'ETC', 'FACILITY', 'AREA', 'BASYO', 'FLDTERM', 'FLOOR', 'AUTOMAP',
                 'GUIDE', 'RESULT2_MES_DATA', 'CMPMESDATA', 'ITEM', 'SKILL', 'DEVIL', 'RACE', 'HEARTS', 'MISCACTION')


# PS2 labels that HD renamed (PS2 text -> HD English text), for the single-entry pass
RENAMED = {'SP Items': 'Key Items'}


# entries the scanners cannot find: (asset, row, pointer va, width key)
#  - CONFIG titles: a table of {char *name; int n} records (stride 8) at va 0x528f28
#  - camp menu "Load" (va 0x343f20): HD dropped it from CAMP, the Steam build has it in CAMP_STEAM
#  - facility menus (Cathedral 0x32d1a8, shop 0x32f640, Rag 0x3305c8, fountain 0x3306d0): each facility has its own
#    copy of "Talk"/"Leave"; "Talk" is 6 HD rows and "Leave" is HD "Exit", so the exact-text scanner skips them
FACILITY = {0x32d1ac: 4, 0x32d1b0: 5, 0x32d1b4: 6, 0x32d1b8: 15, 0x32d1cc: 8, 0x32d1d0: 9, 0x32d1d8: 11,
            0x32d1dc: 12, 0x32d1e0: 13, 0x32f648: 52, 0x32f64c: 53, 0x3305cc: 32, 0x3305d0: 33, 0x3305d8: 35,
            0x3306e8: 47, 0x3306f4: 37, 0x3306f8: 38,
            0x330a10: 15}                 # Cathedral screen titles: Register (0x330a14 View is found)
#  - title menu help: two pointers per option (one per line) at 0x342fd0: New game, Load game, Config; "Start the
#    game" is shared by the first two. HD rows have the same text with a newline: 5th field = line of the row.
#    Special (0x342fe8..0x342ff0, a trailer for another game) stays English.
TITLE_HELP = [('common_en:ETC_EN', 13, 0x342fd0, 0), ('common_en:ETC_EN', 13, 0x342fd4, 1),
              ('common_steam_en:ETC_STEAM_EN', 0, 0x342fd8, 0), ('common_steam_en:ETC_STEAM_EN', 0, 0x342fdc, 1),
              ('common_en:ETC_EN', 14, 0x342fe0, 0), ('common_en:ETC_EN', 14, 0x342fe4, 1)]
#  - mode select help (new game: NORMAL / HARD): 3 line pointers per option at 0x342ff8 (NORMAL: 1 line, then two
#    pointers to a blank glyph string that stay) and 0x343008 (HARD: 3 lines). HD's TSELHELP rows have other line
#    breaks, so the row is reflowed into the pointer count: 6th field = number of lines.
MODESEL_HELP = [('common_en:ETC_EN', 10, 0x342ff8, 0, 1)] + \
               [('common_en:ETC_EN', 11, 0x343008 + 4 * i, i, 3) for i in range(3)]
MANUAL = [(a, r, va, 'TITLE', line) for a, r, va, line in TITLE_HELP] + \
         [(a, r, va, 'MODESEL', line, n) for a, r, va, line, n in MODESEL_HELP] + \
         [('common_en:CONFIG_EN', r, 0x528f28 + 8 * r, 'CONFIG') for r in range(4)] + \
         [('common_steam_en:CAMP_STEAM_EN', 0, 0x343f20, 'CAMP')] + \
         [('common_en:FACILITY_EN', r, va, 'FACILITY') for va, r in FACILITY.items()] + \
         [('common_en:CAMP_EN', 26 + i, 0x349388 + 4 * i, 'CAMP') for i in range(6)] + \
         [('common_en:ETC_EN', 3 + i, 0x5487fc + 4 * i, 'NAMEYN') for i in range(2)]
#  - name entry confirm: {'Is this okay?', 'Yes', 'No'} at 0x5487f8; the prompt is found, Yes/No match many
#    HD rows so the single-entry pass skips them: HD NMEDRAW rows (ETC 3/4).
#  - stat names for the level-up message <V 8> (0x349388: Strength, Intelligence, Magic, Vitality, Agility, Luck).
#    HD has no full names in any language; its CAMP rows 26-31 (Str, In, Mag, Vit, Agi, Luc) are the same six in
#    the same order, so the level-up reads like HD ('¡Su Mag ha aumentado un 1!').


def manual():
    return [dict(asset=a, ptr_off=va - DELTA, count=1, row0=r, exact=1, score=1.0, single=True, key=k,
                 **({'line': x[0]} if x else {}), **({'nlines': x[1]} if len(x) > 1 else {}))
            for a, r, va, k, *x in MANUAL]


def singles(d, found):
    """Pointer-table entries outside the matched segments whose text equals exactly one UI row
    (menus that mix rows out of order). Added as 1-entry segments."""
    data = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
    inv = collections.defaultdict(set)
    rawtxt = {}
    for k, v in data.items():
        base = k.split(':')[1].rsplit('_', 1)[0]
        if base not in SINGLE_ASSETS or not v['rows'] or not all(M.PAGE.match(r[0]) for r in v['rows']):
            continue
        for i, r in enumerate(v['rows']):
            n = norm(M.strip_hd(r[1]))
            if len(n) >= 2:
                inv[n].add((k, i))
                rawtxt[(k, i)] = M.strip_hd(r[1]).strip()
    covered = {f['ptr_off'] + 4 * k for f in found for k in range(f['count'])}
    seg_assets = collections.defaultdict(set)          # run start -> assets already matched in that run
    runs = pointer_runs(d, min_len=2)
    for start, n in runs:
        for f in found:
            if start <= f['ptr_off'] < start + 4 * n:
                seg_assets[start].add(f['asset'])
    out = []
    for start, n in runs:
        for k in range(n):
            off = start + 4 * k
            if off in covered:
                continue
            s = cstr(d, struct.unpack_from('<I', d, off)[0] - DELTA) or b''
            ren = RENAMED.get(ascii_part(s).strip())
            if ren:
                s = ren.encode()
            c = inv.get(norm(ascii_part(s)))
            if not c:
                continue
            assets = {a for a, _ in c}
            near = {f['asset'] for f in found if abs(f['ptr_off'] - off) <= 0x100 and not f.get('single')}
            pick = ([x for x in c if x[0] in seg_assets[start]] or [x for x in c if x[0] in near]
                    or (sorted(c) if len(assets) == 1 else []))
            if pick:
                txt = ascii_part(s).strip()
                pick = [x for x in pick if rawtxt.get(x) == txt] or pick      # same capitalisation first
                a, r = sorted(pick)[0]
                out.append(dict(asset=a, ptr_off=off, count=1, row0=r, exact=1, score=1.0, single=True))
    return out


def main():
    d = load()
    runs = pointer_runs(d)
    print(len(runs), 'pointer runs')
    data = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
    tables = {k: [r[1] for r in v['rows']] for k, v in data.items()
              if len(v['rows']) >= 6 and all(M.PAGE.match(r[0]) for r in v['rows'])}
    # index: normalised steam string -> [(asset, row)]
    inv = collections.defaultdict(list)
    for k, rows in tables.items():
        for i, s in enumerate(rows):
            n = norm(M.strip_hd(s))
            if len(n) >= 3:
                inv[n].append((k, i))
    found = []
    for start, n in runs:
        strs = [ascii_part(cstr(d, struct.unpack_from('<I', d, start + 4 * k)[0] - DELTA) or b'') for k in range(n)]
        cand = [set((a, r - k) for a, r in inv.get(norm(s), [])) for k, s in enumerate(strs)]
        # greedy segmentation: extend a segment while its key keeps getting hits (allow gaps of 12)
        k = 0
        while k < n:
            if not cand[k]:
                k += 1; continue
            best = None
            for key in sorted(cand[k]):          # sorted: ties resolve the same way every run
                hits, last, j = 0, k, k
                while j < n and j - last <= 12:
                    if key in cand[j]:
                        hits += 1; last = j
                    j += 1
                if not best or hits > best[1]:
                    best = (key, hits, last)
            key, hits, last = best
            if hits >= 4:
                # extend start backwards over unmatched entries that still fit the table
                s0 = k
                while s0 > 0 and not cand[s0 - 1] and key[1] + s0 - 1 >= 0 and (not found or found[-1]['ptr_off'] + 4 * found[-1]['count'] <= start + 4 * (s0 - 1)):
                    s0 -= 1
                rows = tables[key[0]]
                cnt = last - s0 + 1
                sims = [difflib.SequenceMatcher(None, norm(strs[i]), norm(M.strip_hd(rows[key[1] + i]))).ratio()
                        for i in range(s0, last + 1) if 0 <= key[1] + i < len(rows)]
                found.append(dict(asset=key[0], ptr_off=start + 4 * s0, count=cnt, row0=key[1] + s0, exact=hits,
                                  score=round(sum(sims) / max(1, len(sims)), 2)))
                f = found[-1]
                print(f"{f['ptr_off']:#08x} n={cnt:5d} -> {key[0]:32s} row0={f['row0']:5d} exact={hits:4d} sim={f['score']:.2f} {strs[s0:s0+2]}")
            k = last + 1
    found = merge(found)
    found = sorted(found + singles(d, found), key=lambda f: f['ptr_off'])
    taken = {f['ptr_off'] for f in found}
    found = sorted(found + [m for m in manual() if m['ptr_off'] not in taken], key=lambda f: f['ptr_off'])
    json.dump(found, open(os.path.join(WORK, 'elf_tables.json'), 'w'), indent=1)


if __name__ == '__main__':
    main()
