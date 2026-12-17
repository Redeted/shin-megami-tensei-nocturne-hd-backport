"""Rewrite ELF string tables (demon/skill/item names, menus...) with Steam HD text.

Strings are repacked into the bytes the ORIGINAL strings of the rewritten tables occupied (the pool).
Tables are taken in priority order and a table is only included if everything still fits.
Strings whose address is also referenced from outside our tables are left untouched.

usage: elfpatch.py LANG  -> work/out/<LANG>/SLUS_209.11
"""
import os, sys, json, struct, re, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT
import elftext as E, msgmatch as M, hd2ps2 as H, charmap as C, elfext as X, elfcode as XC

PRIORITY = ['DEVIL', 'ITEM', 'SKILL', 'RACE', 'MISCACTION', 'HEARTS', 'CAMP', 'FACILITY', 'AISYO']
SKIP_OLD = re.compile(rb'0x[0-9A-Fa-f]+|Reserve|\(?RESERVE\)?|')


# name budgets measured on screen (charmap.px units), wider than the widest English name
MEASURED_LIMITS = {'ITEM': 145,      # camp item list, with LAYOUT below applied
                   'CONFIG': 170,    # Ajustes titles: room left of the ON / OFF column
                   'TITLE': 250,     # title menu help lines: from x 335 to the screen edge (~1 window px per unit)
                   'MODESEL': 250}   # mode select help: from x 287 of 611 to the edge (~1.25 window px per unit)

# code/data patches: (va, original u32, new u32, why)
LAYOUT = [
    (0x238f3c, 0x24040040, 0x240400e0, 'camp item list: x sign sprite 10 px right (li a0,0x40 -> 0xe0)'),
    (0x239018, 0x24440810, 0x24440890, 'camp item list: count 8 px right (addiu a0,v0,0x810 -> 0x890)'),
    (0x54feb0, 0x00643225, 0x00006425, 'camp item list: count format "%2d" -> "%d" (left-aligned after the x)'),
    # battle result ITEM rows (0x20b158, 3 rows: name at row x, x sign sprite, drop count). Units ~11 per window px
    # at 611 px; names fitted to 145 px end near window x 505 (row starts ~348), the slot ends ~548.
    (0x20b24c, 0x26a40650, 0x26a40720, 'result item rows: x sign sprite ~19 px right (addiu a0,s5,1616 -> 1824)'),
    (0x20b268, 0x26a40740, 0x26a40750, 'result item rows: drop count ~1.5 px right (addiu a0,s5,1856 -> 1872)'),
    (0x54fba8, 0x00643225, 0x00006425, 'result item rows: count format "%2d" -> "%d" (only user: 0x20b158)'),
]


def apply_layout(d):
    for va, old, new, why in LAYOUT:
        o = va - E.DELTA
        cur = struct.unpack_from('<I', d, o)[0]
        assert cur in (old, new), (hex(va), hex(cur))
        struct.pack_into('<I', d, o, new)


def compact_affinity(s):
    # 'Rpl: Light/Dark • Drn: Curse/Mind' -> 'Rpl:Light/Dark Drn:Curse/Mind' (PS2 stats-page style, one row)
    s = s.replace('\u00a0', '').replace('\u202f', '')
    s = re.sub(r'\s*\u2022\s*', ' ', s)
    return re.sub(r'\s*:\s*', ':', s).strip()


def encode(s, lang, limit=None):
    """PS2 bytes: accents via the extended font; condensed glyphs when wider than `limit` (font units)"""
    t = H.to_ascii(M.strip_hd(s))
    if limit is None or not C.MAP:
        return C.to_bytes(t) if C.MAP else t.encode('ascii')
    return C.fit_px(t, limit)[0]


def reflow(text, n, budget):
    """plain-text lines (at most n if it can) for a row drawn as n separate line strings; encode() condenses"""
    words = text.split()
    for lv in ['n'] + [k for k in ('c1', 'c2') if C.MAP and k in C.MAP]:
        ls = XC._fill(words, budget, lv)
        if len(ls) <= n:
            return ls
    return ls[:n - 1] + [' '.join(ls[n - 1:])]


DATA_LO, DATA_HI = 0x1f6680, 0x452b55          # .data .. .sdata file offsets
SDK = re.compile(rb'^(sce|Lib|lib|SIF|Sif|IOP|iop|_|cdvd|Cd|mc|Mc|pad|Pad)')


