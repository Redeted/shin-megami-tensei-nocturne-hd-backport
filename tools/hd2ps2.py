"""Rewrite PS2 decompiled message scripts with Steam HD text.

usage: hd2ps2.py LANG [--only REL_SUBSTR] [--no-compile]
  reads  work/ps2/src/**.msg (+ .flow), work/steam/text_<LANG>.json
  writes work/out/<LANG>/src/**.msg and compiled work/out/<LANG>/dds3/<same path as on disc>
"""
import os, re, sys, struct, shutil, subprocess, unicodedata, collections, json, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M
import charmap as C
import langtext as LT

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, '..', 'work')
ASC = os.path.join(WORK, 'tools', 'AtlusScriptTools-win-x64', 'AtlusScriptCompiler.exe')
SRC = os.path.join(WORK, 'ps2', 'src')

MAX_W = 240          # px (per file: DISC_WRAP), calibrated on PS2 line breaks (p99.9 = 246 with this metric)
MAX_LINES = 3
SPACE_W = 5
VAR_W = 80           # <V n> item/demon names etc.
NAME_W = 64          # player / character names
CONTENT_FUNCS = {2, 3, 10, 11, 12, 13}   # inline content; everything else at page edges is control

FUNC = re.compile(r'\[f (\d+) (\d+)((?: \d+)*)\]')
TAG = re.compile(r'<([A-Z_]+?)\s*(\d*)>')
TAG_TO_FUNC = {'COLOR': 2, 'V': 3, 'NAME': 10, 'NAME1N': 11, 'NAME2N': 12, 'CNAME': 13}

ASCII_FIX = {'‘': "'", '’': "'", '“': '"', '”': '"', '„': '"', '—': '--',
             '–': '-', '…': '...', '×': 'x', '•': '*', '™': '', '®': '',
             '　': ' ', '♪': '~', 'ー': '-', '□': '[]', '△': '/\\', '○': 'O',
             '¿': '', '¡': '', 'œ': 'oe', 'Œ': 'OE', 'ß': 'ss', 'ª': 'a', 'º': 'o'}


def load_cuts():
    d = open(os.path.join(WORK, 'ps2', 'font0.fnt'), 'rb').read()
    sz = struct.unpack_from('<I', d, 0x64)[0]
    w = d[0x68:0x68 + sz]
    return {chr(32 + i): w[2 * i + 1] - ((w[2 * i] ^ 0x80) - 0x80) + 1 for i in range(95)}


CUTS = load_cuts()


def to_ascii(s):
    out = []
    for ch in s:
        if ord(ch) < 127:
            out.append(ch)
        elif ch in '\u00a0\u202f':
            out.append(C.NB)                # non-breaking space: one with the word, drawn as a space
        elif C.supported(ch):
            out.append(ch)                  # the extended font has it (accents, ¿ ¡ « »)
        elif ch in ASCII_FIX:
            out.append(ASCII_FIX[ch])
        else:
            n = unicodedata.normalize('NFKD', ch)
            n = ''.join(c for c in n if ord(c) < 127)
            out.append(n if n else '?')
    return ''.join(out)


def tokens(hd):
    """HD string -> list of ('w', word) / ('f', funcstr, width) / ('sp',) / ('br',)"""
    hd = to_ascii(hd).replace('\r', '')
    hd = re.sub(r'<material="MsgFont(\d+)">', r'<COLOR \1>', hd, flags=re.I)   # help text colours
    toks = []
    pos = 0
    for m in re.finditer(r'<([A-Za-z_0-9]+?)\s*(\d*)>|\n| +|[^<\n ]+|<', hd):
        t = m.group(0)
        if m.group(1) is not None:
            name, num = m.group(1).upper(), m.group(2)
            if name in TAG_TO_FUNC:
                n = int(num or 0)
                fs = f'[f 0 {TAG_TO_FUNC[name]} {65024 + n}]'
                w = 0 if name == 'COLOR' else (VAR_W if name == 'V' else NAME_W)
                toks.append(('f', fs, w))
            # unknown tags (AF_DEL, WAIT, ...) dropped
        elif t == '\n':
            toks.append(('br',))
        elif t.strip() == '':
            toks.append(('sp',))
        else:
            toks.append(('w', t.replace('[', '(').replace(']', ')')))
    return toks


def word_w(s):
    return sum(C.ch_width(c) if C.MAP else CUTS.get(c, 12) for c in s)


def wrap(hd):
    """-> list of lines (each a string in PS2 msg syntax)"""
    lines, cur, cur_w, pending_sp = [], '', 0, False
    # merge words and adjacent funcs into unbreakable units
    units, buf, buf_w = [], '', 0
    for t in tokens(hd):
        if t[0] in ('sp', 'br'):
            if buf:
                units.append((buf, buf_w)); buf, buf_w = '', 0
            units.append((t[0], 0))
        elif t[0] == 'f':
            buf += t[1]; buf_w += t[2]
        else:
            buf += t[1]; buf_w += word_w(t[1])
    if buf:
        units.append((buf, buf_w))
    for u, w in units:
        if u == 'br':
            lines.append(cur); cur, cur_w, pending_sp = '', 0, False
        elif u == 'sp':
            pending_sp = bool(cur)
        else:
            add = (SPACE_W if pending_sp else 0) + w
            if cur and cur_w + add > MAX_W:
                lines.append(cur); cur, cur_w = u, w
            else:
                cur += (' ' if pending_sp else '') + u; cur_w += add
            pending_sp = False
    if cur:
        lines.append(cur)
    return lines or ['']


HELP_BOX = None      # (px, lines): fixed help box for the current dialog; lines measured with charmap.px
HELP_FOR = None      # dialog name -> HELP_BOX value (elfbmd sets it per BMD)
# disc files shown in one fixed box (one page; the screen never pages): (px, lines) from the PS2 English
# Compendium profile: 1 page of up to 10 lines, <= 210 px for 99 % of lines (max 223)
DISC_HELP_BOXES = {'facility/msg/combine/collect.bmd.msg': (210, 10)}
HELP_LOG = []        # (text, level, n lines) per help entry, for the build report
# disc files whose box is wider than the dialog box (px for wrap()). Battle result box: text from window x ~92,
# box to ~600 (611 px window); PS2 English lines reach ~295 px. 240 broke '¡Su Mag ha aumentado un / 1!'.
DISC_WRAP = {'result2/mes_data.bmd.msg': 360}


