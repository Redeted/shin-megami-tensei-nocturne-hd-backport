"""Build one language end to end (the chain the tested builds use), stopping at the first failure.

usage: buildlang.py LANG [--text-only] [--from STEP] [--iso OUT.iso] [--voice en|ja]
  LANG en       the original PS2 script stays; only voice codes, Merciful, skill inheritance (--keep-text)
  --text-only   steps that write only to work/out/LANG (safe to run for several languages at once):
                fonts, hd2ps2, lbpack, elfpatch, elfbmd, elfpack, elfrecords, elfcheck, tmxtext
  full build    + voice.py (E727/E617 movie voices; writes the shared work/out/movie_voice_<v>), voicehook,
                merciful, cfgdiff, inherit, isopatch (one language at a time)
  --from STEP   start at that step (names below); logs go to work/out/LANG/build.log

Needs work/out/fonts (fontbuild.py) and work/out/voice_<v>/dds3 (voicepack.py build <v> --used ...).
"""
import os, sys, shutil, subprocess, time

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.normpath(os.path.join(HERE, '..', 'work'))
sys.path.insert(0, HERE)
from paths import ISO as ORIG
PY = sys.executable


def steps(lang, voice, iso):
    out = os.path.join(WORK, 'out', lang)
    vdir = os.path.join(WORK, 'out', f'{lang}_voice')
    elf = os.path.join(out, 'SLUS_209.11')
    v = os.path.join(vdir, 'SLUS_209.11')
    t = lambda name: [PY, os.path.join(HERE, name)]
    if lang == 'en':                                 # original script: voice codes only, no renames or labels
        text = [
            ('fonts', None),
            ('hd2ps2', t('hd2ps2.py') + [lang, '--voice-codes', '--keep-text']),
            ('lbpack', t('lbpack.py') + [lang]),
            ('elfcopy', None),
            ('elfbmd', t('elfbmd.py') + ['build', lang, '--keep-text']),
            ('elfpack', t('elfpack.py') + [lang]),
            ('elfcheck', t('elfcheck.py') + [lang]),
        ]
    else:
        text = None
    text = text or [
        ('fonts', None),
        ('hd2ps2', t('hd2ps2.py') + [lang, '--voice-codes']),
        ('lbpack', t('lbpack.py') + [lang]),
        ('elfpatch', t('elfpatch.py') + [lang]),
        ('elfbmd', t('elfbmd.py') + ['build', lang]),
        ('elfpack', t('elfpack.py') + [lang]),
        ('elfrecords', t('elfrecords.py') + [lang]),
        ('elfcheck', t('elfcheck.py') + [lang]),
        ('tmxtext', t('tmxtext.py') + [lang, '--preview']),
    ]
    full = [
        ('voice727', t('voice.py') + [ORIG, '727', '--text', lang, '--voice', voice]),
        ('voice617', t('voice.py') + [ORIG, '617', '--text', lang, '--voice', voice]),
        ('voicehook', t('voicehook.py') + [elf, v]),
        ('merciful', t('merciful.py') + [v, v + '.merc', lang]),
        ('cfgdiff', t('cfgdiff.py') + [v + '.merc', v + '.cfg', lang]),
        ('inherit', t('inherit.py') + [v + '.cfg', v + '.inh', lang]),
        ('isopatch', t('isopatch.py') + [ORIG, iso, os.path.join(out, 'dds3'),
                                         '--add', os.path.join(WORK, 'out', f'voice_{voice}', 'dds3'),
                                         '--elf', v + '.inh',
                                         '--movies', os.path.join(WORK, 'out', f'movie_voice_{voice}')]),
    ]
    return text, full


def run(lang, text_only, start, voice, iso):
    out = os.path.join(WORK, 'out', lang)
    os.makedirs(out, exist_ok=True)
    os.makedirs(os.path.join(WORK, 'out', f'{lang}_voice'), exist_ok=True)
    text, full = steps(lang, voice, iso)
    todo = text if text_only else text + full
    names = [n for n, _ in todo]
    if start:
        todo = todo[names.index(start):]
    log = open(os.path.join(out, 'build.log'), 'a', encoding='utf-8')
    env = dict(os.environ, PYTHONIOENCODING='utf-8')
    for name, cmd in todo:
        t0 = time.time()
        log.write(f'\n===== {name} {time.ctime()}\n'); log.flush()
        if name == 'fonts':
            dst = os.path.join(out, 'dds3', 'font')
            os.makedirs(dst, exist_ok=True)
            for f in ('font0.fnt', 'font1.fnt'):
                shutil.copy(os.path.join(WORK, 'out', 'fonts', f), dst)
            print(f'[{lang}] fonts copied'); continue
        if name == 'elfcopy':                        # elfpatch's output, unchanged: the original ELF
            shutil.copy(os.path.join(WORK, 'ps2', 'SLUS_209.11'), os.path.join(out, 'SLUS_209.11'))
            print(f'[{lang}] original ELF copied'); continue
        r = subprocess.run(cmd, cwd=HERE, stdout=log, stderr=subprocess.STDOUT,
                           env=env)
        print(f'[{lang}] {name}: exit {r.returncode} ({time.time() - t0:.0f} s)', flush=True)
        if r.returncode:
            log.close()
            tail = open(os.path.join(out, 'build.log'), encoding='utf-8', errors='replace').read()[-3000:]
            raise SystemExit(f'{name} failed, log tail:\n{tail}')
    log.close()


if __name__ == '__main__':
    a = sys.argv[1:]
    opt = lambda k, d=None: a[a.index(k) + 1] if k in a else d
    lang = a[0]
    iso = opt('--iso', os.path.join(WORK, f'test_{lang}_en.iso'))
    run(lang, '--text-only' in a, opt('--from'), opt('--voice', 'en'), iso)
