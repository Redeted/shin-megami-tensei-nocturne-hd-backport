"""Match PS2 decompiled message scripts (.msg) against Steam HD localize_text, report coverage.

PS2 side : [msg NAME [Speaker]] / [msg NAME] / [sel NAME ...] headers, pages terminated by [e].
Steam side: rows; a label row '<scope>_<NAME>_<NNN>' (value = speaker or NULL) followed by page rows
            '<ASSET>_L<NNNN>'. Steam folds a [sel NAME_SEL] (or any following dialog that has no label
            of its own) into the preceding label's pages.
"""
import json, os, re, sys, collections, difflib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, '..', 'work')

HDR = re.compile(r'^\[(msg|sel)\s+([^\s\]]+)(.*)\]\s*$')
LABEL = re.compile(r'^(.+?)_(.+)_(\d{3})$')
PAGE = re.compile(r'^(.+)_L(\d{4})$')


class VPage(str):
    """an HD page's text; .vid = its row id (E616_L0000), which is also the name of its voice clip.
    Maniax (Dante) tables e###m reuse the row ids of the Raidou version: their pages get .vid = id + 'M' (the
    Dante take, clip E728_L0005m) and .vfall = the plain id only when the row's English text (letters only) equals the Raidou table's
    (a line both versions share, e.g. the Lady in Black's); else None, so Dante never gets a Raidou voice."""
    def __new__(cls, s, vid, vfall=None):
        o = super().__new__(cls, s)
        o.vid = vid
        o.vfall = vfall
        return o


def parse_msg(path):
    """-> list of dialogs: dict(kind, name, speaker, pages=[raw page text])"""
    dialogs, cur, buf = [], None, []
    for line in open(path, encoding='utf-8-sig'):
        line = line.rstrip('\r\n')
        m = HDR.match(line)
        if m:
            if cur:
                cur['pages'] = split_pages(''.join(buf)); dialogs.append(cur)
            rest = m.group(3).strip()
            sp = None
            sm = re.match(r'^\[(.*)\]$', rest)
            if m.group(1) == 'msg' and sm:
                sp = sm.group(1)
            cur, buf = dict(kind=m.group(1), name=m.group(2), speaker=sp, opts=rest), []
        elif cur is not None:
            buf.append(line)
    if cur:
        cur['pages'] = split_pages(''.join(buf)); dialogs.append(cur)
    return dialogs


def split_pages(s):
    parts = s.split('[e]')
    return [p for p in parts[:-1]] if len(parts) > 1 else ([s] if s.strip() else [])


def steam_index(lang):
    """-> list of label blocks: dict(scope, mid, asset, speaker, pages); plus lookup maps"""
    data = LT.hd_text(lang)
    # Maniax voice fallback: (table base, row id) -> English text letters, Raidou table and Dante table
    letters = lambda x: re.sub(r'[^a-z]', '', re.sub(r'<[^>]*>', '', x.lower()))
    en_rows = {}
    for asset, v in json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8')).items():
        t = asset.split(':')[1].rsplit('_', 1)[0]
        for rid, s, *_ in v['rows']:
            en_rows[(t, rid)] = letters(s)
    blocks = []
    for asset, v in data.items():
        cur = None
        tname = asset.split(':')[1]
        maniax = re.fullmatch(r'(E\d{3})M((?:INF)?_[A-Z]{2})', tname)
        for rid, s, *_ in v['rows']:
            if not PAGE.match(rid):
                base = rid[:-4] if re.search(r'_\d{3}$', rid) else rid
                scope, _, mid = base.partition('_')
                scope = scope.lower()
                abase = asset.split(':')[1].rsplit('_', 1)[0].lower()
                if re.fullmatch(r'e\d{3}m(inf)?', abase) and not scope.endswith(('m', 'minf')):
                    scope = scope[:-3] + 'minf' if scope.endswith('inf') else scope + 'm'
                # the _NNN tail is usually a running index (e720_msg_MSG_001_006), but some assets leave it off
                # (e727_msg_MSG_001): keep the unstripped name too, tried after the stripped one
                alt = rid.partition('_')[2].upper() if base != rid else None
                cur = dict(scope=scope.lower(), mid=mid.upper(), alt=alt, asset=asset, speaker=s, pages=[])
                blocks.append(cur)
            elif cur is not None:
                if maniax:
                    tb = maniax.group(2).rsplit('_', 1)[0]           # '' or 'INF'
                    same = en_rows.get((maniax.group(1) + tb, rid)) == en_rows.get((maniax.group(1) + 'M' + tb, rid))
                    cur['pages'].append(VPage(s, rid + 'M', rid if same else None))
                else:
                    cur['pages'].append(VPage(s, rid))
    by_scope = collections.defaultdict(list)
    by_mid = collections.defaultdict(list)
    for b in blocks:
        by_scope[b['scope']].append(b)
        by_mid[b['mid']].append(b)
    return dict(blocks=blocks, by_scope=by_scope, by_mid=by_mid)


