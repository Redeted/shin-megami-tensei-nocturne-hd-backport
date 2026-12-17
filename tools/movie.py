"""Replace the PS2 movies (MOVIE/*.IPS on the disc) with the HD remaster's.

PS2 container (.IPS, 'IPS0'), worked out from E616.IPS:
  0x00 u32 0x0c, u32 total size, 'IPS0', u32 0
  0x10 u8 0, u8 fps (30), u8 0, u8 channels (2), u32 sample rate (44100), u32 header size, u32 packet size
  0x20 audio chunk: u32 0x0b, u32 size, 'APCM', ... (SPU-ADPCM, stereo)
  0x40 bitmap, one bit per packet after the header (LSB first): 1 = audio packet, 0 = video packet
  The rest of the file is packets (0x1000; the header is 0x1000 or 0x800, see split_ips). The video blocks, joined in order, are one IPU stream ('ipum', 512x448,
  one MPEG-2 intra picture per frame, see ipuenc/ipuenc.go); the audio blocks the ADPCM stream.

HD: StreamingAssets/PC/m<id> asset bundles hold one VideoClip each (WMV3 1920x1080 30 fps, same frame count).
The picture is the original 4:3 frame in the middle with blurred filler at the sides: a 1448x1080 crop at x=236
matches the PS2 frame (fit on several shots; scene cuts line up frame for frame). The box's outer ~24 px each side
are feathered into the filler (grey bands on white frames), so the crop stays inside them: 1392x1044 at (264,18),
4:3, a ~3% zoom. HD regraded some scenes
(more contrast, brighter highlights) and took the cross off the hospital sign (E616); that is kept.

The rebuilt movie keeps the header, the bitmap and every audio block of the original byte for byte, and fills the
video blocks with the new IPU stream (zero padded). ipuenc keeps every frame's cumulative size at or under the
original's, so the video never falls behind the audio blocks it was interleaved with.

usage: movie.py ORIGINAL.iso [NAME ...]        (default: every movie in MOVIES)
       -> work/out/movie/<NAME>.IPS, for isopatch --movies work/out/movie
"""
import os, sys, struct, subprocess, tempfile
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from dds3 import Iso, SECTOR

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, '..', 'work')
from paths import HD_PC
FFMPEG = os.environ.get('FFMPEG', os.path.expandvars(r'%LOCALAPPDATA%\universal-modder\ffmpeg\bin\ffmpeg.exe'))
IPUENC = os.path.join(HERE, 'ipuenc', 'ipuenc.exe')
CROP = 'crop=1392:1044:264:18'   # inside the 4:3 box (x 240-1680) and its 24 px feathered sides
BLK = 0x1000

# PS2 movie -> HD bundle (the VideoClip inside). Only the ones checked against the PS2 frames are listed.
MOVIES = {
    'E616.IPS': 'm616',      # prologue end (Conception)
    'E616_M.IPS': 'm616m',   # same movie, other rooftop figures (frames ~1214-1400)
}


def movie_dir(iso):
    lba, size, _ = iso.entry('MOVIE')
    return iso._dir(lba, size)


def read_movie(iso, name):
    lba, size, _ = movie_dir(iso)[name]
    iso.f.seek(lba * SECTOR)
    return iso.f.read(size)


