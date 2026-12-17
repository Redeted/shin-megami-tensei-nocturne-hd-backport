"""Message files (BMD, 'MSG1') embedded in SLUS_209.11: help text, negotiation, battle talk.

usage:
  elfbmd.py extract        carve + decompile -> work/ps2/elfbmd/<fileoff>.msg / .bmd
  elfbmd.py map            align pages with Steam tables (EN) -> work/table_map.json  (rel 'elf/<off>.bmd.msg')
  elfbmd.py build LANG     rewrite + compile -> work/out/<LANG>/elfbmd/<off>.bmd   (packing is done by elfpack.py)
"""
import os, sys, re, json, struct, glob, subprocess, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M, tables as TB, hd2ps2 as H

WORK = M.WORK
ELF = os.path.join(WORK, 'ps2', 'SLUS_209.11')
DIR = os.path.join(WORK, 'ps2', 'elfbmd')
ASC = H.ASC

# Steam assets per embedded BMD (file offset). Negotiation sets: 17 personalities x (FLOW, QUESTION, AISYO, INFO),
# in the order of the pointer table at va 0x4e3be8.
ASSETS = {
    '246160': ['common_en:CMPMESDATA_EN', 'common_en:CMPMESITEM_EN', 'common_en:CMPMESITSKERR_EN',
               'common_en:CMPMESSKILL_EN', 'common_en:CMPMESTOKUSYU_EN'],
    '2e9ca8': ['common_en:DATSKILLHELP_EN'],
    '2f49e0': ['common_en:DATITEMHELP_EN'],
    '2f8350': ['common_en:DATHEARTSHELP_EN'],
    '2f8fc8': ['battle_en:DATACTIONMISCHELP_EN'],
    '2f9228': ['battle_en:DATJYOKYOHELP_EN'],
    '3e4dd8': ['battle_en:INNEN_EN'],
    '3ec810': ['battle_en:BOSS_STOPMES_EN'],
    '3ef8b0': ['battle_en:NEGO_HELP_EN'],
    '3f00c8': ['battle_en:NEGO_HELP_UP_EN'],
    '423af0': ['battle_en:AI_MSG_EN', 'battle_en:AI_MSGD_EN'],      # alternatives: best alignment wins
    '429d68': ['common_en:DDS3CONFIGHELP_EN'],
}
PERSONALITIES = ['PUNK', 'BEAST', 'BOY', 'GIRL', 'LADY', 'OLDWOMAN', 'OLDMAN', 'WITCH', 'HEEHAW', 'LORD',
                 'GENTLE', 'MANEKATA', 'HEROINE', 'SAMURAI', 'THING', 'YOJU', 'DEVIL']
ALTERNATIVES = {'423af0'}


def carve(d):
    """-> [(file_off, size)] of every embedded BMD"""
    out = []
    for m in re.finditer(b'MSG1', d):
        o = m.start() - 8
        if d[o] == 7:
            out.append((o, struct.unpack_from('<I', d, o + 4)[0]))
    return out


def assets():
    a = dict(ASSETS)
    negs = sorted(f'{o:06x}' for o, _ in carve(open(ELF, 'rb').read()) if 0x2fc2f0 <= o <= 0x3e3710)
    assert len(negs) == 4 * len(PERSONALITIES), len(negs)
    for i, n in enumerate(negs):
        a[n] = [f"battle_en:{PERSONALITIES[i // 4]}_{['FLOW', 'QUESTION', 'AISYO', 'INFO'][i % 4]}_EN"]
    return a


def extract():
    d = open(ELF, 'rb').read()
    os.makedirs(DIR, exist_ok=True)
    for o, n in carve(d):
        b = os.path.join(DIR, f'{o:06x}.bmd')
        open(b, 'wb').write(d[o:o + n])
        subprocess.run([ASC, '-Decompile', '-Matching', '-In', b, '-Library', 'SMT3', '-Out', b[:-4] + '.msg'],
                       capture_output=True)
    print(len(carve(d)), 'embedded BMDs')


def do_map():
    data = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
    out = os.path.join(WORK, 'table_map.json')
    tm = json.load(open(out)) if os.path.exists(out) else {}
    for off, alist in sorted(assets().items()):
        dialogs = M.parse_msg(os.path.join(DIR, off + '.msg'))
        pages = [(di, pi, p) for di, d in enumerate(dialogs) for pi, p in enumerate(d['pages'])]
        ps = [TB.norm(M.strip_ps2(p)) for _, _, p in pages]
        cands = [[a] for a in alist] if off in ALTERNATIVES else [alist]
        best = None
        for c in cands:
            rows = [(TB.abase(a) + '|' + r[0], r[1]) for a in c for r in data[a]['rows']]
            hd = [TB.norm(M.strip_hd(r[1])) for r in rows]
            good = [(i, j) for i, j in TB.align(ps, hd) if TB.sim(ps[i], hd[j]) >= 0.45]
            if len(rows) == len(ps):
                # same shape: between two matches, pair equal numbers of pages and rows in order (texts HD
                # re-translated). This used to be a whole-file identity, but HD inserts and drops rows that cancel
                # out (LORD_FLOW / LADY_FLOW: 180 pages one row off, e.g. the 'Pay.' option showing the line before
                # it). Files of another shape get no gap filling: HD re-paged them (sampled: mostly wrong pairs)
                good = TB.fill_gaps(good, len(ps), rows)
            cov = len(good) / max(1, len(ps))
            if not best or cov > best[0]:
                best = (cov, c, good, rows)
        cov, c, good, rows = best
        tm[f'elf/{off}.bmd.msg'] = dict(asset='+'.join(c), map=TB.page_map(dialogs, pages, good, rows))
        print(f'{off} {"+".join(x.split(":")[1] for x in c)[:40]:40s} pages={len(ps):4d} rows={len(rows):4d} mapped={len(good):4d} ({cov:.0%})')
    json.dump(tm, open(out, 'w'), indent=1)


