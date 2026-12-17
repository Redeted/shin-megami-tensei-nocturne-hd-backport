"""Find English text left in a language build and its Nocturne HD counterpart.

For every script in work/ps2/src the game ends up with (work/out/<lang>/src when hd2ps2 rewrote it, else the
original US English), every page that still reads as English is looked up in HD's English text:
  exact   same text (tags, spacing, '> ' and punctuation ignored) anywhere in HD
  scope   best close match among HD rows of the same event / field file (difflib ratio >= 0.80)
  maybe   0.60 .. 0.80 in scope: listed with HD's line for a human decision
  none    no HD counterpart: hand translation
For the first three the HD row of <lang> is given (empty or placeholder in HD counts as none).
A page counts when it is still, unchanged, an English page of the original US script (pages with JP glyph
codes are JP leftovers the US game shares; dev text 'Testing...' and text HD <lang> uses as is are counted apart).

usage: leftovers.py LANG [--only PATH_PART]  -> work/out/<lang>/leftovers.json + leftovers.txt
"""
import os, sys, re, json, difflib, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import langtext as LT
import msgmatch as M

WORK = M.WORK
SRC = os.path.join(WORK, 'ps2', 'src')
EN = set("the you and is to of what that this it are have for not with your be was my me i do here can will there "
         "they he she we his her them our but if so all just no yes don't can't it's i'm you're what's now".split())
ES = set("el la de que y los las es en un una por con para tu te lo se mi qué está aquí pero muy más ya".split())
DEV = re.compile(r"^(testing\.*|.*this scene hasn't been made yet.*|.*brief summary of this scene.*|"
                 r"the main char .*|dummy.*|this is a dummy\.?|message test.*|.*debug.*|test.*)$", re.I)
DEV_NAME = re.compile(r'(DEBBUG|DEBUG|INFTEST|TEST|DUMMY)', re.I)
CODE = re.compile(r'\[x 0x8[0-9A-F] 0x[0-9A-F]{2}\]')


def norm(t):
    t = re.sub(r'<[^>]*>', '', t)
    t = t.replace('’', "'").replace('…', '...')
    t = re.sub(r'^\s*>\s*', '', t)
    t = re.sub(r"[^a-z0-9' ]+", ' ', t.lower())
    return re.sub(r'\s+', ' ', t).strip()


def english_pages(rel):
    """normalised texts of the original US script's English pages (no JP glyph codes, some real words)"""
    out = set()
    for d in dialogs(os.path.join(SRC, rel)):
        for p in d['pages']:
            if CODE.search(p) or CODE.search(d['opts']):
                continue
            n = norm(M.strip_ps2(p))
            if re.search(r'[a-z]{2}', n):
                out.add(n)
    return out


def hd_corpus(lang):
    """-> rows [(scope, key, en_text, lang_text)] and {norm(en): row index}"""
    en = json.load(open(os.path.join(WORK, 'steam', 'text_en.json'), encoding='utf-8'))
    tr = LT.hd_text(lang)
    rows, exact = [], {}
    for sec, v in en.items():
        f, s = sec.split(':', 1)
        scope = re.sub(r'_en$', '', f)
        tsec = f'{scope}_{lang}:{re.sub(r"_EN$", "", s)}_{lang.upper()}'
        tmap = {r[0]: r[1] for r in tr.get(tsec, {}).get('rows', []) if len(r) > 1}
        for r in v.get('rows', []):
            if len(r) < 2 or not isinstance(r[1], str) or not r[1].strip():
                continue
            rows.append((scope, f'{tsec}|{r[0]}', r[1], tmap.get(r[0], '')))
            exact.setdefault(norm(r[1]), len(rows) - 1)
    return rows, exact


_SAME = {}
def same_in_lang(lang):
    """normalised texts HD <lang> uses as they are (so English-looking text that is right as is)"""
    if lang not in _SAME:
        tr = LT.hd_text(lang)
        _SAME[lang] = {norm(r[1]) for v in tr.values() for r in v.get('rows', [])
                       if len(r) > 1 and isinstance(r[1], str) and len(r[1]) < 40}
    return _SAME[lang]


def effective(rel, lang):
    p = os.path.join(WORK, 'out', lang, 'src', rel)
    return (p, 'built') if os.path.exists(p) else (os.path.join(SRC, rel), 'original')


