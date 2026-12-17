"""Voice acting for movie cutscenes: mix HD's voice clips into the PS2 movie's own audio, and retime the subtitles.

HD's movies carry no voice: HD plays the clip of a message (clip name = its text page id, e.g. E727_L0001, '_e' =
English) when the event script opens that message over the movie. The PS2 event scripts show those messages from
parallel procedures timed from the movie's first frame (WAIT n, 30 per second), so the voice can simply be baked
into the movie audio at the same times. HD's own script (TextAsset eNNN.bf in the eNNN bundle) has the voiced
timings: WAIT(n) or NULL_019C(en, ja), a per-voice-language wait (first value English, second Japanese; the second
matches the original PS2 timing).

PS2 audio (IPS 'APCM' chunk at 0x20: total size, per-channel size at 0x30, interleave 0x100 at 0x34): SPU-ADPCM
stereo 44100 Hz, the two channels interleaved every 0x100 bytes, spread over the movie's audio blocks. The audio is
decoded, the clips added, then re-encoded with adpcmenc (bit exact where nothing changed); frame flags are copied.

Subtitles: the event's timed procedures are regenerated from the cues (one procedure per message, start time = the
voice cue, shown until the speech ends), window positions kept from the PS2 script.

usage: voice.py ORIGINAL.iso EVENT [--text es] [--voice en|ja] [--gain 1.0]
  -> work/out/movie_voice_<voice>/<MOVIE>.IPS     (for isopatch --movies)
  -> work/out/<text>/src|dds3/event/.../eNNN.bf   (run after hd2ps2 <text>, which would overwrite the .flow)
"""
import os, re, sys, struct, shutil, subprocess, wave
import numpy as np
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from movie import Iso, read_movie, split_ips, HD_PC, WORK
import hd2ps2

HERE = os.path.dirname(os.path.abspath(__file__))
ADPCMENC = os.path.join(HERE, 'adpcmenc', 'adpcmenc.exe')
ASC = hd2ps2.ASC
FPS, RATE = 30, 44100
GAP = 6                      # frames of silence kept between two lines when HD's cues would overlap

# event -> PS2 movie it plays (MOVIE_PLAY index in the event script)
MOVIE_EVENTS = {
    727: 'E727.IPS',
    617: 'E617.IPS',
}
# events where only some messages run over the movie (the rest play before it, live through voicehook): only these
# are mixed in, their voice code is removed from the page (no live stream may run during a movie: the EE locks up),
# and the script keeps its own timing (HD's is the same). e617: the boy's last line over the Magatama movie.
MOVIE_LINES = {
    617: ('MSG_030_1',),
}

F = [(0, 0), (60, 0), (115, -52), (98, -55), (122, -60)]


# ---------------------------------------------------------------- SPU-ADPCM
def adpcm_decode(buf):
    n = len(buf) // 16
    out = np.zeros(n * 28, np.int64)
    h1 = h2 = 0
    o = 0
    for i in range(0, n * 16, 16):
        sh = buf[i] & 15
        f0, f1 = F[min(buf[i] >> 4, 4)]
        for j in range(28):
            b = buf[i + 2 + (j >> 1)]
            v = (b >> 4) if j & 1 else (b & 15)
            if v >= 8:
                v -= 16
            s = ((v << 12) >> sh) + ((h1 * f0 + h2 * f1 + 32) >> 6)
            s = -32768 if s < -32768 else 32767 if s > 32767 else s
            h2, h1 = h1, s
            out[o] = s
            o += 1
    return out


def adpcm_encode(x):
    pcm = np.clip(np.round(x), -32768, 32767).astype('<i2').tobytes()
    r = subprocess.run([ADPCMENC], input=pcm, capture_output=True, check=True)
    return r.stdout


def ips_audio(d):
    assert d[0x28:0x2c] == b'APCM'
    per_ch, il = struct.unpack_from('<II', d, 0x30)
    P, aud, _ = split_ips(d)
    A = bytearray(b''.join(d[o:o + P] for o in aud))
    return (P, aud), A, per_ch, il