def debug_string_pool(d, min_run=256):
    """Runs of adjacent debug printf strings (ASCII, ending in a newline), game-side only. -> {va: len}"""
    runs, cur = [], None
    for m in re.finditer(rb'[^\x00]+', d[DATA_LO:DATA_HI]):
        s = m.group(0)
        a = DATA_LO + m.start()
        dbg = (len(s) >= 6 and s.endswith(b'\n') and not SDK.match(s)
               and all(c in (9, 10) or 32 <= c < 127 for c in s))
        if not dbg:
            cur = None
            continue
        if cur and a - cur[1] <= 9:
            cur[1] = a + len(s) + 1
        else:
            cur = [a, a + len(s) + 1]
            runs.append(cur)
    runs = [(a + E.DELTA, b - a) for a, b in runs if b - a >= min_run]
    # drop runs that any aligned data word points into (tables of names, not printf formats)
    bad = set()
    for i in range(0, len(d) - 3, 4):
        v = struct.unpack_from('<I', d, i)[0]
        for va, n in runs:
            if va <= v < va + n:
                bad.add(va)
    return {va: n for va, n in runs if va not in bad}


def main():
    lang = sys.argv[1]
    d = bytearray(E.load())
    T = json.load(open(os.path.join(E.WORK, 'elf_tables.json')))
    data = LT.hd_text(lang)
    slots_all = {t['ptr_off'] + 4 * k for t in T for k in range(t['count'])}
    # external references to string VAs
    ext = set()
    for i in range(0, len(d) - 3, 4):
        if i not in slots_all:
            ext.add(struct.unpack_from('<I', d, i)[0])

    codes, notes = XC.plan(bytes(d), lang)      # code-addressed strings (save/load screens)
    for n in notes:
        print('elfcode:', *n)

    def table_key(t):
        if 'key' in t:
            return t['key']                     # manual entries measured against another table's column
        return t['asset'].split(':')[1].rsplit('_', 1)[0]

    # column width per table: the widest original (English) string of that table
    limits = collections.defaultdict(int)
    for t in T:
        for k in range(t['count']):
            s = E.cstr(d, struct.unpack_from('<I', d, t['ptr_off'] + 4 * k)[0] - E.DELTA) or b''
            if s and not any(c >= 0x80 for c in s):
                limits[table_key(t)] = max(limits[table_key(t)], C.px(s.decode('latin1')) if C.MAP else 0)
    for k, v in MEASURED_LIMITS.items():
        limits[k] = max(limits[k], v)
    squeezed = collections.Counter()
    # pass 1: classify every slot
    shared_ph = None
    pool = {}                       # va -> bytes freed
    per_table = collections.defaultdict(list)
    for t in T:
        a = t['asset'].replace('_en:', f'_{lang}:').replace('_EN', f'_{lang.upper()}')
        rows = [r[1] for r in data[a]['rows']]
        for k in range(t['count']):
            off = t['ptr_off'] + 4 * k
            va = struct.unpack_from('<I', d, off)[0]
            old = E.cstr(d, va - E.DELTA) or b''
            if va in ext:
                continue
            if old and SKIP_OLD.fullmatch(old):
                if shared_ph is None:
                    shared_ph = va                      # keep this one, point the others at it
                elif va != shared_ph:
                    struct.pack_into('<I', d, off, shared_ph)
                    pool[va] = len(old) + 1
                continue
            r = t['row0'] + k
            h = rows[r] if 0 <= r < len(rows) else None
            if h is not None and 'nlines' in t:              # row reflowed into a fixed number of line pointers
                ls = reflow(' '.join(M.strip_hd(x).strip() for x in h.split('\n')), t['nlines'],
                            limits[table_key(t)])
                h = ls[t['line']] if t['line'] < len(ls) else ' '   # spare pointer: blank, not the English line
            elif h is not None and 'line' in t:              # one line of the row per pointer (title menu help)
                ls = h.split('\n')                           # before strip_hd, which joins the lines
                if len(ls) == 1:                             # one-line row (de/fr/it): wrap it over both pointers
                    ls = reflow(M.strip_hd(h).strip(), 2, limits[table_key(t)])   # if it is too wide for one
                # a row with fewer lines (de 'Starte das Spiel von vorne.'): the spare pointer gets a blank, not the
                # English line it had ('from the beginning.')
                h = M.strip_hd(ls[t['line']]).strip() if t['line'] < len(ls) else ' '
            spare = h == ' ' and 'line' in t
            if h is None or not old or any(c >= 0x80 for c in old) or (H.is_placeholder(h, lang) and not spare) \
                    or h in ('Reserve', 'Dummy'):
                continue
            if table_key(t) == 'AISYO':
                h = compact_affinity(h)
            if old.isupper() and any(65 <= c <= 90 for c in old):
                h = M.strip_hd(h).upper()           # PS2 shows this label in capitals (BUY, SELL, ...)
            new = encode(h, lang, limits[table_key(t)] or None)
            if C.MAP and len(new) > len(encode(h, lang)):
                squeezed[table_key(t)] += 1
            # whole-table repack: unchanged strings move too, so the freed space stays contiguous
            per_table[table_key(t)].append((off, va, len(old) + 1, new))
    # pass 2: every table is rewritten; strings that do not fit the freed space go to the extra segment
    plan = []
    for tname in PRIORITY + sorted(set(per_table) - set(PRIORITY)):
        plan += per_table[tname]
        print(f'{tname:10s} {len(per_table[tname]):4d} changed entries')
    base_pool = {va: n for va, n in pool.items() if va not in {x[1] for x in plan}}   # placeholder bytes
    dbg = debug_string_pool(d)
    print(f'debug-string space: {len(dbg)} runs, {sum(dbg.values())} bytes')
    base_pool.update(dbg)
    dropped = 0
    planned = {x[0] for x in plan}
    still = {struct.unpack_from('<I', d, t['ptr_off'] + 4 * k)[0]
             for t in T for k in range(t['count']) if t['ptr_off'] + 4 * k not in planned}
    pool = dict(base_pool); pool.update({va: n for _, va, n, _ in plan})
    pool = {va: n for va, n in pool.items() if va not in still}
    pool.update({va: n for m in codes for (va, n), f in zip(m.olds, m.free) if f})
    chunks = []
    for a, b in sorted((va, va + n) for va, n in pool.items()):
        if chunks and a <= chunks[-1][1]:
            chunks[-1][1] = max(chunks[-1][1], b)
        else:
            chunks.append([a, b])
    free = [list(c) for c in chunks]
    where, ext, cwhere = {}, [], {}
    # code-addressed lines whose lui is shared must stay in their 64 KB window: placed first
    pinned = {(ln, nh) for m in codes for ln, nh in zip(m.lines, m.need_hi) if nh is not None}
    for st, nh in sorted(pinned, key=lambda x: -len(x[0])):
        n = len(st) + 1
        for c in sorted(free, key=lambda c: c[1] - c[0]):
            a = (c[0] + 3) & ~3
            if c[1] - a >= n and XC.hi_of(a) == nh:
                cwhere[(st, nh)] = a; c[0] = a + n
                break
        else:
            raise SystemExit(f'no room for {st!r} near {nh:#x}0000')
    code_lines = {ln for m in codes for ln, nh in zip(m.lines, m.need_hi) if nh is None}
    for st in sorted({x[3] for x in plan} | code_lines, key=lambda b: (-len(b), b)):   # longest first; ties by bytes (reproducible)
        n = len(st) + 1
        al = 4 if st in code_lines else 1                          # code strings keep word alignment
        for c in sorted(free, key=lambda c: c[1] - c[0]):        # best fit
            a = (c[0] + al - 1) & ~(al - 1)
            if c[1] - a >= n:
                where[st] = a; c[0] = a + n
                break
        else:
            ext.append(st)
    for a, b in chunks:
        d[a - E.DELTA:b - E.DELTA] = b'\0' * (b - a)
    for st, va in list(where.items()) + [(k[0], v) for k, v in cwhere.items()]:
        d[va - E.DELTA:va - E.DELTA + len(st)] = st
    if ext:
        blob, pos = bytearray(), {}
        for st in ext:
            blob += b'\0' * ((-len(blob)) % 4)
            pos[st] = len(blob); blob += st + b'\0'
        d2, va0 = X.append(d, bytes(blob), 4)
        d = bytearray(d2)
        for st in ext:
            where[st] = va0 + pos[st]
        print(f'{len(ext)} strings ({len(blob)} bytes) placed in the extra segment at {va0:#x}')
    for off, _, _, st in plan:
        struct.pack_into('<I', d, off, where[st])
    where_all = dict(where); where_all.update(cwhere)
    XC.patch(d, codes, where_all)
    print(f'{len(codes)} code-addressed messages repointed ({sum(len(s) for m in codes for s in m.sites)} instruction pairs)')
    need = set(where)
    if dropped:
        print(f'{dropped} entries kept their PS2 text (did not fit)')
    if squeezed:
        print('condensed to fit their column:', dict(squeezed))
    apply_layout(d)
    out = os.path.join(E.WORK, 'out', lang, 'SLUS_209.11')
    os.makedirs(os.path.dirname(out), exist_ok=True)
    open(out, 'wb').write(bytes(d))
    used = sum(len(x) + 1 for x in need)
    print(f'{len(plan)} pointers rewritten, {len(need)} unique strings, {used} bytes ({sum(pool.values())} reused in place) -> {out}')


if __name__ == '__main__':
    main()