def scopes_for(path):
    """Steam scopes that may hold a PS2 file's dialogs: its stem, <stem>inf, and its event folders."""
    parts = path.replace('\\', '/').lower().split('/')
    stem = parts[-1].split('.')[0]
    sc = [stem + 'm', stem + 'minf', stem, stem + 'inf']
    for d in parts[:-1]:
        if re.fullmatch(r'[ef]\d{3}', d) and d not in sc:
            sc += [d + 'm', d + 'minf', d, d + 'inf']
    return tuple(sc)


def lookup(idx, name, stem):
    name = name.upper()
    scopes = (stem,) if isinstance(stem, str) else stem
    for sc in scopes:
        bs = idx['by_scope'].get(sc, [])
        loc = [b for b in bs if b['mid'] == name]
        loc = loc or [b for b in bs if b['mid'].endswith('_' + name)]
        loc = loc or [b for b in bs if b['alt'] == name]
        loc = loc or [b for b in bs if b['alt'] and b['alt'].endswith('_' + name)]
        if loc:
            return loc[0]
    g = idx['by_mid'].get(name, [])
    if not g:
        return None
    for b in g:
        if b['scope'] == 'common':
            return b
    if len({b['scope'] for b in g}) == 1:
        return g[0]
    return None  # ambiguous: label exists only in other files


def strip_ps2(t):
    t = re.sub(r'\[n\]', ' ', t)
    t = re.sub(r'\[[^\]]*\]', '', t)
    return re.sub(r'\s+', ' ', t).strip()


def strip_hd(t):
    t = re.sub(r'<[^>]*>', '', t)
    return re.sub(r'\s+', ' ', t).strip()


def group_ps2(dialogs, idx, stem):
    """Fold label-less dialogs into the previous one, the way Steam does."""
    groups = []
    for d in dialogs:
        if lookup(idx, d['name'], stem) or not groups:
            groups.append([d])
        elif d['kind'] == 'sel' or d['name'].upper() not in idx['by_mid']:
            groups[-1].append(d)       # Steam folded it into the previous label
        else:
            groups.append([d])         # exists elsewhere only: stays unmatched on its own
    return groups


def run(lang='en', verbose=False):
    idx = steam_index(lang)
    root = os.path.join(WORK, 'ps2', 'src')
    tot = collections.Counter()
    per_file = []
    for dp, _, files in os.walk(root):
        for f in files:
            if not f.endswith('.msg'):
                continue
            path = os.path.join(dp, f)
            rel = os.path.relpath(path, root)
            stem = scopes_for(rel)
            fc = collections.Counter()
            for g in group_ps2(parse_msg(path), idx, stem):
                head = g[0]
                ps2_pages = [p for d in g for p in d['pages']]
                if any('[x 0x8' in p for p in ps2_pages) or any('[x 0x8' in (d['speaker'] or '') for d in g):
                    fc['jp_leftover'] += 1
                    continue
                fc['dialogs'] += 1
                fc['pages'] += len(ps2_pages)
                c = lookup(idx, head['name'], stem)
                if not c:
                    fc['unmatched'] += 1
                    fc['unmatched_pages'] += len(ps2_pages)
                    if verbose:
                        print('  NOLABEL', rel, head['name'])
                    continue
                hd_pages = c['pages']
                if len(hd_pages) == len(ps2_pages):
                    fc['same_count'] += 1
                    if lang == 'en' and not any(h.startswith('en_') for h in hd_pages):
                        r = difflib.SequenceMatcher(None, strip_ps2(' '.join(ps2_pages)), strip_hd(' '.join(hd_pages))).ratio()
                        fc['sim_sum'] += r
                        fc['sim_n'] += 1
                        if r < 0.5:
                            fc['low_sim'] += 1
                            if verbose:
                                print('  LOWSIM', rel, head['name'], round(r, 2))
                else:
                    fc['diff_count'] += 1
                    if verbose:
                        print('  COUNT', rel, head['name'], len(ps2_pages), '->', len(hd_pages))
            per_file.append((rel, fc))
            tot.update(fc)
    return tot, per_file


if __name__ == '__main__':
    lang = sys.argv[1] if len(sys.argv) > 1 else 'en'
    verbose = '-v' in sys.argv
    tot, per = run(lang, verbose)
    sim = tot['sim_sum'] / tot['sim_n'] if tot['sim_n'] else 0
    print(f"{lang}: files={len(per)} dialogs={tot['dialogs']} pages={tot['pages']} | matched-same-pagecount={tot['same_count']} "
          f"diff-pagecount={tot['diff_count']} jp-leftover={tot['jp_leftover']} unmatched={tot['unmatched']} ({tot['unmatched_pages']} pages) | "
          f"EN text similarity avg={sim:.2f} low(<0.5)={tot['low_sim']}")
    worst = sorted(per, key=lambda x: -(x[1]['unmatched'] + x[1]['diff_count']))[:25]
    for rel, fc in worst:
        print(f"  {rel:55s} dialogs={fc['dialogs']:4d} same={fc['same_count']:4d} diff={fc['diff_count']:3d} none={fc['unmatched']:3d}")
