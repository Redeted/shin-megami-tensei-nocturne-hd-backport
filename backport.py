"""Shin Megami Tensei III: Nocturne HD -> PS2 backport: one command from your own disc image and HD install.

usage: python backport.py --iso NOCTURNE_USA.iso --hd SMT3_HD_FOLDER LANGUAGE VOICE [--out PATCHED.iso]
  LANGUAGE  --spanish | --french | --german | --italian    HD's script in that language
            --english                                     the original PS2 script, only the features below
  VOICE     --voice-en | --voice-jp                       HD's English or Japanese voice acting
  Every build adds the voice acting, the Merciful difficulty and manual skill inheritance.

The first run prepares work/ (disc and HD extraction, about 3 GB); later runs reuse it.
"""
import argparse, hashlib, os, shutil, subprocess, sys, time, urllib.request, zipfile

ROOT = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.join(ROOT, 'tools')
WORK = os.path.join(ROOT, 'work')
DATA = os.path.join(ROOT, 'data')
STAMPS = os.path.join(WORK, '.done')
LOGS = os.path.join(WORK, 'logs')

LANGS = {'english': 'en', 'spanish': 'es', 'french': 'fr', 'german': 'de', 'italian': 'it'}
VOICES = {'voice_en': 'en', 'voice_jp': 'ja'}
ISO_SIZE, ISO_MD5 = 4270227456, '92e00a8a00c72d25e23d01694ac89193'
ATLUS = ('https://github.com/tge-was-taken/Atlus-Script-Tools/releases/download/v1.1.1-05483fe/'
         'AtlusScriptTools-win-x64.zip')
ASC_DIR = os.path.join(WORK, 'tools', 'AtlusScriptTools-win-x64')
ADPCMENC = os.path.join(TOOLS, 'adpcmenc', 'adpcmenc.exe')


def fail(msg):
    raise SystemExit('error: ' + msg)


def args():
    p = argparse.ArgumentParser(description='Backport Nocturne HD\'s script and features to the US PS2 disc.')
    p.add_argument('--iso', required=True, help='your US PS2 disc image (SLUS-20911)')
    p.add_argument('--hd', required=True, help='the folder of your Nocturne HD install (holds smt3hd_Data)')
    p.add_argument('--out', help='patched ISO to write (default: next to backport.py)')
    lang = p.add_mutually_exclusive_group(required=True)
    for name in LANGS:
        lang.add_argument('--' + name, action='store_true')
    voice = p.add_mutually_exclusive_group(required=True)
    voice.add_argument('--voice-en', action='store_true', help='English voice acting')
    voice.add_argument('--voice-jp', action='store_true', help='Japanese voice acting')
    a = p.parse_args()
    a.lang = next(LANGS[n] for n in LANGS if getattr(a, n))
    a.voice = next(VOICES[n] for n in VOICES if getattr(a, n))
    name = next(n for n in LANGS if getattr(a, n)).capitalize()
    a.out = os.path.abspath(a.out or os.path.join(
        ROOT, f'Shin Megami Tensei III Nocturne ({name}, {"English" if a.voice == "en" else "Japanese"} voices).iso'))
    return a


def check_inputs(a):
    for mod in ('UnityPy', 'numpy', 'PIL'):
        try:
            __import__(mod)
        except ImportError:
            fail(f'Python package {mod} is missing: run  python -m pip install -r requirements.txt')
    if not os.path.isfile(a.iso) or os.path.getsize(a.iso) != ISO_SIZE:
        fail(f'{a.iso}: not the US disc image (expected {ISO_SIZE:,} bytes)')
    hd_pc = os.path.join(a.hd, 'smt3hd_Data', 'StreamingAssets', 'PC')
    if not os.path.isdir(hd_pc):
        fail(f'{a.hd}: no smt3hd_Data\\StreamingAssets\\PC inside (give the folder that holds smt3hd.exe)')
    if not done('iso_md5'):
        print('checking the disc image (MD5)...')
        h = hashlib.md5()
        with open(a.iso, 'rb') as f:
            for block in iter(lambda: f.read(1 << 24), b''):
                h.update(block)
        if h.hexdigest() != ISO_MD5:
            fail(f'{a.iso}: MD5 {h.hexdigest()}, expected {ISO_MD5} (an unmodified US disc, SLUS-20911)')
        mark('iso_md5')
    os.environ['NOCTURNE_ISO'] = os.path.abspath(a.iso)
    os.environ['NOCTURNE_HD'] = os.path.abspath(a.hd)
    os.environ['PYTHONIOENCODING'] = 'utf-8'


# ---------------------------------------------------------------- steps
def done(name):
    return os.path.exists(os.path.join(STAMPS, name))


def mark(name):
    os.makedirs(STAMPS, exist_ok=True)
    open(os.path.join(STAMPS, name), 'w').write(time.ctime())