def deinterleave(A, per_ch, il):
    L = b''.join(A[i:i + il] for i in range(0, 2 * per_ch, 2 * il))
    R = b''.join(A[i + il:i + 2 * il] for i in range(0, 2 * per_ch, 2 * il))
    return L, R


# ---------------------------------------------------------------- HD side
def hd_bundle(ev):
    import UnityPy
    return UnityPy.load(os.path.join(HD_PC, f'e{ev:03d}'))


def hd_script(ev, outdir):
    """extract and decompile HD's eNNN.bf -> (flow text, msg text)"""
    flow = os.path.join(outdir, f'hd_e{ev:03d}.flow')
    if not os.path.exists(flow):
        for o in hd_bundle(ev).objects:
            if o.type.name == 'TextAsset':
                r = o.get_raw_data()
                n = struct.unpack_from('<I', r, 0)[0]
                off = (4 + n + 3) & ~3
                m = struct.unpack_from('<I', r, off)[0]
                bf = os.path.join(outdir, f'hd_e{ev:03d}.bf')
                open(bf, 'wb').write(r[off + 4:off + 4 + m])
                subprocess.run([ASC, '-Decompile', '-In', bf, '-Library', 'SMT3', '-Out', flow],
                               capture_output=True, cwd=outdir)
    return (open(flow, encoding='utf-8-sig').read(),
            open(os.path.join(outdir, f'hd_e{ev:03d}.msg'), encoding='utf-8-sig').read())


def hd_clips(ev, outdir):
    have = {f[:-4] for f in os.listdir(outdir) if f.endswith('.wav')}
    if not any(h.startswith('E') for h in have):
        for o in hd_bundle(ev).objects:
            if o.type.name == 'AudioClip':
                c = o.read()
                for _, b in c.samples.items():
                    open(os.path.join(outdir, c.m_Name + '.wav'), 'wb').write(b)
                    have.add(c.m_Name)
    return have


def read_wav(path):
    w = wave.open(path)
    assert w.getframerate() == RATE and w.getsampwidth() == 2
    a = np.frombuffer(w.readframes(w.getnframes()), '<i2').astype(np.float64)
    a = a.reshape(-1, w.getnchannels())
    return a if a.shape[1] == 2 else np.repeat(a, 2, 1)


def speech_span(a, thr=500):
    m = np.abs(a).max(1)
    hot = np.nonzero(m > thr)[0]
    return (hot[0] / RATE, hot[-1] / RATE) if len(hot) else (0.0, 0.0)


def procs(flow):
    """-> [(name, body lines)] in file order"""
    out = []
    for m in re.finditer(r'^void (\w+)\(\)\s*\{(.*?)^\}', flow, re.S | re.M):
        out.append((m.group(1), m.group(2).splitlines()))
    return out


def hd_cues(flow, voice):
    """timed procedures of HD's script -> {MSG name: start frame} (from the movie's first frame)"""
    cues = {}
    for name, body in procs(flow)[1:]:
        t, push = 0, []
        for line in body:
            line = line.strip()
            if m := re.match(r'WAIT\((\d+)\);', line):
                t += int(m.group(1))
            elif m := re.match(r'__push\((\d+)\);', line):
                push.append(int(m.group(1)))
            elif line.startswith('NULL_019C('):
                t += push[0] if voice == 'en' else push[1]
                push = []
            elif m := re.match(r'MSG\((\w+)\);', line):
                cues.setdefault(m.group(1), t)
                break
    return cues


def hd_pages(msg):
    """HD msg script -> {MSG name: text page id}"""
    return {m.group(1): m.group(2) for m in re.finditer(r'\[msg (\w+)[^\n]*\]\n[^\n]*?<(\w+_L\d{4})>', msg)}


# ---------------------------------------------------------------- PS2 script
def ps2_positions(flow):
    """MSG name -> its MSG_SET_POS_SCR line in the PS2 timed procedures (if any)"""
    pos = {}
    for _, body in procs(flow)[1:]:
        cur = None
        for line in body:
            s = line.strip()
            if s.startswith('MSG_SET_POS_SCR('):
                cur = s
            elif m := re.match(r'MSG\((\w+)\);', s):
                if cur:
                    pos[m.group(1)] = cur
                cur = None
    return pos


