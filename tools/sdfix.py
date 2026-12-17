"""Fix mono ADPCM streaming in the game's IOP sound driver, USERIRX/SDFSDMAN.IRX (same size, patched in place).

The stream refill (.text 0x49bc) reads 0x200 bytes into an IOP double buffer, then rewrites the SPU loop flags
of every 16-byte frame before the block goes to the 3-slot SPU ring (0x4780). The flag loop (0x4af8-0x4b94)
always walks two pointers 0x100 apart (stereo layout: 0x100 left, 0x100 right). Mono (header byte 0x1C = 0)
only shortens the count to 0x1f, so the second pointer:
  - puts loop-start (6) on frame 16 of ring slot 0, so the voice loops back to slot0+0x100, never reaches the
    IRQ address at slot 0's start, and refills get missed (heard as choppy voice);
  - writes flags up to 0xF0 bytes past the end of the IOP buffer.
Patch (no relocations in 0x4b34-0x4b4c; the lui/lb pair at 0x4b2c/0x4b30 is untouched):
  4b34 move a0,a1 / 4b38 beqz v0,4b50 / 4b3c li a2,0x1f / 4b40 li a2,0xf / 4b44 addiu a0,a1,0x100 / nop / nop
Mono: both pointers are the same in-block frame (frame 16's stray 6 gets overwritten with 2). Stereo: unchanged.
The loop pre-check removed at 0x4b44 was always true (v1 <= 1 < a2).

usage: sdfix.py IN.IRX OUT.IRX     (isopatch.py --sdfix applies it straight from the original ISO)
"""
import struct
import sys

TEXT = 0xa0                     # .text file offset in SDFSDMAN.IRX (US SLUS-209.11)
SIZE = 39981
ORIG = [0x00000000, 0x10400002, 0x2406001f, 0x2406000f, 0x0066102a, 0x10400009, 0x00000000]
NEW = [0x00a02021, 0x10400005, 0x2406001f, 0x2406000f, 0x24a40100, 0x00000000, 0x00000000]
AT = 0x4b34
PATH = ('USERIRX', 'SDFSDMAN.IRX')


def patch(data: bytes) -> bytes:
    assert len(data) == SIZE, f'SDFSDMAN.IRX: unexpected size {len(data)}'
    cur = list(struct.unpack_from('<7I', data, TEXT + AT))
    if cur == NEW:
        return bytes(data)
    assert cur == ORIG, 'SDFSDMAN.IRX: unexpected code at 0x4b34 (not the US driver?)'
    out = bytearray(data)
    struct.pack_into('<7I', out, TEXT + AT, *NEW)
    return bytes(out)


if __name__ == '__main__':
    src, dst = sys.argv[1:3]
    open(dst, 'wb').write(patch(open(src, 'rb').read()))
    print('patched', dst)
