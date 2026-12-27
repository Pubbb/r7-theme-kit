"""Turns pictures, colours and texts from a theme's theme.py into data the engine can draw.

In theme.py:   def art(a): ...   where `a` is an Art object. Every name becomes a constant in theme.rs.
    a.colour('ACCENT', (255, 80, 40))
    a.text('S_TITLE', 'HELLO')                       letters: A-Z 0-9 . : - / + % !
    a.image('SKY', picture_or_file)                  176 wide, up to 60 lines, reduced to 16 colours
    a.palette('SKY_RED', colours)                    16 other colours for that picture
    a.sprites('CAR', [small, ..., big])              transparent pictures, one shared set of 15 colours
    a.table8('NAME', numbers) / a.table16(...)       number tables, read with r8() / r16()
"""
import struct
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from targets import NU

FONT = {c: v.split() for c, v in {
    'A': '0E 11 11 1F 11 11 11', 'B': '1E 11 11 1E 11 11 1E', 'C': '0F 10 10 10 10 10 0F', 'D': '1E 11 11 11 11 11 1E',
    'E': '1F 10 10 1E 10 10 1F', 'F': '1F 10 10 1E 10 10 10', 'G': '0F 10 10 13 11 11 0F', 'H': '11 11 11 1F 11 11 11',
    'I': '0E 04 04 04 04 04 0E', 'J': '01 01 01 01 11 11 0E', 'K': '11 12 14 18 14 12 11', 'L': '10 10 10 10 10 10 1F',
    'M': '11 1B 15 15 11 11 11', 'N': '11 19 19 15 13 13 11', 'O': '0E 11 11 11 11 11 0E', 'P': '1E 11 11 1E 10 10 10',
    'Q': '0E 11 11 11 15 12 0D', 'R': '1E 11 11 1E 14 12 11', 'S': '0F 10 10 0E 01 01 1E', 'T': '1F 04 04 04 04 04 04',
    'U': '11 11 11 11 11 11 0E', 'V': '11 11 11 11 0A 0A 04', 'W': '11 11 11 15 15 1B 11', 'X': '11 11 0A 04 0A 11 11',
    'Y': '11 11 0A 04 04 04 04', 'Z': '1F 01 02 04 08 10 1F', '0': '0E 11 13 15 19 11 0E', '1': '04 0C 04 04 04 04 0E',
    '2': '0E 11 01 06 08 10 1F', '3': '1E 01 01 0E 01 01 1E', '4': '12 12 12 1F 02 02 02', '5': '1F 10 10 1E 01 01 1E',
    '6': '0E 10 10 1E 11 11 0E', '7': '1F 01 02 04 04 08 08', '8': '0E 11 11 0E 11 11 0E', '9': '0E 11 11 0F 01 01 0E',
    ':': '00 04 04 00 04 04 00', '.': '00 00 00 00 00 0C 0C', '-': '00 00 00 0E 00 00 00', '/': '01 02 02 04 08 08 10',
    '+': '00 04 04 1F 04 04 00', '%': '18 19 02 04 08 13 03', '!': '04 04 04 04 04 00 04'}.items()}
BANDS = ('X', 'K', 'KA', 'POP', '', 'MRCD', 'RT3', 'RT4')
DIRECTIONS = ('FRONT', 'REAR', 'SIDE')
COMPASS = ('N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW')
MODES = ('HWY', 'CITY', 'ADV')
STATUS = ('MUTED', 'MUTED', 'Q-RIDE', 'MUTE MEM', 'MUTED', 'Q-RIDE', 'MUTED', 'MUTED', 'AUTO MEM', 'BLOCKED')
GUNS = ('LTI 20/20', 'LTI 20/20', 'STALKER', 'RIEGL', 'LASER ALLY', 'KUSTOM', 'ATLANTA', 'KUSTOM', 'LAVEG', 'SL700', 'SCS-102', 'TRAFFIPAT',
        'TRUSPEED S', 'STEALTH', 'LASER ALLY', 'TRUCAM', 'XLR', 'DRAGON C', 'DRAGON F', 'DRAGON C', 'POLISCAN')
BAND_COLOURS = {'X': (60, 235, 110), 'K': (255, 176, 32), 'KA': (255, 60, 50), 'POP': (255, 176, 32), 'MRCD': (255, 120, 40),
                'RT3': (255, 120, 40), 'RT4': (255, 120, 40), '': (0, 0, 0)}