def page_chars(msg_text, name):
    m = re.search(r'\[msg ' + re.escape(name) + r'\b[^\n]*\]\n(.*?)(?=\n\[msg |\n\[sel |\Z)', msg_text, re.S)
    t = re.sub(r'\[x 0x8. 0x..\]', 'a', m.group(1)) if m else ''
    return len(re.sub(r'\[[^\]]*\]', '', t))


def retime_flow(flow, msg_text, ev, lines):
    """lines: [(MSG name, start frame, end frame)] sorted -> new flow text (main + one procedure per line)"""
    ps = procs(flow)
    main_name, main_body = ps[0]
    pos = ps2_positions(flow)
    out_main, done = [], False
    for l in main_body:
        if l.strip().startswith('SCR_RUN('):
            if not done:
                ind = l[:len(l) - len(l.lstrip())]
                out_main += [f'{ind}SCR_RUN({k + 1}, 0);' for k in range(len(lines))]
                done = True
            continue
        out_main.append(l)
    text = ['import("e%03d.bf.msg");' % ev, '', f'void {main_name}()', '{'] + out_main + ['}', '']
    for k, (name, start, end) in enumerate(lines):
        typing = page_chars(msg_text, name)            # ~1 frame per character before MSG returns
        nxt = lines[k + 1][1] if k + 1 < len(lines) else 10 ** 6
        hold = max(35, min(end - start - typing, nxt - start - typing - 10))
        body = [f'WAIT({start});', 'MSG_WND_TYPE_ALPHA(1, 20);']
        if name in pos:
            body.append(pos[name])
        body += ['MSG_WND_DSP();', f'MSG({name});', f'WAIT({hold});', 'MSG_WND_CLS();']
        text += [f'void e{ev:03d}_v{k + 1:02d}()', '{'] + ['    ' + b for b in body] + ['}', '']
    return '\n'.join(text)