def tool(name, *argv, env=None, log=None):
    """run tools/<name>.py; output to work/logs/<log>.log; stop on failure"""
    os.makedirs(LOGS, exist_ok=True)
    path = os.path.join(LOGS, (log or name) + '.log')
    for attempt in range(20):                       # Windows: a log just closed can stay locked for a moment
        try:
            f = open(path, 'a', encoding='utf-8')
            break
        except PermissionError:
            time.sleep(0.5)
    else:
        fail(f'cannot write {path}')
    with f:
        f.write(f'\n===== {name} {" ".join(argv)} {time.ctime()}\n'); f.flush()
        r = subprocess.run([sys.executable, os.path.join(TOOLS, name + '.py'), *argv], cwd=TOOLS,
                           stdout=f, stderr=subprocess.STDOUT, env=dict(os.environ, **(env or {})))
    if r.returncode:
        tail = open(path, encoding='utf-8', errors='replace').read()[-2500:]
        fail(f'{name} failed (log: {path}):\n{tail}')


def step(name, label, fn):
    if done(name):
        return
    t0 = time.time()
    print(f'{label}...', flush=True)
    fn()
    mark(name)
    print(f'  done ({time.time() - t0:.0f} s)', flush=True)


def get_atlus():
    if os.path.exists(os.path.join(ASC_DIR, 'AtlusScriptCompiler.exe')):
        return
    os.makedirs(ASC_DIR, exist_ok=True)
    z = os.path.join(WORK, 'tools', 'AtlusScriptTools-win-x64.zip')
    urllib.request.urlretrieve(ATLUS, z)
    zipfile.ZipFile(z).extractall(os.path.dirname(ASC_DIR))      # the zip holds AtlusScriptTools-win-x64/
    if not os.path.exists(os.path.join(ASC_DIR, 'AtlusScriptCompiler.exe')):
        fail('AtlusScriptCompiler.exe not found in the downloaded Atlus-Script-Tools')


def build_adpcmenc():
    if os.path.exists(ADPCMENC):
        return
    if not shutil.which('go'):
        fail('Go is needed once to build tools/adpcmenc (https://go.dev/dl/)')
    r = subprocess.run(['go', 'build', '-o', 'adpcmenc.exe', '.'], cwd=os.path.dirname(ADPCMENC))
    if r.returncode or not os.path.exists(ADPCMENC):
        fail('go build failed in tools/adpcmenc')


def extract_disc():
    sys.path.insert(0, TOOLS)
    import dds3
    iso = dds3.Iso(os.environ['NOCTURNE_ISO'])
    ps2 = os.path.join(WORK, 'ps2')
    os.makedirs(ps2, exist_ok=True)
    open(os.path.join(ps2, 'SLUS_209.11'), 'wb').write(iso.read_file('SLUS_209.11'))
    d = dds3.DDS3(iso)
    for f in ('font0.fnt', 'font1.fnt'):
        open(os.path.join(ps2, f), 'wb').write(d.read('font/' + f))
    n = d.extract(lambda p: p.lower().endswith(('.bf', '.bmd')), os.path.join(ps2, 'dds3'))
    print(f'  {n} script files')


def copy_data():
    for dp, _, fs in os.walk(DATA):
        for f in fs:
            src = os.path.join(dp, f)
            dst = os.path.join(WORK, os.path.relpath(src, DATA))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy(src, dst)


def prepare(lang):
    hd_pc = os.path.join(os.environ['NOCTURNE_HD'], 'smt3hd_Data', 'StreamingAssets', 'PC')
    step('atlus', 'downloading Atlus-Script-Tools v1.1.1', get_atlus)
    step('adpcmenc', 'building the ADPCM encoder', build_adpcmenc)
    step('data', 'copying the maps', copy_data)
    step('extract', 'extracting the PS2 scripts and fonts', extract_disc)
    step('decomp_src', 'decompiling the PS2 scripts (1/2)',
         lambda: tool('decomp_all', env={'MATCHING': '1', 'DECOMP_DIR': 'src'}, log='decomp_src'))
    step('decomp', 'decompiling the PS2 scripts (2/2)', lambda: tool('decomp_all', log='decomp'))
    step('elfbmd', 'extracting the message files inside the ELF', lambda: tool('elfbmd', 'extract'))
    os.makedirs(os.path.join(WORK, 'steam'), exist_ok=True)
    for l in sorted({'en', lang}):
        step(f'text_{l}', f'reading the HD text ({l})', lambda l=l: tool(
            'dump_all_text', hd_pc, l, os.path.join(WORK, 'steam', f'text_{l}.json'), log=f'text_{l}'))
    step('fonts', 'building the fonts', lambda: tool('fontbuild'))


def build(a):
    sys.path.insert(0, TOOLS)
    import buildlang
    out = os.path.join(WORK, 'out', a.lang)
    if os.path.isdir(out):
        shutil.rmtree(out)                          # every build starts from the original files
    print(f'building the {a.lang} text...', flush=True)
    buildlang.run(a.lang, True, None, a.voice, a.out)
    print(f'encoding the {"English" if a.voice == "en" else "Japanese"} voice clips '
          '(slow the first time, cached)...', flush=True)
    tool('voicepack', 'build', a.voice, '--used', os.path.join(out, 'voice_used.txt'), log='voice')
    print('patching the disc image...', flush=True)
    buildlang.run(a.lang, False, 'voice727', a.voice, a.out)


def main():
    a = args()
    if os.path.abspath(a.out) == os.path.abspath(a.iso):
        fail('--out must not be the original disc image')
    check_inputs(a)
    prepare(a.lang)
    build(a)
    print(f'\nwritten: {a.out}')


if __name__ == '__main__':
    main()
