"""Voice clips for in-engine events: HD's AudioClips -> PS2 ADPCM stream files (sound/VO/XXXX on DDS3).

HD plays the clip of a message page when the page opens; the clip name is the page id (E616_L0000 Japanese,
E616_L0000_e English). On PS2 the page gets a message code [f 0 25 N] (see voicehook.py), N = the clip's number
in the id table below, shared by both voice languages so the text build does not depend on the voice choice.

PS2 stream file (the format of the disc's own sound/*.ADB, played by the sound driver's sdfAdpcm):
  0x00 0b 00 00 00  00 00 00 00  'APCM'  00 00 00 00
  0x10 u32 data size / 2   u32 0x100   u32 0xffffffff   u8 stereo   u8 rate index (1 = 44.1k, 4 = 22.05k)
       u8 reverb (0)  u8 0
  0x20 SPU-ADPCM. Stereo (STAFF.ADB layout): 0x100 bytes left, 0x100 right, alternating. Mono (MDD_*.ADB): contiguous.
       Each channel ends with two frames flagged 1 and 7; zero padded.

Mono plays choppy in game: after each 0x200 read, SDFSDMAN (0x4af8-0x4b94) rewrites the frame flags
with two pointers 0x100 apart, i.e. for the stereo layout; with mono the second pointer writes flags past the block.
Stereo with the voice in both channels plays clean at 44.1k and 22.05k. Sizes, stereo: EN 316 MiB at
22k / 632 at 44.1k, JA 365 / 731; the disc's padding area holds ~590.
sdfix.py patches that loop (isopatch --sdfix), but mono still plays fast and choppy: the stream also
overruns its 3-slot SPU ring (IRQ storm). Use stereo.

usage:
  voicepack.py inventory                 -> work/voice/inventory.json   {clip: bundle} for every voiced bundle
  voicepack.py ids                       -> work/voice/ids.json         [base clip name, ...] (N = index; appends only)
  voicepack.py maniax                    -> adds the Dante takes (E728_L0005m, bundles e###m) to the inventory
  voicepack.py in                        -> adds the IN_ demon/NPC clips (bundles v0x*, vmane) to the inventory
  voicepack.py overwrite                 -> work/voice/overwrite.json   {text row: clip} from HD's OverwriteTable
  voicepack.py build en|ja [--mono] [--rate 44100] [--gain G] [--used work/out/es/voice_used.txt]
                                         -> work/voice/adb_<v>/ (cache of every clip), then the used ones staged
                                            into work/out/voice_<v>/dds3/sound/VO/XXXX (isopatch --add)
"""
import os, sys, json, re, subprocess, wave, io, time
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from movie import HD_PC, WORK

HERE = os.path.dirname(os.path.abspath(__file__))
ADPCMENC = os.path.join(HERE, 'adpcmenc', 'adpcmenc.exe')
VDIR = os.path.join(WORK, 'voice')
INV = os.path.join(VDIR, 'inventory.json')
IDS = os.path.join(VDIR, 'ids.json')
RATES = {44100: 1, 22050: 4}      # driver rate index (sdfAdpcm table: 48k, 44.1k, 32k, 24k, 22k, 16k)
RATE = 22050                        # --rate 44100: full quality, but EN 632 / JA 731 MiB stereo (padding area: ~590)
STEREO = True                       # mono streams are choppy in game: driver bug, see the module doc
CLIP = re.compile(r'^([A-Za-z0-9]+_L\d{4}(?:m|_ADD_[A-Z])?|AI_MSG_L\d{4}|I[NF]_[0-9A-Za-z]+_\d{2}(?:_[a-d])?)(_e)?$')   # variants _a.._d; '_e' = English
# 'm' = Maniax (Dante) take: E728_L0005m_e (bundles e###m); IN_3D_06 / IN_NP11_03_a: demon and NPC lines
# (bundles v0x<demon id>, vmane), played for the text rows listed in HD's OverwriteTable (see overwrite())
OVW = os.path.join(VDIR, 'overwrite.json')


def canon(name):
    """clip name -> id-table form: base upper case, '_e' kept (E728_L0005m_e -> E728_L0005M_e)"""
    m = CLIP.match(name)
    return m.group(1).upper() + (m.group(2) or '')


def code_name(n):
    """clip number -> file name under sound/VO, and the two arg bytes of [f 0 25 N] (each byte = value + 1)"""
    hi, lo = divmod(n, 254)
    return f'{hi:02X}{lo:02X}', (hi << 8) | lo


def inventory():
    import UnityPy
    out = {}
    names = sorted(os.listdir(HD_PC))
    for i, b in enumerate(names):
        p = os.path.join(HD_PC, b)
        if not os.path.isfile(p):
            continue
        try:
            env = UnityPy.load(p)
        except Exception:
            continue
        n = 0
        for o in env.objects:
            if o.type.name == 'AudioClip':
                nm = o.peek_name() if hasattr(o, 'peek_name') else o.read().m_Name
                if CLIP.match(nm or ''):
                    out[nm] = b; n += 1
        if n:
            print(f'{i}/{len(names)} {b}: {n}', flush=True)
    json.dump(out, open(INV, 'w'), indent=0, sort_keys=True)
    print(len(out), 'clips ->', INV)