def _help_units(hd):
    """HD text -> words, each a list of ('t', text) / ('f', funcstr, w) parts; line breaks become spaces"""
    units, cur = [], []
    for t in tokens(hd):
        if t[0] in ('sp', 'br'):
            if cur:
                units.append(cur); cur = []
            if t[0] == 'br':
                units.append('br')
        elif t[0] == 'f':
            cur.append(('f', t[1], t[2]))
        else:
            cur.append(('t', t[1]))
    if cur:
        units.append(cur)
    return units


def _unit_px(u, lv):
    return sum(C.px(p[1], lv) if p[0] == 't' else p[2] for p in u)


def _unit_msg(u, lv):
    if lv == 'n':
        return ''.join(p[1] for p in u)
    out = []
    for p in u:
        if p[0] == 'f':
            out.append(p[1])
        else:
            b = C.to_bytes(p[1], lv)
            out += [f'[x 0x{x:02X} 0x{y:02X}]' for x, y in zip(b[::2], b[1::2])]
    return ''.join(out)


def _help_flow(units, lv, lim, keep_breaks):
    """greedy fill -> (lines as unit lists, every line within lim)"""
    lines, cur, w, ok = [], [], 0.0, True
    for u in units:
        if u == 'br':
            if keep_breaks and cur:
                lines.append(cur); cur, w = [], 0.0
            continue
        uw = _unit_px(u, lv)
        ok &= uw <= lim
        add = uw + (C.PX_SPACE if cur else 0)
        if cur and w + add > lim:
            lines.append(cur); cur, w = [u], uw
            ok &= not keep_breaks                # keeping HD breaks only if each HD line fits whole
        else:
            cur.append(u); w += add
    if cur:
        lines.append(cur)
    return lines, ok


def help_lines(hd):
    """Fit one help entry into HELP_BOX: HD's own breaks, then free reflow, at normal width; then the same
    with 80 % glyphs, then 65 %. -> list of lines in msg syntax"""
    lim, nmax, wide = (HELP_BOX + (None,))[:3]          # wide: last-resort width (65 % glyphs only)
    units = _help_units(hd)
    tries = [('n', True, lim), ('n', False, lim), ('c1', True, lim), ('c1', False, lim), ('c2', False, lim)]
    for lv, keep, w in tries + ([('c2w', False, wide)] if wide else []):
        ls, ok = _help_flow(units, lv[:2], w, keep)
        if ok and len(ls) <= nmax:
            break
    else:
        lv = 'c2!'                              # does not fit: 65 % glyphs, extra lines (reported)
        ls = _help_flow(units, 'c2', lim, False)[0]
    HELP_LOG.append((hd, lv, len(ls)))
    lv = lv.rstrip('!')[:2]
    sp = ' ' if lv == 'n' else _unit_msg([('t', ' ')], lv)
    return [sp.join(_unit_msg(u, lv) for u in l) for l in ls]


def split_edges(page):
    """PS2 page -> (control prefix, body, suffix)"""
    pre, i = '', 0
    while True:
        m = FUNC.match(page, i)
        if not m or (int(m.group(1)) == 0 and int(m.group(2)) in CONTENT_FUNCS):
            break
        pre += m.group(0); i = m.end()
    rest = page[i:]
    m = re.search(r'((?:\[n\])?(?:\[f (?:\d+) (?:\d+)(?: \d+)*\])*)$', rest)
    suf = m.group(1)
    # don't eat content funcs at the end of the body
    while True:
        fm = list(FUNC.finditer(suf))
        if fm and int(fm[0].group(1)) == 0 and int(fm[0].group(2)) in CONTENT_FUNCS and not suf.startswith('[n]'):
            suf = suf[fm[0].end() - fm[0].start():] if suf.startswith(fm[0].group(0)) else suf
            break
        break
    return pre, rest[:len(rest) - len(suf)], suf


def strip_box(pre):
    return re.sub(r'\[f 0 7 \d+\]', '', pre)


# sentence end: . ! ? (or ...) + closing quotes/brackets + tags, then spaces, then not a lowercase letter
_SENT = re.compile(r'(?<=[.!?…])((?:["\'»”’)]|<[^>]*>)*) +(?![a-zà-ÿ])')
_CLAUSE_END = re.compile(r'[,;:—-](?:["\'»)]|\[f [^\]]*\])*$')
_STOP_END = re.compile(r'[.!?](?:["\'»)]|\[f [^\]]*\])*$')
PAGE_LOG = collections.Counter()


def _line_pages(lines, npages):
    """split wrapped lines into npages pages of <= MAX_LINES; breaks after a sentence end, else after a
    clause end, else balanced. -> list of line lists"""
    n = len(lines)
    def score(i):           # break after line i-1
        l = re.sub(r'\[f 0 (?!2 )[^\]]*\]', '', lines[i - 1]).rstrip()
        return 2 if _STOP_END.search(l) else 1 if _CLAUSE_END.search(l) else 0
    best = {}
    def go(i, k):           # pages for lines[i:] in k pages -> (score, -imbalance, breaks)
        if (i, k) in best:
            return best[(i, k)]
        if k == 1:
            r = (0, -(n - i) ** 2, []) if 0 < n - i <= MAX_LINES else None
        else:
            r = None
            for sz in range(1, MAX_LINES + 1):
                j = i + sz
                if j >= n:
                    break
                sub = go(j, k - 1)
                if sub is None:
                    continue
                c = (sub[0] + score(j), sub[1] - sz * sz, [j] + sub[2])
                if r is None or c[:2] > r[:2]:
                    r = c
        best[(i, k)] = r
        return r
    brk = go(0, npages)[2]
    cuts = [0] + brk + [n]
    return [lines[a:b] for a, b in zip(cuts, cuts[1:])]