def c565(c):
    r, g, b = (int(max(0, min(255, v))) for v in c[:3])
    return (r >> 3) << 11 | (g >> 2) << 5 | b >> 3


def glyph(ch):
    return np.array([[int(v, 16) >> (4 - i) & 1 for i in range(5)] for v in FONT.get(ch, ['00'] * 7)], bool)


def to_rgba(im):
    return (Image.open(im) if isinstance(im, (str, Path)) else im).convert('RGBA')


def reduce(ims, n):
    """Common set of up to n colours for these pictures. Returns (colours, [index arrays with -1 = transparent])."""
    arr = [np.asarray(to_rgba(im)).astype(int) for im in ims]
    solid = np.concatenate([a[a[..., 3] > 127][:, :3] for a in arr])
    cols = sorted({tuple(c) for c in solid.tolist()})
    if len(cols) > n:
        q = Image.fromarray(solid.astype(np.uint8)[None]).quantize(n, Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        cols = sorted({tuple(c) for c in np.array(q.getpalette()[:3 * n]).reshape(-1, 3).tolist()})
    pal = np.array(cols, float)
    out = []
    for a in arr:
        d = ((a[..., None, :3] - pal) ** 2 * (.3, .5, .2)).sum(-1)
        out.append(np.where(a[..., 3] > 127, d.argmin(-1), -1))
    return cols, out


class Art:
    def __init__(self, base, folder='.'):
        self.base, self.folder, self.b, self.names, self.const = base, Path(folder), bytearray(), {}, {}
        self.sizes = {}

    # -- for themes --
    def colour(self, name, rgb):
        self.const[name] = c565(rgb)

    def number(self, name, value):
        self.const[name] = int(value)

    def text(self, name, text):
        bad = [c for c in text if c not in FONT and c != ' ']
        assert not bad, '%s: no letter for %s (use A-Z 0-9 . : - / + %% !)' % (name, bad)
        return self._add(name, text.encode() + b'\0')

    def image(self, name, im):
        im = self._open(im)
        assert im.width == 176 and im.height <= 60, '%s is %dx%d; pictures must be 176 wide and up to 60 high' % (name, *im.size)
        flat = Image.new('RGBA', im.size, (0, 0, 0, 255))
        flat.alpha_composite(im)
        cols, (idx,) = reduce([flat], 16)
        self._add(name, self._pal(cols) + (idx[:, ::2] << 4 | idx[:, 1::2]).astype(np.uint8).tobytes(), 4)
        return cols

    def palette(self, name, cols):
        self._add(name, self._pal(cols), 4)

    def sprites(self, name, ims):
        ims = [self._open(i) for i in ims]
        cols, idx = reduce(ims, 15)
        pal = self._add(None, self._pal([(0, 0, 0)] + cols), 4)
        table = b''
        for i in idx:
            h, w = i.shape
            assert w <= 176 and h <= 60, '%s: a sprite is %dx%d, larger than the screen' % (name, w, h)
            i = np.pad(i + 1, ((0, 0), (0, w % 2))).astype(np.uint8)
            table += struct.pack('<IIBBH', self._add(None, (i[:, ::2] << 4 | i[:, 1::2]).tobytes()), pal, w, h, 0)
        return self._add(name, table, 4)

    def table8(self, name, values):
        self._add(name, bytes(int(x) for x in values))

    def table16(self, name, values):
        self._add(name, struct.pack('<%dH' % len(values), *(int(x) for x in values)), 4)

    # -- internal --
    def _open(self, im):
        return to_rgba(self.folder / im if isinstance(im, str) else im)

    def _pal(self, cols):
        assert len(cols) <= 16, 'more than 16 colours'
        return struct.pack('<16H', *([c565(c) for c in cols] + [0] * (16 - len(cols))))

    def _add(self, name, data, align=1):
        while (self.base + len(self.b)) % align:
            self.b.append(0)
        at = self.base + len(self.b)
        self.b += data
        if name:
            assert name not in self.names and name not in self.const, name + ' is used twice'
            self.names[name] = at
            self.sizes[name] = len(data)
        return at

    def rust(self):
        return ''.join('const %s: i32 = 0x%x;\n' % kv for kv in self.const.items()) + ''.join('const %s: u32 = 0x%x;\n' % kv for kv in self.names.items())


def common(a, band_colours, target=NU):
    """Letters, symbols and texts every theme can use. LABELS points at the band labels inside the owner's firmware."""
    a._add('FONT5', bytes(int(x, 16) for c in range(32, 91) for x in FONT.get(chr(c), ['00'] * 7)))
    a._add('FMT_ROWS', bytes([7, 16, 26, 20, 15, 3, 13, 13, 21, 24, 14]))
    up = np.zeros((15, 17), bool)
    for i in range(8):
        up[i, 8 - i:9 + i] = True
    up[7:15, 6:11] = True
    side = np.zeros((15, 17), bool)
    for i in range(6):
        side[7 - i:8 + i, i] = side[7 - i:8 + i, 16 - i] = True
    side[5:10, 5:12] = True
    a._add('ARROWS', b''.join(struct.pack('<I', sum(1 << (31 - i) for i in range(17) if r[i])) for m in (up, up[::-1], side) for r in m), 4)
    a._add('TRIS', bytes([0x20, 0x70, 0xF8, 0xF8, 0x70, 0x20, 0x70, 0x70, 0x70]))
    a.table16('BAND_C', [c565({**BAND_COLOURS, **band_colours}[b]) for b in BANDS])
    a._add('LABELS', struct.pack('<8I', *(target.base + target.band_labels[t] for t in (5, 6, 7, 8, 8, 10, 11, 12))), 4)
    for n, t in {'LASER': 'LASER', 'SELFTEST': 'SELF TEST', 'DASH': '--', 'V': 'V', 'MPH': 'MPH', 'KMH': 'KM/H', 'FT': 'FT', 'M': 'M', 'NONE': '', 'GHZ': 'GHZ'}.items():
        a.text('S_' + n, t)
    pad = lambda ts, n: b''.join(t.encode().ljust(n, b'\0') for t in ts)  # noqa: E731
    a._add('S_DIR', pad(DIRECTIONS, 6))
    a._add('S_BANDS', pad(BANDS, 5))
    a._add('S_COMPASS', pad(COMPASS, 3))
    a._add('S_MODE', pad(MODES, 5))
    a._add('GUNS', pad(GUNS, 12))
    st = {t: a._add(None, t.encode() + b'\0') for t in dict.fromkeys(STATUS)}
    a._add('S_STATUS', struct.pack('<10I', *(st[t] for t in STATUS)), 4)


# ---- drawing helpers for sprites made in code ---------------------------------------------------------
class Pen:
    """Draw with polygons and circles on a large canvas, in your own units: x from the centre line, y up from the ground."""

    def __init__(self, width, height, scale=8):
        self.w, self.h, self.s = width, height, scale
        self.im = Image.new('RGBA', (width * scale, height * scale), (0, 0, 0, 0))
        self.d = ImageDraw.Draw(self.im)

    def pt(self, x, y):
        return (x + self.w / 2) * self.s, (self.h - y) * self.s

    def poly(self, pts, c):
        self.d.polygon([self.pt(*p) for p in pts], fill=c)

    def both(self, pts, c):
        """right half given: drawn with its mirror image; joined to it if it starts and ends at x = 0"""
        if min(p[0] for p in pts) > 0:
            self.poly(pts, c)
            self.poly([(-x, y) for x, y in pts], c)
        else:
            self.poly(pts + [(-x, y) for x, y in reversed(pts)], c)

    def disc(self, x, y, r, c):
        self.d.ellipse([self.pt(x - r, y + r), self.pt(x + r, y - r)], fill=c)


def shrink(im, width):
    """Reduce a large drawing or photo cut-out to a crisp sprite `width` pixels wide with hard edges."""
    im = to_rgba(im)
    h = max(1, round(width * im.height / im.width))
    a = np.asarray(im).astype(float)
    pre = Image.fromarray(np.dstack([a[..., :3] * (a[..., 3:] / 255), a[..., 3]]).round().astype(np.uint8))
    r = np.asarray(pre.resize((width, h), Image.Resampling.BOX)).astype(float)
    rgb = r[..., :3] / np.maximum(r[..., 3:], 1) * 255
    rgb = np.clip((rgb - 128) * (1.2 if width > 30 else 1.4) + 128, 0, 255)
    out = np.dstack([rgb, np.where(r[..., 3] > 110, 255, 0)]).round().astype(np.uint8)
    out[out[..., 3] == 0] = 0
    return Image.fromarray(out)