def ids():
    """clip number table. Existing numbers never move (encoded caches are named by number): new ids are appended"""
    inv = json.load(open(INV))
    old = json.load(open(IDS)) if os.path.exists(IDS) else []
    have = set(old)
    new = sorted({canon(k)[:-2] if k.endswith('_e') else canon(k) for k in inv} - have)
    base = old + new
    json.dump(base, open(IDS, 'w'), indent=0)
    print(len(base), 'ids ->', IDS, f'({len(new)} new)')
    return base


def inventory_maniax():
    """add the Maniax (Dante) takes of the e###m bundles to the inventory (the full scan predates the 'm' names)"""
    import UnityPy
    out = json.load(open(INV))
    n = 0
    for b in sorted(os.listdir(HD_PC)):
        if not re.fullmatch(r'e\d{3}m', b):
            continue
        for o in UnityPy.load(os.path.join(HD_PC, b)).objects:
            if o.type.name == 'AudioClip':
                nm = o.read().m_Name
                if CLIP.match(nm or '') and CLIP.match(nm).group(1).endswith('m'):
                    out[nm] = b; n += 1
    json.dump(out, open(INV, 'w'), indent=0, sort_keys=True)
    print(n, 'Maniax clips added ->', INV)


def inventory_in():
    """add the IN_ clips of the v0x* / vmane bundles (demons and NPCs voiced through the OverwriteTable)"""
    import UnityPy
    out = json.load(open(INV))
    n = 0
    extra = set()                                  # event bundles that also hold IN_ clips (e723, e800-e803)
    if os.path.exists(OVW + '.bundles'):
        extra = set(json.load(open(OVW + '.bundles')))
    for b in sorted(os.listdir(HD_PC)):
        dvl = re.fullmatch(r'dvl0x[0-9a-f]+', b) is not None      # boss bundles: their AI_MSG battle lines only
        if not (dvl or re.fullmatch(r'v0x[0-9a-f]+', b) or b in ('vmane', 'battle') or b in extra):   # battle: Ahriman
            continue
        for o in UnityPy.load(os.path.join(HD_PC, b)).objects:
            if o.type.name == 'AudioClip':
                nm = o.read().m_Name
                if CLIP.match(nm or '') and nm not in out and (not dvl or nm.startswith('AI_MSG')):
                    out[nm] = b; n += 1
    json.dump(out, open(INV, 'w'), indent=0, sort_keys=True)
    print(n, 'IN_ clips added ->', INV)


def overwrite():
    """HD's OverwriteTable (resources.assets, UTF-16 CSV: text asset, row id, clip bundle, clip, check id[, alternate
    bundle, clip, check]): the clip HD plays instead of the row's own -> work/voice/overwrite.json {bundle|ROW: CLIP}
    (bundle = HD text bundle, e800: the same row id can live in another table, MES_DATA_L0000 = level up in common).
    Check ids (-1 none, 8xxx = field) and alternates are ignored: the row only shows in that field anyway."""
    import UnityPy
    env = UnityPy.load(os.path.join(HD_PC, '..', '..', 'resources.assets'))
    for o in env.objects:
        if o.type.name == 'TextAsset' and o.read().m_Name == 'OverwriteTable':
            r = o.get_raw_data()
            n = int.from_bytes(r[:4], 'little'); off = (4 + n + 3) & ~3
            m = int.from_bytes(r[off:off + 4], 'little')
            text = r[off + 4:off + 4 + m].decode('utf-16-le')
            break
    out, bundles = {}, set()
    for line in text.splitlines():
        f = [x.strip() for x in line.split(',')]
        if line.startswith('//') or len(f) < 4 or not f[1] or not f[3]:
            continue
        out[f[0].lower() + '|' + f[1].upper()] = canon(f[3]) if CLIP.match(f[3]) else f[3].upper()
        bundles.add(f[2].lower())
    json.dump(out, open(OVW, 'w'), indent=0, sort_keys=True)
    json.dump(sorted(bundles), open(OVW + '.bundles', 'w'))
    print(len(out), 'rows ->', OVW)


def load_ids():
    return {b: i for i, b in enumerate(json.load(open(IDS)))}


def resample_mono(a, rate):
    """int16 frames (n, ch) at rate -> float mono at RATE"""
    x = a.astype(np.float64).mean(1)
    if rate == RATE:
        return x
    assert RATE == 22050
    assert rate == 44100, rate
    # half-band low-pass (windowed sinc, cutoff 10 kHz), then take every other sample
    t = np.arange(-63, 64)
    h = np.sinc(2 * 10000 / 44100 * t) * np.kaiser(len(t), 8.0)
    h /= h.sum()
    return np.convolve(x, h, 'same')[::2]