def split_ips(d):
    """-> (packet size, audio packet offsets, video packet offsets)

    Header 0x18 = header size, 0x1c = packet size: 0x1000/0x1000 (E616, E727, DDS, TITLE*) or 0x800/0x1000 (E617,
    E658, E673_020, E674, E676, E684-E688, E804*, MENU, PEEPHOLE). One bitmap bit per packet after the header."""
    assert d[8:12] == b'IPS0' and struct.unpack_from('<I', d, 4)[0] == len(d), 'not an IPS0 movie'
    hdr, pkt = struct.unpack_from('<II', d, 0x18)
    n = (len(d) - hdr) // pkt
    assert hdr + n * pkt == len(d), (hdr, pkt, len(d))
    bm = d[0x40:0x40 + (n + 7) // 8]
    aud = [hdr + i * pkt for i in range(n) if bm[i >> 3] >> (i & 7) & 1]
    sa = set(aud)
    return pkt, aud, [hdr + i * pkt for i in range(n) if hdr + i * pkt not in sa]


def ipu_frames(v):
    """IPU stream -> list of frame sizes (each frame ends with 00 00 01 B0)"""
    magic, _, w, h, nf = struct.unpack_from('<4sIHHI', v, 0)
    assert magic == b'ipum'
    sizes, i = [], 16
    for _ in range(nf):
        j = v.index(b'\x00\x00\x01\xb0', i)
        sizes.append(j + 4 - i)
        i = j + 4
    return (w, h, nf), sizes


def hd_video(bundle, dst):
    import UnityPy
    env = UnityPy.load(os.path.join(HD_PC, bundle))
    for o in env.objects:
        if o.type.name != 'VideoClip':
            continue
        r = o.read().m_ExternalResources
        name = r.m_Source.split('/')[-1]
        for bf in env.files.values():
            data = getattr(bf, 'files', {}).get(name)
            if data is not None:
                data.seek(r.m_Offset)
                with open(dst, 'wb') as w:
                    w.write(data.read_bytes(r.m_Size))
                return
    raise SystemExit(f'no VideoClip in {bundle}')


def build(iso, name, bundle, outdir, tmp):
    d = read_movie(iso, name)
    P, aud, vid = split_ips(d)
    v = b''.join(d[o:o + P] for o in vid)
    (w, h, nf), sizes = ipu_frames(v)
    src = os.path.join(tmp, bundle + '.wmv')
    if not os.path.exists(src):
        hd_video(bundle, src)
    sz_path = os.path.join(tmp, name + '.sizes')
    open(sz_path, 'w').write('\n'.join(map(str, sizes)))
    new_path = os.path.join(tmp, name + '.ipu')
    min_path = os.path.join(tmp, name + '.minsizes')

    def run(args):
        ff = subprocess.Popen([FFMPEG, '-hide_banner', '-v', 'error', '-i', src, '-frames:v', str(nf), '-vf',
                               f'{CROP},scale={w}:{h}:flags=lanczos,format=yuv420p', '-f', 'rawvideo',
                               '-pix_fmt', 'yuv420p', '-'], stdout=subprocess.PIPE)
        enc = subprocess.run([IPUENC, '-w', str(w), '-h', str(h), '-n', str(nf), '-sizes', sz_path] + args,
                             stdin=ff.stdout, stderr=subprocess.PIPE, text=True)
        ff.stdout.close()
        ff.wait()
        if enc.returncode or ff.returncode:
            raise SystemExit(f'{name}: encode failed\n{enc.stderr}')
        return enc.stderr.strip().splitlines()[-1]

    run(['-pass1', min_path])
    print(' ', run(['-minsizes', min_path, '-o', new_path]))
    nv = open(new_path, 'rb').read()
    (_, _, nf2), _ = ipu_frames(nv)
    assert nf2 == nf, f'{name}: {nf2} frames encoded, {nf} expected'
    room = len(vid) * P
    assert len(nv) <= room, f'{name}: new video {len(nv)} > room {room}'
    nv += b'\0' * (room - len(nv))
    out = bytearray(d)
    for k, o in enumerate(vid):
        out[o:o + P] = nv[k * P:(k + 1) * P]
    # round trip: same audio packets, video stream reads back
    _, a2, v2 = split_ips(bytes(out))
    assert a2 == aud and all(out[o:o + P] == d[o:o + P] for o in aud)
    os.makedirs(outdir, exist_ok=True)
    open(os.path.join(outdir, name), 'wb').write(out)
    print(f'{name}: {nf} frames {w}x{h}, video {len(v)} -> {len(nv.rstrip(bytes(1)))} bytes, '
          f'{len(aud)} audio blocks kept, {len(out)} bytes')


def main():
    iso = Iso(sys.argv[1])
    names = [a.upper() for a in sys.argv[2:]] or list(MOVIES)
    outdir = os.path.join(WORK, 'out', 'movie')
    tmp = os.path.join(WORK, 'movie_cache')
    os.makedirs(tmp, exist_ok=True)
    for n in names:
        build(iso, n, MOVIES[n], outdir, tmp)


if __name__ == '__main__':
    main()
