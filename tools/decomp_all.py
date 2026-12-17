"""Decompile every PS2 .bf/.bmd under work/ps2/dds3 with AtlusScriptCompiler (SMT3 library)."""
import os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
WORK = os.path.join(HERE, '..', 'work')
ASC = os.path.join(WORK, 'tools', 'AtlusScriptTools-win-x64', 'AtlusScriptCompiler.exe')
SRC = os.path.join(WORK, 'ps2', 'dds3')
DST = os.path.join(WORK, 'ps2', os.environ.get('DECOMP_DIR', 'decomp'))
MATCH = ['-Matching'] if os.environ.get('MATCHING') else []


def job(rel):
    src = os.path.join(SRC, rel)
    base = os.path.join(DST, rel)
    os.makedirs(os.path.dirname(base), exist_ok=True)
    ext = rel.rsplit('.', 1)[1].lower()
    out = base + ('.flow' if ext == 'bf' else '.msg')
    if os.path.exists(out):
        return rel, 0, ''
    r = subprocess.run([ASC, '-Decompile', *MATCH, '-In', src, '-Library', 'SMT3', '-Out', out],
                       capture_output=True, cwd=os.path.dirname(base))
    txt = r.stdout.replace(b'\x00', b'').decode('utf-8', 'replace')
    ok = 'successfully' in txt
    if not ok and os.path.exists(out):
        os.remove(out)                               # no half-written output left to look done on a retry
    return rel, 0 if ok else 1, '' if ok else txt[-400:]


if __name__ == '__main__':
    rels = []
    for root, _, files in os.walk(SRC):
        for f in files:
            if f.lower().endswith(('.bf', '.bmd')):
                rels.append(os.path.relpath(os.path.join(root, f), SRC))
    with ThreadPoolExecutor(int(os.environ.get('JOBS', '8'))) as ex:
        bad = [rel for rel, rc, _ in ex.map(job, rels) if rc]
    # the compiler writes its log to the cwd: files of one folder decompiled at once can collide. Retry one by one
    fails = 0
    for rel in bad:
        for _ in range(3):
            rel, rc, err = job(rel)
            if not rc:
                break
        if rc:
            fails += 1
            print('FAIL', rel, err.replace('\n', ' ')[-300:])
    print(len(rels), 'files,', len(bad), 'retried,', fails, 'failed')
    if fails:
        sys.exit(1)