def _enc(pcm):
    s = np.clip(np.round(pcm), -32768, 32767).astype('<i2')
    s = np.concatenate([s, np.zeros((-len(s)) % 28, '<i2')])
    enc = subprocess.run([ADPCMENC], input=s.tobytes(), capture_output=True, check=True).stdout
    tail = bytearray(32)
    tail[1], tail[16 + 1] = 1, 7            # end frames as in MDD_*.ADB / STAFF.ADB
    return enc + bytes(tail)


def adb(pcm):
    """float mono at RATE -> stream file bytes. STEREO: the same channel twice, interleaved every 0x100 bytes
    (STAFF.ADB layout). The driver's mono path is broken (see module doc), so stereo is the default."""
    if STEREO:
        ch = _enc(pcm)
        ch += b'\0' * ((-len(ch)) % 0x100)
        data = b''.join(ch[i:i + 0x100] * 2 for i in range(0, len(ch), 0x100))
    else:
        data = _enc(pcm)
    data += b'\0' * ((-len(data)) % 0x400)
    hdr = bytearray(0x20)
    hdr[0] = 0x0B
    hdr[8:12] = b'APCM'
    hdr[0x10:0x14] = (len(data) // 2).to_bytes(4, 'little')
    hdr[0x14:0x18] = (0x100).to_bytes(4, 'little')
    hdr[0x18:0x1C] = b'\xff\xff\xff\xff'
    hdr[0x1C], hdr[0x1D], hdr[0x1E] = int(STEREO), RATES[RATE], 0
    return bytes(hdr) + data


def build(voice, gain=1.0, used=None):
    """encode into the cache work/voice/adb_<voice>[_g<gain>]/, then stage the used clips (all without a list)
    into work/out/voice_<voice>/dds3/sound/VO (emptied first)"""
    import UnityPy, shutil
    inv = json.load(open(INV))
    idmap = load_ids()
    real = {canon(k): k for k in inv if CLIP.match(k)}
    want = {}
    for base, n in idmap.items():
        key = base + ('_e' if voice == 'en' else '')
        if key in real:
            want[real[key]] = n
    cache = os.path.join(VDIR, f'adb_{voice}_{RATE // 1000}{"s" if STEREO else "m"}' + (f'_g{gain:g}' if gain != 1.0 else ''))
    os.makedirs(cache, exist_ok=True)
    encode({k: n for k, n in want.items() if used is None or CLIP.match(k).group(1).upper() in used}, inv, cache, gain)
    out = os.path.join(WORK, 'out', f'voice_{voice}', 'dds3', 'sound', 'VO')
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    n = size = 0
    for key, num in want.items():
        base = CLIP.match(key).group(1).upper()
        if used is not None and base not in used:
            continue
        fn = code_name(num)[0]
        shutil.copy(os.path.join(cache, fn), out)
        n += 1; size += os.path.getsize(os.path.join(out, fn))
    print(f'{n} clips staged ({size / 1048576:.1f} MiB) ->', out)


def encode(want, inv, out, gain):
    import UnityPy
    want = {k: n for k, n in want.items() if not os.path.exists(os.path.join(out, code_name(n)[0]))}
    by_bundle = {}
    for k in want:
        by_bundle.setdefault(inv[k], []).append(k)
    done = total = 0
    for b in sorted(by_bundle):
        names = set(by_bundle[b])
        for o in UnityPy.load(os.path.join(HD_PC, b)).objects:
            if o.type.name != 'AudioClip':
                continue
            c = o.read()
            if c.m_Name not in names:
                continue
            fn = os.path.join(out, code_name(want[c.m_Name])[0])
            for _, wav in c.samples.items():
                w = wave.open(io.BytesIO(wav))
                a = np.frombuffer(w.readframes(w.getnframes()), '<i2').reshape(-1, w.getnchannels())
                data = adb(resample_mono(a, w.getframerate()) * gain)
                open(fn + '.tmp', 'wb').write(data)
                for attempt in range(40):        # the file just written can be held briefly by AV scanning
                    try:
                        os.replace(fn + '.tmp', fn); break
                    except PermissionError:
                        time.sleep(0.25)
                else:
                    raise
                break
            total += os.path.getsize(fn)
            done += 1
        print(f'{b}: {len(names)}  ({done}/{len(want)}, {total / 1048576:.1f} MiB)', flush=True)
    print(done, 'clips encoded ->', out)


if __name__ == '__main__':
    cmd = sys.argv[1]
    if cmd == 'inventory':
        inventory()
    elif cmd == 'ids':
        ids()
    elif cmd == 'in':
        inventory_in()
    elif cmd == 'overwrite':
        overwrite()
    elif cmd == 'maniax':
        inventory_maniax()
    elif cmd == 'build':
        g = float(sys.argv[sys.argv.index('--gain') + 1]) if '--gain' in sys.argv else 1.0
        if '--mono' in sys.argv:
            STEREO = False
        if '--rate' in sys.argv:
            RATE = int(sys.argv[sys.argv.index('--rate') + 1])
        used = None
        if '--used' in sys.argv:
            used = set(open(sys.argv[sys.argv.index('--used') + 1]).read().split())
        build(sys.argv[2], g, used)