# Help boxes measured on screen (charmap.px, lines): the shop help panel shows ~180 px before the
# frame edge and 3 lines above "Own:" (PS2 English item help stays <= 171 px but for 3 lines).
# Key items (item_70 on) never show in shops; their camp box is wide, so they keep the default wrap.
# Skill help (camp Skills menu, bottom left; the party list covers it from ~200 px): PS2 English stays
# <= 178 px and 3 lines, so that is the box (it also serves battle and the Cathedral).
HELP_BOXES = {'2f49e0': lambda name: (172, 3) if int(name.rsplit('_', 1)[1], 16) < 0x70 else None,
              '2e9ca8': lambda name: (178, 3, 196)}   # 196: only if 178 fails even at 65 % (3 es entries)


def layout(src):
    """Box metrics from the PS2 original: (max line width px, max lines per page).
    Help tables (one page per entry) are never split into extra pages."""
    widths, single = [], True
    for d in M.parse_msg(src):
        single &= len(d['pages']) <= 1
        for p in d['pages']:
            for line in re.sub(r'\[e\]$', '', p).split('[n]'):
                t = re.sub(r'\[[^\]]*\]', '', line)
                if t.strip() and '[x 0x8' not in line:
                    widths.append(H.word_w(t))
    # help entries: HD text carries its own line breaks for the help box, only re-wrap overlong lines.
    # paged dialogue (negotiation, battle talk): one shared box, PS2 lines reach 217-229 px.
    return (240, 99) if single else (220, 3)


VOICED = {'423af0'}      # battle AI messages (AI_MSGD): the Shijima god's lines are voiced in HD (battle bundle)


def build(lang):
    H.TABLE_MAP.update(json.load(open(os.path.join(WORK, 'table_map.json'))))
    H.KEEP_TEXT = '--keep-text' in sys.argv          # English: original text, only the voiced battle lines change
    odir = os.path.join(WORK, 'out', lang, 'elfbmd')
    os.makedirs(odir, exist_ok=True)
    stats = collections.Counter()
    sizes = {}
    for off in sorted(assets()):
        src = os.path.join(DIR, off + '.msg')
        H.MAX_W, H.MAX_LINES = layout(src)
        H.HELP_FOR = HELP_BOXES.get(off)
        H.HELP_LOG.clear()
        voiced = off in VOICED
        if voiced:                                   # battle AI lines HD voices (AI_MSG_L0092-0106)
            import voicepack
            H.VOICE_IDS, H.VOICE_NOW = voicepack.load_ids(), True
        try:
            new = H.convert_file(src, None, lang, stats, rel=f'elf/{off}.bmd.msg')
        finally:
            H.VOICE_IDS, H.VOICE_NOW = None, False
        dst = os.path.join(odir, off + '.bmd')
        if new is None:
            continue
        msg = os.path.join(odir, off + '.msg')
        open(msg, 'w', encoding='utf-8').write(new)
        for _ in range(3):                       # the compiler fails now and then for no reason: retry
            if os.path.exists(dst):
                os.remove(dst)                    # never let elfpack pick up a stale BMD
            r = subprocess.run([ASC, '-Compile', '-In', msg, '-Library', 'SMT3', '-OutFormat', 'V1', '-Out', dst],
                               capture_output=True, cwd=odir)     # own folder: the compiler writes its log to cwd
            log = r.stdout.replace(b'\x00', b'').decode('utf-8', 'replace')
            if 'successfully' in log:
                break
        if 'successfully' not in log:
            print('COMPILE FAIL', off, [l for l in log.splitlines() if 'Error' in l][:3])
            continue
        if H.HELP_LOG:
            lv = collections.Counter(l for _, l, _ in H.HELP_LOG)
            print(f'  {off} help box: {dict(lv)}')
            for t, l, n in H.HELP_LOG:
                if l in ('c2!', 'c2w'):
                    print('    ' + ('DOES NOT FIT' if l == 'c2!' else 'wide box'), n, 'lines:', repr(t))
        sizes[off] = (os.path.getsize(os.path.join(DIR, off + '.bmd')), os.path.getsize(dst))
    if H.VOICE_USED:                                 # add to hd2ps2's list (voicepack build --used), run after it
        vu = os.path.join(WORK, 'out', lang, 'voice_used.txt')
        have = set(open(vu).read().split()) if os.path.exists(vu) else set()
        open(vu, 'w').write('\n'.join(sorted(have | H.VOICE_USED)) + '\n')
        print(f'  voiced battle lines: {len(H.VOICE_USED)} clips -> {vu}')
    old, nw = sum(a for a, _ in sizes.values()), sum(b for _, b in sizes.values())
    print(lang, dict(stats), f'{len(sizes)} BMDs, {old} -> {nw} bytes ({nw - old:+d})')


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'extract':
        extract()
    elif cmd == 'map':
        do_map()
    elif cmd == 'build':
        build(sys.argv[2])
