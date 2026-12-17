"""Align label-less PS2 message tables with label-less Steam assets (EN text similarity),
and save page -> Steam row-id maps to work/table_map.json (row ids are identical in every language).

usage: tables.py            (auto: every PS2 file with no label matches)
"""
import os, sys, json, re, difflib
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import msgmatch as M

WORK = M.WORK
SRC = os.path.join(WORK, 'ps2', 'src')


def norm(t):
    return re.sub(r'[^a-z0-9 ]', '', t.lower())


def sim(a, b):
    if not a or not b:
        return 0.0
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def align(ps2, hd):
    """Needleman-Wunsch; returns list of (i, j) matched pairs. ps2/hd are normalised strings."""
    n, m = len(ps2), len(hd)
    GAP = -0.25
    BAND = max(60, abs(n - m) + 30)
    S = [[-1e9] * (m + 1) for _ in range(n + 1)]
    S[0][0] = 0.0
    B = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(1, n + 1):
        S[i][0] = i * GAP; B[i][0] = 1
    for j in range(1, m + 1):
        S[0][j] = j * GAP; B[0][j] = 2
    cache = {}
    for i in range(1, n + 1):
        for j in range(max(1, i - BAND), min(m, i + BAND) + 1):   # band
            s = sim(ps2[i - 1], hd[j - 1]) - 0.35
            best, b = S[i - 1][j - 1] + s, 0
            if S[i - 1][j] + GAP > best:
                best, b = S[i - 1][j] + GAP, 1
            if S[i][j - 1] + GAP > best:
                best, b = S[i][j - 1] + GAP, 2
            S[i][j], B[i][j] = best, b
    i, j, out = n, m, []
    while i > 0 and j > 0:
        b = B[i][j]
        if b == 0:
            out.append((i - 1, j - 1)); i -= 1; j -= 1
        elif b == 1:
            i -= 1
        else:
            j -= 1
    return out[::-1]


def fill_gaps(good, npages, rows):
    """Matched pairs only cover pages whose English survived HD's rewrite. Between two matches (and the
    table ends), pair the leftover pages with the leftover rows in order when their counts agree and
    both anchors sit in the same Steam table. Not used for negotiation BMDs: HD re-paged those."""
    table = lambda j: rows[j][0].split('|')[0]
    out, prev = [], None
    for a in list(good) + [None]:
        p0 = prev or (-1, -1)
        a0 = a or (npages, len(rows))
        gap = a0[0] - p0[0]
        same = not (prev and a) or table(prev[1]) == table(a[1])
        if (prev or a) and same and gap > 1 and gap == a0[1] - p0[1]:
            out += [(p0[0] + k, p0[1] + k) for k in range(1, gap)]
        if a:
            out.append(a)
        prev = a
    return out


def rescue(good, ps, hd, rows):
    """Out-of-order matches the alignment cannot take (HD swapped lines): pair each leftover page with a
    leftover row of the same table that clearly matches it. -> good + new pairs, sorted by page"""
    used_i, used_j = {i for i, _ in good}, {j for _, j in good}
    tables = {rows[j][0].split('|')[0] for _, j in good}
    extra = []
    for i in range(len(ps)):
        if i in used_i:
            continue
        sc = sorted(((sim(ps[i], hd[j]), j) for j in range(len(rows))
                     if j not in used_j and rows[j][0].split('|')[0] in tables), reverse=True)
        if sc and sc[0][0] >= 0.6 and (len(sc) == 1 or sc[0][0] - sc[1][0] >= 0.1):
            extra.append((i, sc[0][1])); used_j.add(sc[0][1])
    out = sorted(list(good) + extra)
    # the alignment is monotonic: two lines HD swapped come out crossed. Uncross pairs that clearly gain.
    for a in range(len(out)):
        for b in range(a + 1, min(a + 9, len(out))):
            (i1, j1), (i2, j2) = out[a], out[b]
            now = sim(ps[i1], hd[j1]) + sim(ps[i2], hd[j2])
            if sim(ps[i1], hd[j2]) + sim(ps[i2], hd[j1]) > now + 0.3:
                out[a], out[b] = (i1, j2), (i2, j1)
    return out


def page_map(dialogs, pages, good, rows):
    """-> {'di:pi': row id}. A sel dialog whose options are one HD row with a line each gets 'row#k'."""
    mp = {f'{pages[i][0]}:{pages[i][1]}': rows[j][0] for i, j in good}
    text = dict(rows)
    for di, d in enumerate(dialogs):
        n = len(d['pages'])
        keys = [mp.get(f'{di}:{k}') for k in range(n)]
        hit = [k for k in keys if k]
        if d['kind'] == 'sel' and n > 1 and len(set(hit)) == 1 and text[hit[0]].count('\n') == n - 1:
            for k in range(n):
                mp[f'{di}:{k}'] = f'{hit[0]}#{k}'
    return mp