# ---------------------------------------------------------------- main
def build(iso, ev, text_lang, voice, gain):
    movie = MOVIE_EVENTS[ev]
    vdir = os.path.join(WORK, 'voice', f'e{ev:03d}')
    os.makedirs(vdir, exist_ok=True)
    hd_flow, hd_msg = hd_script(ev, vdir)
    have = hd_clips(ev, vdir)
    cues, pages = hd_cues(hd_flow, voice), hd_pages(hd_msg)
    only = MOVIE_LINES.get(ev)
    if only:
        cues = {k: v for k, v in cues.items() if k in only}
        assert set(cues) == set(only), (sorted(cues), only)

    # cue list in time order; a line that would start before the previous one's speech ends waits for it
    lines, prev_end = [], -10 ** 6
    for name, t in sorted(cues.items(), key=lambda kv: kv[1]):
        clip = pages.get(name, '') + ('_e' if voice == 'en' else '')
        if clip not in have:
            print(f'  {name}: no clip {clip}, subtitle only at {t}')
            lines.append((name, t, t + 90, None))
            continue
        a = read_wav(os.path.join(vdir, clip + '.wav'))
        s0, s1 = speech_span(a)
        start = max(t, prev_end + GAP)
        end = start + int(np.ceil(s1 * FPS))
        print(f'  {name}: {clip} HD cue {t} -> {start}..{end} ({s1:.2f} s speech)')
        lines.append((name, start, end, a))
        prev_end = end

    # audio
    d = read_movie(iso, movie)
    aud, A, per_ch, il = ips_audio(d)
    Lb, Rb = deinterleave(A, per_ch, il)
    ch = [adpcm_decode(Lb).astype(np.float64), adpcm_decode(Rb).astype(np.float64)]
    n = len(ch[0])
    voice_track = np.zeros((n, 2))
    for name, start, end, a in lines:
        if a is None:
            continue
        p = int(round(start / FPS * RATE))
        m = min(len(a), n - p)
        voice_track[p:p + m] += a[:m] * gain
    mix = np.stack(ch, 1) + voice_track
    peak = np.abs(mix).max()
    if peak > 32767:                     # duck the whole mix just enough to stay unclipped
        mix *= 32767 / peak
    print(f'  mix peak {peak:.0f} ({"scaled" if peak > 32767 else "no clipping"})')
    enc = [adpcm_encode(mix[:, c]) for c in (0, 1)]
    for c in (0, 1):
        assert len(enc[c]) >= len(Lb), (len(enc[c]), len(Lb))
    # write back: interleave, keep original flag bytes
    newA = bytearray(A)
    for c, src in enumerate((Lb, Rb)):
        e = bytearray(enc[c][:len(src)])
        e[1::16] = src[1::16]
        for k, i in enumerate(range(0, 2 * per_ch, 2 * il)):
            newA[i + c * il:i + c * il + il] = e[k * il:(k + 1) * il]
    out = bytearray(d)
    P, offs = aud
    for k, o in enumerate(offs):
        out[o:o + P] = newA[k * P:(k + 1) * P]
    _, a2, v2 = split_ips(bytes(out))
    _, _, v1 = split_ips(d)
    assert a2 == offs and len(out) == len(d) and all(out[o:o + P] == d[o:o + P] for o in v1), 'video touched'
    odir = os.path.join(WORK, 'out', f'movie_voice_{voice}')
    os.makedirs(odir, exist_ok=True)
    open(os.path.join(odir, movie), 'wb').write(out)
    print(f'{movie}: {len([l for l in lines if l[3] is not None])} clips mixed -> {odir}')

    # subtitles
    grp = ev // 10 * 10
    rel = f'event/e{grp:03d}/e{ev:03d}/scr/e{ev:03d}.bf'
    src = os.path.join(WORK, 'out', text_lang, 'src')
    msg_path = os.path.join(src, rel + '.msg')
    if not os.path.exists(msg_path):                 # hd2ps2 left the event as it was (--keep-text): start from PS2's
        sdir = os.path.join(WORK, 'ps2', 'src', os.path.dirname(rel))
        os.makedirs(os.path.dirname(msg_path), exist_ok=True)
        for f in os.listdir(sdir):
            if f.startswith(os.path.basename(rel)) and not f.endswith('.log'):
                shutil.copy(os.path.join(sdir, f), os.path.dirname(msg_path))
    if only:
        # the mixed lines lose their live voice code; flow untouched
        t = open(msg_path, encoding='utf-8-sig').read()
        for nm in only:
            m = re.search(r'(\[msg ' + re.escape(nm) + r'\b[^\n]*\]\n)(.*?)(?=\n\[msg |\n\[sel |\Z)', t, re.S)
            assert m, nm
            t = t[:m.start(2)] + re.sub(r'\[f 0 2[56] \d+\]', '', m.group(2)) + t[m.end(2):]
        open(msg_path, 'w', encoding='utf-8').write(t)
    else:
        ps2_flow = open(os.path.join(WORK, 'ps2', 'decomp', rel + '.flow'), encoding='utf-8-sig').read()
        new = retime_flow(ps2_flow, open(msg_path, encoding='utf-8-sig').read(), ev,
                          [(nm, s, e) for nm, s, e, _ in lines])
        open(os.path.join(src, rel + '.flow'), 'w', encoding='utf-8').write(new)
    ok, log = hd2ps2.compile_one(src, rel, os.path.join(WORK, 'out', text_lang, 'dds3'))
    if not ok:
        raise SystemExit('flow compile failed:\n' + log[-2000:])
    print(f'{rel}: ' + ('voice codes removed from ' + ', '.join(only) if only else 'subtitles retimed') + f' ({text_lang})')


def main():
    iso = Iso(sys.argv[1])
    ev = int(sys.argv[2])
    arg = lambda k, dflt: sys.argv[sys.argv.index(k) + 1] if k in sys.argv else dflt
    build(iso, ev, arg('--text', 'es'), arg('--voice', 'en'), float(arg('--gain', '1.0')))


if __name__ == '__main__':
    main()