def dialogs(path):
    raw = open(path, encoding='utf-8-sig').read().split('\n')
    out, cur = [], None
    for line in raw:
        m = M.HDR.match(line.rstrip('\r'))
        if m:
            cur = dict(kind=m.group(1), name=m.group(2), opts=m.group(3).strip(), body=[]); out.append(cur)
        elif cur:
            cur['body'].append(line.rstrip('\r'))
    for d in out:
        d['pages'] = M.split_pages(''.join(d['body']))
    return out


def run(lang, only=None):
    rows, exact = hd_corpus(lang)
    by_scope = collections.defaultdict(list)
    for i, r in enumerate(rows):
        by_scope[r[0]].append(i)
    found, stats = [], collections.Counter()
    for dp, _, fs in os.walk(SRC):
        for f in sorted(fs):
            if not f.endswith('.msg'):
                continue
            rel = os.path.relpath(os.path.join(dp, f), SRC).replace('\\', '/')
            if only and only not in rel:
                continue
            path, state = effective(rel, lang)
            scopes = M.scopes_for(rel)
            cand = [i for s in scopes for i in by_scope.get(s, [])]
            cnorm = [(i, norm(rows[i][2])) for i in cand]
            orig = english_pages(rel)
            same = same_in_lang(lang)
            for d in dialogs(path):
                for pi, p in enumerate(d['pages']):
                    plain = M.strip_ps2(p)
                    if CODE.search(p) or norm(plain) not in orig:
                        continue                        # translated, or a JP leftover the US game shares
                    if DEV.match(plain) or DEV_NAME.search(d['name']):
                        stats['dev'] += 1; continue
                    if norm(plain) in same:
                        stats['same_in_lang'] += 1; continue      # 'No.', names: HD <lang> has the same text
                    n = norm(plain)
                    hit, how, score = None, 'none', 0.0
                    local = [i for i, cn in cnorm if cn == n]
                    if local or n in exact:
                        hit, how, score = (local or [exact[n]])[0], 'exact', 1.0
                    else:
                        for i, cn in cnorm:
                            if not cn:
                                continue
                            r = difflib.SequenceMatcher(None, n, cn, autojunk=False)
                            if r.real_quick_ratio() < score or r.quick_ratio() < score:
                                continue
                            s = r.ratio()
                            if n and n in cn and len(n) > 12:
                                s = max(s, 0.85)
                            if s > score:
                                hit, score = i, s
                        how = 'scope' if score >= 0.8 else 'maybe' if score >= 0.6 else 'none'
                        if how == 'none':
                            hit = None
                    if hit is not None and rows[hit][0] not in scopes and len(n) < 25:
                        how = 'short-elsewhere'               # 'Hey!' from another scene: tone unknown
                    tr = rows[hit][3] if hit is not None else ''
                    if hit is not None and (not tr.strip() or tr.strip() == rows[hit][2].strip()):
                        how = how + '-untranslated'
                    stats[how] += 1
                    found.append(dict(file=rel, state=state, dialog=d['name'], kind=d['kind'], page=pi,
                                      en=plain, codes=len(CODE.findall(p)), how=how, score=round(score, 2),
                                      hd_key=rows[hit][1] if hit is not None else None,
                                      hd_en=rows[hit][2] if hit is not None else None,
                                      hd_tr=tr if hit is not None else None))
    return found, stats


def main():
    lang = sys.argv[1]
    only = sys.argv[sys.argv.index('--only') + 1] if '--only' in sys.argv else None
    found, stats = run(lang, only)
    out = os.path.join(WORK, 'out', lang)
    json.dump(found, open(os.path.join(out, 'leftovers.json'), 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    with open(os.path.join(out, 'leftovers.txt'), 'w', encoding='utf-8') as w:
        for e in found:
            w.write(f"{e['how']:<20} {e['file']} {e['dialog']}#{e['page']} [{e['state']}]\n  EN: {e['en']}\n")
            if e['hd_key']:
                w.write(f"  HD: {e['hd_key']} ({e['score']})\n  HD-EN: {e['hd_en']}\n  HD-{lang.upper()}: {e['hd_tr']}\n")
            w.write('\n')
    files = collections.Counter(e['file'] for e in found)
    print(dict(stats))
    print(len(found), 'English pages in', len(files), 'files')
    for f, n in files.most_common(25):
        print(f'  {n:4} {f}')


if __name__ == '__main__':
    main()