def join_split_rows(mp, pages, ps, rows):
    """HD sometimes splits one PS2 page over two rows ('> <V 1> is attempting' + 'to change a skill...').
    A page mapped to row j also takes row j-1 or j+1 when no page uses that row and the joined text matches
    the PS2 page clearly better. Key 'A|r1+A|r2': hd2ps2 joins the rows with a line break."""
    at = {k: i for i, (k, _) in enumerate(rows)}
    hd = [norm(M.strip_hd(r[1])) for r in rows]
    used = set(mp.values())
    for i, (di, pi, _) in enumerate(pages):
        key = mp.get(f'{di}:{pi}')
        if not key or key not in at:
            continue
        j = at[key]
        best, base = None, sim(ps[i], hd[j])
        for a, b in ((j - 1, j), (j, j + 1)):
            o = a if b == j else b
            if 0 <= o < len(rows) and rows[o][0] not in used and hd[o].strip():
                sc = sim(ps[i], norm(hd[a] + ' ' + hd[b]))
                if sc >= base + 0.1 and (not best or sc > best[0]):
                    best = (sc, rows[a][0] + '+' + rows[b][0], o)
        if best:
            mp[f'{di}:{pi}'] = best[1]
            used.add(rows[best[2]][0])
            print(f'    joined {di}:{pi} -> {best[1]} ({base:.2f} -> {best[0]:.2f})')


HINTS = {
    'facility/msg/combine/collect.bmd.msg': (['e800_en:COLLECTIONBOOK_M_EN'], 'identity'),
    'pipe/pipemes.bmd.msg': (['pipe_common_en:PIPEMES_EN'], 'identity'),
    'facility/scr/terminal/message.bf.msg': (['e804_en:TERMINAL_MES_DATA_EN'], 'align'),
    'facility/scr/combine/message.bf.msg': (['e800_en:MES_DATA_EN', 'common_en:BIRTH_EN', 'e800_en:TALK_EN'], 'align'),  # BIRTH: fusion greetings
    # battle result screen: level-up / evolution / power-up messages, demon gifts (GIFTD = the Dante edition;
    # only its Dante and Gouto rows carry labels, so label matching alone left 196 of 199 dialogs English)
    'result2/mes_data.bmd.msg': (['common_en:RESULT2_MES_DATA_EN', 'common_en:GIFTD_EN', 'common_en:BIRTH_EN'], 'align'),
}


def abase(asset):
    """'e800_en:COLLECTIONBOOK_M_EN' -> 'COLLECTIONBOOK_M' (language-independent)"""
    return asset.split(':')[1].rsplit('_', 1)[0]


def main():
    only = sys.argv[1:]
    idx = M.steam_index('en')
    data = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
    tables = {k: v['rows'] for k, v in data.items()
              if v['rows'] and all(M.PAGE.match(r[0]) for r in v['rows'])}
    result = {}
    global EXACT
    EXACT = {}                                   # normalised EN text -> first row id with exactly that text
    for k, v in tables.items():
        for r in v:
            EXACT.setdefault(norm(M.strip_hd(r[1])), abase(k) + '|' + r[0])
    for dp, _, fs in os.walk(SRC):
        for f in fs:
            if not f.endswith('.msg'):
                continue
            path = os.path.join(dp, f)
            rel = os.path.relpath(path, SRC).replace('\\', '/')
            if only and not any(o in rel for o in only):
                continue
            scopes = M.scopes_for(rel)
            dialogs = M.parse_msg(path)
            if rel not in HINTS and any(M.lookup(idx, d['name'], scopes) for d in dialogs):
                continue
            pages = [(di, pi, p) for di, d in enumerate(dialogs) for pi, p in enumerate(d['pages'])]
            if not pages or all('[x 0x8' in p for _, _, p in pages):
                continue
            ps = [norm(M.strip_ps2(p)) for _, _, p in pages]
            best = None
            if rel in HINTS:
                assets, mode = HINTS[rel]
                rows = [(abase(a) + '|' + r[0], r[1]) for a in assets for r in data[a]['rows']]
                hd = [norm(M.strip_hd(r[1])) for r in rows]
                if mode == 'identity':
                    good = [(i, i) for i in range(min(len(ps), len(rows)))]
                else:
                    good = [(i, j) for i, j in align(ps, hd) if sim(ps[i], hd[j]) >= 0.45]
                best = (len(good) / len(ps), '+'.join(assets), good, rows)
            for name, rows in ([] if best else tables.items()):
                rows = [(abase(name) + '|' + r[0], r[1]) for r in rows]
                hd = [norm(M.strip_hd(r[1])) for r in rows]
                # cheap prefilter on first few pages
                pre = sum(max((sim(a, b) for b in hd[:80]), default=0) for a in ps[:6]) / max(1, min(6, len(ps)))
                if pre < 0.35:
                    continue
                pairs = align(ps, hd)
                good = [(i, j) for i, j in pairs if sim(ps[i], hd[j]) >= 0.45]
                score = len(good) / len(ps)
                if not best or score > best[0]:
                    best = (score, name, good, rows)
            if not best:
                print(f'{rel:45s} no table'); continue
            score, name, good, rows = best
            good = fill_gaps(rescue(good, ps, [norm(M.strip_hd(r[1])) for r in rows], rows), len(ps), rows)
            mp = page_map(dialogs, pages, good, rows)
            for i, (di, pi, _) in enumerate(pages):      # last resort: identical text in any Steam table
                if f'{di}:{pi}' not in mp and ps[i] in EXACT and 'dummy' not in ps[i]:
                    mp[f'{di}:{pi}'] = EXACT[ps[i]]
            join_split_rows(mp, pages, ps, rows)
            result[rel] = dict(asset=name, map=mp)
            print(f'{rel:45s} -> {name:40s} pages={len(ps)} rows={len(rows)} aligned={score:.0%}, mapped={len(good)}')
    out = os.path.join(WORK, 'table_map.json')
    old = json.load(open(out)) if (only and os.path.exists(out)) else {}
    old.update(result)
    json.dump(old, open(out, 'w'), indent=1)


if __name__ == '__main__':
    main()
