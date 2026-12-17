"""Hand translations for text Nocturne HD has no row for, or whose HD text cannot fit: backport/lang/<lang>.json.
Our own wording (no game data). Sections, all optional:

  pages    {rel: {dialog: {page: text}}}    script pages HD has no counterpart for (hd2ps2.hand_map; HD-style
                                             tags: <COLOR 1>, <NAME2N 0>); Spanish keeps work/hand/es.json
  options  {english choice (lower case): text}   choice options HD reworded (hd2ps2.OPTION_EXTRA)
  elfcode  {key: text}                      PS2-only save / memory card messages (elfcode.HAND keys)
  short    {HD place name: short form}      place names too long for their ELF record (elfrecords.SHORT)
  labels   {"texture|English" or "English": text}   texture labels (tmxtext.SPEC); '' blanks the label.
           Overrides HD rows too, for an HD word that cannot fit its box.
  screens  {texture path: [lines]}          whole-screen texts (tmxtext.SCREENS, the disclaimer)

Inline Spanish dicts in the tools win over this file; a language with neither keeps the English text.
"""
import os, json

DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'lang')
_CACHE = {}


def data(lang):
    if lang not in _CACHE:
        p = os.path.join(DIR, f'{lang}.json')
        _CACHE[lang] = json.load(open(p, encoding='utf-8')) if os.path.exists(p) else {}
    return _CACHE[lang]


def get(lang, section):
    return data(lang).get(section, {})


def label(lang, tex, en):
    """texture label override or None"""
    lab = get(lang, 'labels')
    for k in (f'{tex}|{en}', en):
        if k in lab:
            return lab[k]
    return None


def hd_text(lang):
    """work/steam/text_<lang>.json with this file's 'rows' overrides applied: {"<table key>|<row id>": text},
    e.g. "common_de:SKILL_HELP_DE|SKILL_HELP_L0123" (HD rows reworded to fit a PS2 box)"""
    work = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'work'))
    data = json.load(open(os.path.join(work, 'steam', f'text_{lang}.json'), encoding='utf-8'))
    for key, text in get(lang, 'rows').items():
        table, _, rid = key.partition('|')
        rows = data[table]['rows']
        hit = [r for r in rows if r[0] == rid]
        assert hit, f'{lang} rows override: no row {key}'
        for r in hit:
            r[1] = text
    return data


if __name__ == '__main__':
    # langtext.py find LANG TEXT   -> "<table key>|<row id>" keys of HD rows containing TEXT (for 'rows' overrides)
    import sys
    if sys.argv[1] == 'find':
        lang, needle = sys.argv[2], sys.argv[3].lower()
        for table, v in hd_text(lang).items():
            for r in v.get('rows', []):
                if len(r) > 1 and isinstance(r[1], str) and needle in r[1].lower():
                    print(f'{table}|{r[0]}: {r[1]!r}')