def paginate(hd, lines):
    """overflowing HD page -> list of pages (line lists). Pages end at sentence ends when that costs no extra
    page (each page rewrapped from its own sentences); otherwise lines are split, preferring sentence/clause ends."""
    npages = -(-len(lines) // MAX_LINES)
    if npages <= 1:
        return [lines]
    text = str(hd)
    if '\n' in text:
        PAGE_LOG['lines'] += 1
        return _line_pages(lines, npages)
    parts, pos = [], 0
    for m in _SENT.finditer(text):
        parts.append(text[pos:m.start()] + m.group(1)); pos = m.end()
    parts.append(text[pos:])
    m = len(parts)
    memo = {}
    def go(i):              # sentences[i:] -> (pages, sum sq lines, page list) or None
        if i == m:
            return (0, 0, [])
        if i in memo:
            return memo[i]
        r = None
        for j in range(i + 1, m + 1):
            ls = wrap(' '.join(parts[i:j]))
            if len(ls) > MAX_LINES:
                if j == i + 1:          # one sentence alone overflows: its own pages
                    pp = _line_pages(ls, -(-len(ls) // MAX_LINES))
                    sub = go(j)
                    if sub:
                        c = (sub[0] + len(pp), sub[1] + sum(len(p) ** 2 for p in pp) + 100, pp + sub[2])
                        r = c if r is None or c[:2] < r[:2] else r
                break
            sub = go(j)
            if sub:
                c = (sub[0] + 1, sub[1] + len(ls) ** 2, [ls] + sub[2])
                r = c if r is None or c[:2] < r[:2] else r
        memo[i] = r
        return r
    res = go(0)
    if res and res[0] <= npages:
        PAGE_LOG['sentence'] += 1
        return res[2]
    PAGE_LOG['lines'] += 1
    return _line_pages(lines, npages)


def keep_pages(ps2_pages, hd_pages):
    """--keep-text (English with the original PS2 script): the PS2 pages stay as they are; a page gets the voice
    code of the HD page it matches (same page count: in order; otherwise the most similar later page)."""
    import tables as TB
    out = list(ps2_pages)
    if not VOICE_ON:
        return out
    ps = [TB.norm(M.strip_ps2(p)) for p in ps2_pages]
    used, nxt = set(), 0
    for j, h in enumerate(hd_pages):
        if is_placeholder(h, 'en'):
            continue
        if len(ps2_pages) == len(hd_pages):
            i = j
        else:
            hn = TB.norm(M.strip_hd(h))
            sc = [(TB.sim(ps[i], hn), i) for i in range(nxt, len(ps)) if i not in used]
            if not sc or max(sc)[0] < 0.3:
                continue
            i = max(sc)[1]
        if i in used:
            continue
        vcode = voice_code(h)
        if not vcode:
            continue
        pre, body, suf = split_edges(out[i])
        if VOICE_NOW:
            vcode = vcode.replace('[f 0 25 ', '[f 0 27 ')
        elif '[f 0 4]' not in suf:
            vcode = vcode.replace('[f 0 25 ', '[f 0 26 ')
        out[i] = pre + vcode + body + suf
        used.add(i); nxt = i + 1
        KEEP_HITS[0] += 1
    return out


def build_msg_pages(ps2_pages, hd_pages):
    """One [msg] dialog: HD pages rewrapped, PS2 page controls kept."""
    if KEEP_TEXT:
        return keep_pages(ps2_pages, hd_pages)
    edges = [split_edges(p) for p in ps2_pages] or [('[f 0 8 65278]', '', '[n][f 0 4]')]
    out = []
    for j, hd in enumerate(hd_pages):
        if j < len(edges):
            pre, _, suf = edges[j]
        else:
            pre, _, suf = edges[-1]
            if len(edges) == 1:
                pre = strip_box(pre)
        lines = help_lines(hd) if HELP_BOX else wrap(hd)
        # HD battle messages read '<COLOR 4>\n¡Text!' (HD's box is taller): a leading line holding only
        # control funcs would print as a blank line on PS2. Fold it into the next one, unless the PS2
        # original itself starts with a blank line.
        ps2_body = edges[min(j, len(edges) - 1)][1]
        if not re.match(r'(?:\[f [^\]]*\])*\[n\]', ps2_body):
            while len(lines) > 1 and not re.sub(r'\[f [^\]]*\]', '', lines[0]):
                lines[1] = lines[0] + lines[1]
                del lines[0]
        # a help box is one page by definition; overflow: pages end at sentence ends where possible
        pages = [lines] if HELP_BOX else paginate(hd, lines)
        vcode = voice_code(hd)
        if vcode and VOICE_NOW:
            vcode = vcode.replace('[f 0 25 ', '[f 0 27 ')       # battle: started at once by hook A (voicehook)
        elif vcode and '[f 0 4]' not in suf:
            # the page closes by itself (the script moves on after a WAIT): [f 0 26 N] = clip is never cut
            vcode = vcode.replace('[f 0 25 ', '[f 0 26 ')
        for k, chunk in enumerate(pages):
            p = pre + vcode if k == 0 else strip_box(pre)
            body = '[n]'.join(chunk)
            out.append(C.msg(p + body + suf))
    return out


# voice codes (--voice-codes): a page made from a voiced HD page starts with [f 0 25 N] (voicehook.py plays the clip)
VOICE_IDS = None            # {clip base name: N}, from voicepack.py ids
VOICE_ON = False            # per file: off for events whose voices are baked into a movie (voice.MOVIE_EVENTS)
VOICE_USED = set()
VOICE_NOW = False           # elfbmd: battle AI messages get [f 0 27 N] (no script runs in battle to start the clip)
MOVIE_VOICED = (727,)
KEEP_TEXT = False           # --keep-text: original PS2 script, voice codes only (English)
KEEP_HITS = [0]       # = voice.MOVIE_EVENTS without MOVIE_LINES: their lines are mixed into the movie audio instead


_OVW = None


def overwrite():
    """HD's OverwriteTable (voicepack.py overwrite: {text bundle|ROW: clip}) -> ({'ASSETBASE|ROW': clip},
    {ROW: clip}). The row-only map keeps a row only if every HD table holding it gets the same clip (MES_DATA_L0000
    is the Cathedral's line in e800 and the level-up message in common: only the full key voices it)."""
    global _OVW
    if _OVW is None:
        p = os.path.join(WORK, 'voice', 'overwrite.json')
        raw = json.load(open(p)) if os.path.exists(p) else {}
        en = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
        holders = collections.defaultdict(set)              # ROW -> {(bundle, ASSETBASE)}
        for k, v in en.items():
            bun, asset = k.split(':')
            bun = re.sub(r'm?_en$', '', bun)
            for r in v['rows']:
                holders[r[0].upper()].add((bun, asset.rsplit('_', 1)[0]))
        full = {}
        for key, clip in raw.items():
            bun, row = key.split('|')
            hs = [a for b, a in holders.get(row, ()) if b == bun] or [a for _, a in holders.get(row, ())]
            for a in hs:
                full[f'{a}|{row}'] = clip
        rowonly = {}
        for row, hs in holders.items():
            clips = {full.get(f'{a}|{row}') for _, a in hs}
            if len(clips) == 1 and None not in clips:
                rowonly[row] = clips.pop()
        _OVW = (full, rowonly)
    return _OVW


def voice_code(hd):
    if not VOICE_ON:
        return ''
    full, rowonly = overwrite()
    vid = None
    tkey = getattr(hd, 'tkey', None)                  # 'ASSETBASE|ROW' (table-mapped pages)
    if tkey and full.get(tkey.upper()) in VOICE_IDS:
        vid = full[tkey.upper()]
    for c in () if vid else (getattr(hd, 'vid', None), getattr(hd, 'vfall', None)):   # vfall: Maniax row without a Dante take
        if not c:
            continue
        ov = {} if tkey else rowonly                  # a table page with a full key is not matched by row alone
        for k in (ov.get(c.upper()), c.upper()):
            if k and k in VOICE_IDS:
                vid = k; break
        if vid:
            break
    if not vid:
        return ''
    VOICE_USED.add(vid.upper())
    import voicepack
    return f'[f 0 25 {voicepack.code_name(VOICE_IDS[vid.upper()])[1]}]'


def build_sel_pages(ps2_pages, hd_pages):
    if KEEP_TEXT:
        return list(ps2_pages)
    out = []
    for p, h in zip(ps2_pages, hd_pages):
        pre, _, suf = split_edges(p)
        body = ' '.join(wrap(h))
        out.append(C.msg(pre + body + suf))
    return out


def is_placeholder(s, lang):
    return s.startswith(lang + '_') or s.strip() == ''


_ROWS = {}


def lang_rows(lang):
    """'ASSETBASE|ROWID' -> text for one language"""
    if lang not in _ROWS:
        data = LT.hd_text(lang)
        _ROWS[lang] = {k.split(':')[1].rsplit('_', 1)[0] + '|' + r[0]: r[1] for k, v in data.items() for r in v['rows']}
    return _ROWS[lang]


_SPEAKERS = {}


def speaker_map(lang):
    """English speaker name -> its most common translation among identical HD rows (table-mapped files carry
    no speaker in their Steam rows; e.g. the Cathedral's 'Minister' is es 'Pastor' in e800 speaker rows)"""
    if lang not in _SPEAKERS:
        en = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
        tr = LT.hd_text(lang)
        votes = collections.defaultdict(collections.Counter)
        for k, v in en.items():
            k2 = k.replace('_en:', f'_{lang}:').replace('_EN', f'_{lang.upper()}')
            if k2 not in tr or len(tr[k2]['rows']) != len(v['rows']):
                continue
            for a, b in zip(v['rows'], tr[k2]['rows']):
                if 0 < len(a[1]) <= 24 and '\n' not in a[1] and b[1].strip():
                    votes[a[1].strip()][b[1].strip()] += 1
        _SPEAKERS[lang] = {e: c.most_common(1)[0][0] for e, c in votes.items()}
    return _SPEAKERS[lang]


TABLE_MAP = json.load(open(os.path.join(WORK, 'table_map.json'))) if os.path.exists(os.path.join(WORK, 'table_map.json')) else {}
# per-dialog overrides for dialogs no label or table matched (HD reworded or moved them): {rel: {dialog name:
# ['TABLEBASE|ROWID', ...]}}. Built from vetted text-similarity matches (2026-12-15: 74 dialogs in 16 files).
DIALOG_MAP = json.load(open(os.path.join(WORK, 'dialog_map.json'), encoding='utf-8')) if os.path.exists(os.path.join(WORK, 'dialog_map.json')) else {}


def apply_dialog_map(rel, dialogs, lang, stats):
    """fill dialogs listed in DIALOG_MAP that are still untouched; -> True if any changed"""
    want = DIALOG_MAP.get(rel)
    if not want:
        return False
    rows = lang_rows(lang)
    changed = False
    for d in dialogs:
        keys = want.get(d['name'])
        if not keys or d['kind'] != 'msg' or any('[x 0x8' in p for p in d['pages']):
            continue
        if 'new_pages' in d and d['new_pages'] != d['pages']:
            continue
        hd = [M.VPage(rows.get(k, ''), k.split('|', 1)[1]) for k in keys]
        if any(is_placeholder(h, lang) for h in hd):
            continue
        d['new_pages'] = build_msg_pages(d['pages'], hd)
        sp = d['speaker']
        if sp and '[' not in sp and sp in speaker_map(lang):
            d['new_speaker'] = C.msg(to_ascii(speaker_map(lang)[sp]))
        stats['dialog_map'] += 1
        changed = True
    return changed


PAGE_MAP = json.load(open(os.path.join(WORK, 'page_map.json'), encoding='utf-8')) \
    if os.path.exists(os.path.join(WORK, 'page_map.json')) else {}
_HAND = {}


def hand_map(lang):
    """work/hand/<lang>.json: {rel: {dialog: {page: text}}}, hand translations where HD has no counterpart"""
    if lang not in _HAND:
        p = os.path.join(WORK, 'hand', f'{lang}.json')
        _HAND[lang] = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else LT.get(lang, 'pages')
    return _HAND[lang]


def apply_page_map(rel, dialogs, lang, stats):
    """Last pass, page by page: pages still in the original English take the HD row PAGE_MAP names
    ('TABLE|ROW', or 'TABLE|ROW#k' = line k of the row), else the hand translation. No voice codes (plain
    str): these are side lines, and a row borrowed from another scene must not bring that scene's clip.
    The page index counts the dialog as built so far; a page whose text is no longer the original English is
    left alone (reported). -> True if any changed"""
    hd, hand = PAGE_MAP.get(rel, {}), hand_map(lang).get(rel, {})
    if not hd and not hand:
        return False
    rows = lang_rows(lang)
    orig = {}
    for d in dialogs:
        for p in d['pages']:
            orig[M.strip_ps2(p)] = True
    changed = False
    for d in dialogs:
        want = dict(hd.get(d['name'], {}))
        for k, t in hand.get(d['name'], {}).items():
            want.setdefault(k, ('hand', t))
        if not want:
            continue
        cur = list(d.get('new_pages', d['pages']))
        done = False
        for k, src in sorted(want.items(), key=lambda kv: -int(kv[0])):   # last first: a split page shifts only later ones
            i = int(k)
            if i >= len(cur) or M.strip_ps2(cur[i]) not in orig:
                stats['page_map_stale'] += 1
                print('  page_map: not original English, kept:', rel, d['name'], i)
                continue
            if isinstance(src, tuple):
                h = src[1]
            else:
                key, _, line = src.partition('#')
                h = rows.get(key)
                if h is None or is_placeholder(h, lang):
                    stats['page_map_missing'] += 1; continue
                if line:
                    h = h.split('\n')[int(line)]
                h = re.sub(r'^((?:<[^>]*>)*)\s+', r'\1', h)      # '<COLOR 0>\n\n¿Crees...' (Puzzle Boy)
            new = build_sel_pages([cur[i]], [h]) if d['kind'] == 'sel' else build_msg_pages([cur[i]], [h])
            cur[i:i + 1] = new
            stats['page_map_hand' if isinstance(src, tuple) else 'page_map_hd'] += 1
            done = changed = True
        if done:
            d['new_pages'] = cur
    return changed


def yes_no(idx, lang):
    b = M.lookup(idx, 'EXITWARP', ('common',))
    return b['pages'][1:3] if b and len(b['pages']) >= 3 else None


_EN_IDX = []
_OPTS = {}


def option_map(lang):
    """short English HD row text -> its most common translation ('Quit.' -> 'Salir'), for choice options that
    have no label of their own"""
    if lang not in _OPTS:
        en = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
        tr = LT.hd_text(lang)
        votes = collections.defaultdict(collections.Counter)
        for k, v in en.items():
            k2 = k.replace('_en:', f'_{lang}:').rsplit('_', 1)[0] + '_' + lang.upper()
            if k2 not in tr:
                continue
            for r, t in zip(v['rows'], tr[k2]['rows']):
                e, x = M.strip_hd(str(r[1])).strip(), M.strip_hd(str(t[1])).strip()
                if e and x and len(e) <= 20 and '\n' not in e and not is_placeholder(x, lang):
                    votes[M.strip_hd(e).lower()][x] += 1
        _OPTS[lang] = {e: c.most_common(1)[0][0] for e, c in votes.items()}
    return _OPTS[lang]


# choice options HD reworded (no HD row has the PS2 phrase): hand translations, HD's register (tu)
OPTION_EXTRA = {'es': {
    'i know.': 'Lo s\u00e9.', 'no comment.': 'Sin comentarios.', "what's a rinzo?": '\u00bfQu\u00e9 es un Rinzo?',
    "you're too whiny.": 'Te quejas demasiado.', 'maybe later.': 'Quiz\u00e1 m\u00e1s tarde.', 'i killed him.': 'Lo mat\u00e9.',
    'actually, yeah.': 'Pues s\u00ed, la verdad.', 'sure, go ahead.': 'Claro, adelante.', 'no, you may not.': 'No, no puedes.',
    # negotiation choices HD reworded or reordered (translated by the PS2 option's own meaning)
    "don't flatter yourself.": 'No te hagas ilusiones.',
    'no, you should bow down.': 'No, inclínate tú.',
    'hell, no!': '¡Ni de broma!',
    'no, only you think that way.': 'No, eso solo lo piensas tú.',
    'round and round, doe-see-doe!': '¡A dar vueltas y a bailar!',
    'uh, no.': 'Pues no.',
    'innocent!': '¡Inocente!',
    "you're right. they don't matter.": 'Tienes razón. No importan.',
    "no, i'm the designated driver.": 'No, me toca conducir.',
    'take it with you.': 'Llévatelo.',
    'take with you.': 'Llévatelo.',
    'huh? wha?': '¿Eh? ¿Qué?',
    'who cares?': '¿A quién le importa?',
    'yeah, "pwetty" wierd.': 'Sí, un "poquito" raro.',
    'it would end all fighting.': 'Se acabarían las peleas.',
    'people talk with their fists.': 'La gente habla con los puños.',
    'no, thinking is good.': 'No, pensar es bueno.',
    'we should care for others.': 'Deberíamos preocuparnos por los demás.',
    "i don't know.": 'No lo sé.',
    "that's what i always say.": 'Es lo que yo siempre digo.',
    'no, absolutely not.': 'No, en absoluto.',
    'absolutely not.': 'Ni hablar.',
    "no, you shouldn't.": 'No, no deberías.',
    "yes, they're evil.": 'Sí, son malvados.',
    "no, they're not evil.": 'No, no son malvados.',
    "they're not evil.": 'No son malvados.',
    "yes, it's okay.": 'Sí, está bien.',
    "no, it's wrong.": 'No, está mal.',
    "it's wrong.": 'Está mal.',
    'others are more important.': 'Los demás son más importantes.',
    "yeah, i'm hot-blooded!": '¡Sí, me hierve la sangre!',
    "no, i'm as cold as ice.": 'No, soy frío como el hielo.',
    "it's all their fault.": 'Es culpa suya.',
    "it's not their fault.": 'No es culpa suya.',
    'yeah, it has worth.': 'Claro que vale la pena.',
    'of course they do.': 'Claro que sí.',
    'yeah, of course!': '¡Pues claro!',
    "i'm out of practice.": 'Estoy desentrenado.',
    "i'm sure it's the right thing.": 'Estoy seguro de que es lo correcto.',
    'actually, i have no idea.': 'La verdad, no tengo ni idea.',
    "er, that's a minor detail.": 'Eh, eso es un detalle sin importancia.',
}}


def option_lookup(plain, lang):
    """one English choice option -> HD's translation of that exact phrase (punctuation kept from the PS2 text)"""
    opts = dict(option_map(lang), **LT.get(lang, 'options'), **OPTION_EXTRA.get(lang, {}))
    k = plain.lower()
    if k in opts:
        return opts[k]
    core = k.rstrip('.!?')
    if core in opts:
        return opts[core].rstrip('.!?') + plain[len(core):]
    for end in '.!?':
        if core + end in opts:
            return opts[core + end].rstrip('.!?') + plain[len(core):]
    return None


def sel_sweep(dialogs, lang, stats):
    """choice options still in PS2 English after every other pass (no label match, table rows reworded or
    reordered by HD): each option is translated by its own meaning from HD's phrase table (option_map) or
    OPTION_EXTRA, never by position (HD reorders some choices: the game picks the outcome by index). All the
    English options of a choice or none (never half English)."""
    changed = False
    for d in dialogs:
        if d['kind'] != 'sel':
            continue
        cur = d.get('new_pages', d['pages'])
        if len(cur) != len(d['pages']):
            continue
        new, hit, miss = [], False, False
        for p, c in zip(d['pages'], cur):
            plain = M.strip_ps2(p).strip()
            if c != p or '[x 0x8' in p or '[f 0 3' in p or not plain or re.fullmatch(r'[\d\W]*', plain):
                new.append(c); continue                     # already translated / built from codes / no words
            tr = option_lookup(plain, lang)
            if tr is None:
                new.append(c); miss = True
            else:
                new += build_sel_pages([p], [tr]); hit |= tr != plain
        if hit and not miss:
            d['new_pages'] = new
            stats['sel_sweep'] += 1
            changed = True
        elif hit:
            stats['sel_sweep_partial_kept'] += 1
            SEL_MISS.extend(M.strip_ps2(p).strip() for p, c in zip(d['pages'], cur)
                            if c == p and option_lookup(M.strip_ps2(p).strip(), lang) is None)
        elif miss:
            SEL_MISS.extend(M.strip_ps2(p).strip() for p, c in zip(d['pages'], cur) if c == p and M.strip_ps2(p).strip())
    return changed


SEL_MISS = []


_CORPUS = {}


def lang_corpus(lang):
    """all HD text of a language as one string (to tell names that stay the same from untranslated text)"""
    if lang not in _CORPUS:
        tr = LT.hd_text(lang)
        _CORPUS[lang] = '\n'.join(M.strip_hd(str(r[1])) for v in tr.values() for r in v['rows'])
    return _CORPUS[lang]


def partial_group(g, idx, stem, lang, stats):
    """A group that cannot be replaced page for page (options built from codes such as the elevator's
    '[V]F' floors, or HD without the options): replace what can be matched safely.
    - the leading msg dialogs, when HD's label has exactly their pages (HD dropped the options)
    - plain options equal to a short HD row ('Quit.') -> that row's most common translation
    -> True if anything changed"""
    if KEEP_TEXT:
        return False
    done = False
    c = M.lookup(idx, g[0]['name'], stem)
    lead = []
    for d in g:
        if d['kind'] != 'msg':
            break
        lead.append(d)
    lp = [p for d in lead for p in d['pages']]
    if c and lp and len(c['pages']) == len(lp) and not any('[x 0x8' in p for p in lp) \
            and not any(is_placeholder(h, lang) for h in c['pages']):
        k = 0
        for d in lead:
            d['new_pages'] = build_msg_pages(d['pages'], c['pages'][k:k + len(d['pages'])]); k += len(d['pages'])
        done = True
    opts = option_map(lang)
    for d in g:
        if d['kind'] != 'sel' or 'new_pages' in d:
            continue
        new, hit, miss = [], False, False
        for p in d['pages']:
            plain = M.strip_ps2(p).strip()
            if '[x 0x8' in p or '[f 0 3' in p:          # built from codes / variables (elevator floors): kept
                new.append(p)
            elif plain.lower() in opts:
                new += build_sel_pages([p], [opts[plain.lower()]]); hit = True
            elif plain.rstrip('.!?') and plain.rstrip('.!?') in lang_corpus(lang):   # same word (Yosuga)
                new.append(p)
            else:
                new.append(p); miss = True
        if hit and not miss:                            # never a half-translated choice
            d['new_pages'] = new; done = True
    if done:
        stats['partial'] += 1
    return done


def sel_offset(g, stem, n_hd, nsel):
    """Where a [msg, sel] group's options sit in the HD label's pages. HD often keeps the whole exchange under
    the question's label (JIHAN: 3 question pages, Yes/No, then the yes and no results), so the options are not
    always the last pages. Pick the offset whose HD English pages best match the PS2 options; fall back to the
    end when the English is not there or nothing matches clearly."""
    import tables as TB
    if not _EN_IDX:
        _EN_IDX.append(M.steam_index('en'))
    en = M.lookup(_EN_IDX[0], g[0]['name'], stem)
    end = n_hd - nsel
    if not en or len(en['pages']) != n_hd:
        return end
    opts = [TB.norm(M.strip_ps2(p)) for p in g[1]['pages']]
    score = lambda k: sum(TB.sim(o, TB.norm(M.strip_hd(en['pages'][k + i]))) for i, o in enumerate(opts)) / nsel
    best = max(range(1, end + 1), key=lambda k: (round(score(k), 3), k == end))
    return best if score(best) >= 0.6 and score(best) > score(end) else end


def convert_file(path, idx, lang, stats, rel=None):
    rel = rel or os.path.relpath(path, SRC).replace('\\', '/')
    global MAX_W
    MAX_W = DISC_WRAP.get(rel, 240)
    stem = M.scopes_for(rel)
    global VOICE_ON
    VOICE_ON = VOICE_IDS is not None and not any(f'/e{ev:03d}/' in '/' + rel for ev in MOVIE_VOICED)
    hits0 = KEEP_HITS[0]
    raw = open(path, encoding='utf-8-sig').read().split('\n')
    # split into blocks: (header_line or None, body_lines)
    blocks, cur = [], [None, []]
    for line in raw:
        if M.HDR.match(line.rstrip('\r')):
            blocks.append(cur); cur = [line.rstrip('\r'), []]
        else:
            cur[1].append(line)
    blocks.append(cur)
    dialogs = []
    for b in blocks[1:]:
        m = M.HDR.match(b[0])
        rest = m.group(3).strip()
        sm = re.match(r'^\[(.*)\]$', rest)
        pages = M.split_pages(''.join(l.rstrip('\r') for l in b[1]))
        dialogs.append(dict(block=b, kind=m.group(1), name=m.group(2), opts=rest,
                            speaker=sm.group(1) if (m.group(1) == 'msg' and sm) else None, pages=pages))
    changed = False
    if rel in TABLE_MAP:
        rows = lang_rows(lang)
        for di, d in enumerate(dialogs):
            global HELP_BOX
            HELP_BOX = HELP_FOR(d['name']) if HELP_FOR else DISC_HELP_BOXES.get(rel)
            newp = []
            for pi, p in enumerate(d['pages']):
                key = TABLE_MAP[rel]['map'].get(f'{di}:{pi}')
                key, _, line = (key or '').partition('#')     # 'row#k': line k of a row holding all options
                parts = [rows.get(k) for k in key.split('+')] if key else [None]
                h = None if None in parts else '\n'.join(x.rstrip('\n') for x in parts)   # 'A+B': HD split one page
                if h is not None and line:
                    ls = h.split('\n')
                    h = ls[int(line)] if int(line) < len(ls) else None
                if h is None or is_placeholder(h, lang) or '[x 0x8' in p:
                    newp.append(p); stats['table_kept'] += 1
                else:
                    if d['kind'] == 'msg' and '+' not in key and not line:
                        h = M.VPage(h, key.split('|', 1)[1])
                        h.tkey = key
                    newp += build_sel_pages([p], [h]) if d['kind'] == 'sel' else build_msg_pages([p], [h])
                    stats['table_replaced'] += 1; changed = True
            d['new_pages'] = newp
            sp = d['speaker']
            if sp and '[' not in sp and not sp.isdigit() and sp in speaker_map(lang):
                d['new_speaker'] = C.msg(to_ascii(speaker_map(lang)[sp]))
        dialogs_iter = []
    else:
        dialogs_iter = M.group_ps2(dialogs, idx, stem)
    for g in dialogs_iter:
        ps2_pages = [p for d in g for p in d['pages']]
        stats['groups'] += 1
        if any('[x 0x8' in p for p in ps2_pages) or any('[x 0x8' in (d['speaker'] or '') for d in g):
            stats['jp_leftover'] += 1
            changed |= partial_group(g, idx, stem, lang, stats); continue
        c = M.lookup(idx, g[0]['name'], stem)
        if not c and len(g) == 1 and g[0]['kind'] == 'sel' and g[0]['name'].upper() == 'YN_SEL':
            yn = yes_no(idx, lang)
            if yn and len(g[0]['pages']) == 2:
                g[0]['new_pages'] = build_sel_pages(g[0]['pages'], yn)
                stats['replaced'] += 1; changed = True
            continue
        if not c:
            stats['unmatched'] += 1; continue
        hd = c['pages']
        has_ph = any(is_placeholder(h, lang) for h in hd)
        if len(g) == 1 and g[0]['kind'] == 'msg':
            if has_ph and len(hd) != len(ps2_pages):
                hd = [h for h in hd if not is_placeholder(h, lang)]
                if not hd:
                    stats['kept_placeholder'] += 1; continue
                has_ph = False
            if has_ph:
                new_pages = []
                for p, h in zip(ps2_pages, hd):
                    new_pages += [p] if is_placeholder(h, lang) else build_msg_pages([p], [h])
            else:
                new_pages = build_msg_pages(ps2_pages, hd)
            g[0]['new_pages'] = new_pages
        else:
            kinds = [d['kind'] for d in g]
            if len(hd) != len(ps2_pages) and kinds[-1] == 'sel' and kinds.count('sel') == 1 and not has_ph:
                nsel = len(g[-1]['pages'])
                msg_ps2 = [p for d in g[:-1] for p in d['pages']]
                if len(g) == 2 and len(hd) == len(msg_ps2):              # Steam lacks the options
                    g[0]['new_pages'] = build_msg_pages(g[0]['pages'], hd)
                elif len(g) == 2 and len(hd) > nsel:                    # question re-paged; options inside
                    k = sel_offset(g, stem, len(hd), nsel)
                    g[0]['new_pages'] = build_msg_pages(g[0]['pages'], hd[:k])
                    g[1]['new_pages'] = build_sel_pages(g[1]['pages'], hd[k:k + nsel])
                else:
                    stats['kept_selmismatch'] += 1
                    changed |= partial_group(g, idx, stem, lang, stats); continue
                stats['sel_repaged'] += 1
                hd = None
            elif len(hd) != len(ps2_pages):
                stats['kept_selmismatch'] += 1
                changed |= partial_group(g, idx, stem, lang, stats); continue
            k = 0
            for d in (g if hd is not None else []):
                n = len(d['pages'])
                seg = hd[k:k + n]; k += n
                if any(is_placeholder(h, lang) for h in seg):
                    continue
                d['new_pages'] = build_msg_pages(d['pages'], seg) if d['kind'] == 'msg' else build_sel_pages(d['pages'], seg)
        sp = c['speaker']
        # a numeric PS2 speaker is a variable one (the game fills in e.g. Pixie's name); HD writes it '<V0>'
        if (g[0]['speaker'] and '[' not in g[0]['speaker'] and not g[0]['speaker'].isdigit()
                and sp and sp not in ('NULL',) and not re.fullmatch(r'<V\d+>', sp) and not is_placeholder(sp, lang)):
            g[0]['new_speaker'] = C.msg(to_ascii(sp).replace('[', '(').replace(']', ')'))
        stats['replaced'] += 1
        changed = True
    if KEEP_TEXT:                    # only the voice codes count as a change; speakers stay PS2
        for d in dialogs:
            d.pop('new_speaker', None)
        changed = KEEP_HITS[0] > hits0
        if not changed:
            return None
    else:
        changed |= apply_dialog_map(rel, dialogs, lang, stats)
        changed |= sel_sweep(dialogs, lang, stats)
        changed |= apply_page_map(rel, dialogs, lang, stats)
    # speaker labels HD translates, also on dialogs whose text stayed PS2 English (unmatched, JP-only in HD, ...)
    sm = {} if KEEP_TEXT else speaker_map(lang)
    sml = {k.lower(): v for k, v in sm.items()}
    for d in dialogs:
        sp = d['speaker']
        if d.get('new_speaker') or not sp or '[' in sp or sp.isdigit():
            continue
        tr = sm.get(sp) or sml.get(sp.lower())
        if tr and tr != sp:
            d['new_speaker'] = C.msg(to_ascii(tr).replace('[', '(').replace(']', ')'))
            stats['speaker_only'] += 1
            changed = True
    if not changed:
        return None
    out = blocks[0][1][:]
    out_lines = ['\n'.join(blocks[0][1])] if blocks[0][1] else []
    text = []
    if blocks[0][1]:
        text.append('\n'.join(blocks[0][1]))
    for d in dialogs:
        hdr = d['block'][0]
        if d.get('new_speaker'):
            hdr = f"[msg {d['name']} [{d['new_speaker']}]]"
        if 'new_pages' in d:
            text.append(hdr + '\n' + '\n'.join(p + '[e]' for p in d['new_pages']) + '\n')
        else:
            text.append(hdr + '\n' + '\n'.join(l.rstrip('\r') for l in d['block'][1]))
    return '\n'.join(text)


def compile_one(src_dir, rel, out_dds3):
    """rel = path of the disc file (e.g. fld/f/f001/f001.bf)"""
    ext = rel.rsplit('.', 1)[1].lower()
    dst = os.path.join(out_dds3, rel)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if ext == 'bf':
        inp = os.path.join(src_dir, rel + '.flow')
        args = [ASC, '-Compile', '-In', inp, '-Library', 'SMT3', '-OutFormat', 'V1', '-Out', dst]
    else:
        inp = os.path.join(src_dir, rel + '.msg')
        args = [ASC, '-Compile', '-In', inp, '-Library', 'SMT3', '-OutFormat', 'V1', '-Out', dst]
    r = subprocess.run(args, capture_output=True, cwd=os.path.dirname(inp))
    log = r.stdout.replace(b'\x00', b'').decode('utf-8', 'replace')
    return 'successfully' in log, log


def main():
    lang = sys.argv[1]
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    idx = M.steam_index(lang)
    global KEEP_TEXT
    KEEP_TEXT = '--keep-text' in sys.argv
    if '--voice-codes' in sys.argv:
        global VOICE_IDS
        import voicepack
        VOICE_IDS = voicepack.load_ids()
    out_src = os.path.join(WORK, 'out', lang, 'src')
    out_dds3 = os.path.join(WORK, 'out', lang, 'dds3')
    stats = collections.Counter()
    changed = []
    for dp, _, fs in os.walk(SRC):
        for f in fs:
            if not f.endswith('.msg'):
                continue
            path = os.path.join(dp, f)
            rel_msg = os.path.relpath(path, SRC).replace('\\', '/')
            if only and only not in rel_msg:
                continue
            new = convert_file(path, idx, lang, stats)
            if new is None:
                continue
            disc_rel = rel_msg[:-4]  # strip .msg
            dst_dir = os.path.join(out_src, os.path.dirname(disc_rel))
            os.makedirs(dst_dir, exist_ok=True)
            # copy the whole decompiled set for this file, then overwrite the .msg
            for side in os.listdir(dp):
                if side.startswith(os.path.basename(disc_rel)) and not side.endswith('.log'):
                    shutil.copy(os.path.join(dp, side), dst_dir)
            for attempt in range(20):           # Windows: the file just copied can still be locked (AV scan)
                try:
                    with open(os.path.join(out_src, rel_msg), 'w', encoding='utf-8') as w:
                        w.write(new)
                    break
                except PermissionError:
                    if attempt == 19:
                        raise
                    time.sleep(0.25)
            changed.append(disc_rel)
    print(lang, dict(stats), len(changed), 'files changed')
    print('overflow pages split:', dict(PAGE_LOG))
    if VOICE_IDS is not None:
        vu = os.path.join(WORK, 'out', lang, 'voice_used.txt')
        prev = set(open(vu).read().split()) if (only and os.path.exists(vu)) else set()
        open(vu, 'w').write('\n'.join(sorted(VOICE_USED | prev)) + '\n')
        print(len(VOICE_USED), 'voiced pages ->', vu)
    if '--no-compile' in sys.argv:
        return
    fails = []
    for rel in changed:
        ok, log = compile_one(out_src, rel, out_dds3)
        if not ok:
            fails.append(rel)
            errs = [l for l in log.splitlines() if 'Error' in l][:3]
            print('COMPILE FAIL', rel, errs)
    print(len(changed) - len(fails), 'compiled,', len(fails), 'failed')
    json.dump(changed, open(os.path.join(WORK, 'out', lang, 'changed.json'), 'w'))


if __name__ == '__main__':
    main()
