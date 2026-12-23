"""NIGHT GRID: the example theme. A neon road at night; signals show up as a target flying towards you.

All art here is drawn by this file, so there is nothing to license. Copy the folder to start your own:
    python kit.py new my_theme
"""
import numpy as np
from PIL import Image

from art import Pen, shrink

BOOT_FRAMES, BOOT_MS = 24, 60        # start-up: 24 pictures, 60 ms each
FRAME_MS = 60                        # a new picture every 60 ms

CYAN, PINK, AMBER, WHITE, DIM = (60, 225, 255), (255, 70, 170), (255, 190, 60), (255, 255, 255), (150, 160, 200)
HORIZON = 30
BAND_COLOURS = {'X': (70, 240, 130), 'K': AMBER, 'KA': (255, 70, 70)}

# For the checker: a point inside each of the 8 signal bars (weakest first), and the colour of an unlit bar.
METER_POINTS = [(78 + 12 * i, 52) for i in range(8)]
METER_OFF = (34, 30, 60)


def sky(top, low, sun):
    """176x60 background: sky, half a striped sun and a dark ground. The moving grid is drawn in theme.rs."""
    a = np.zeros((60, 176, 3))
    for y in range(HORIZON):
        a[y] = np.array(top) + (np.array(low) - top) * round(y / HORIZON * 6) / 6
    rng = np.random.default_rng(5)
    for x, y in zip(rng.integers(0, 176, 40), rng.integers(0, 22, 40)):
        a[y, x] = (170, 170, 220)
    for y in range(8, HORIZON):
        half = int((22 ** 2 - (HORIZON - y) ** 2) ** .5)
        if y < 16 or y % 4:                       # stripes
            a[y, 88 - half:88 + half + 1] = sun[0] if y < 16 else sun[1] if y < 23 else sun[2]
    a[HORIZON:] = (8, 6, 22)
    return Image.fromarray(a.astype(np.uint8))


def target():
    """a wedge-shaped flying thing, seen from the front; made up for this example"""
    p = Pen(200, 110)
    p.both([(0, 88), (26, 78), (98, 30), (90, 22), (30, 26), (0, 14)], (120, 130, 170))
    p.both([(0, 88), (24, 77), (92, 32), (30, 44), (0, 40)], (226, 232, 250))
    p.both([(0, 78), (12, 72), (17, 56), (0, 52)], (30, 40, 80))
    p.both([(2, 74), (9, 70), (11, 62), (2, 61)], CYAN)
    p.both([(0, 36), (28, 40), (26, 30), (0, 24)], (20, 18, 40))
    for x in (-52, 52):
        p.disc(x, 36, 9, PINK)
        p.disc(x, 36, 5, WHITE)
    return p.im


def art(a):
    for n, c in dict(CYAN=CYAN, PINK=PINK, AMBER=AMBER, WHITE=WHITE, DIM=DIM, OFF=METER_OFF, BLACK=(0, 0, 0), RED=(255, 60, 60),
                     GROUND=(8, 6, 22), GRID=(150, 50, 190), GRID_HOT=(235, 60, 60), MUTE=(110, 190, 255)).items():
        a.colour(n, c)
    a.number('HORIZON', HORIZON)
    a.image('SKY', sky((6, 6, 30), (90, 24, 110), ((255, 210, 90), (255, 130, 90), (255, 70, 140))))
    a.image('SKY_HOT', sky((26, 2, 8), (120, 16, 24), ((255, 200, 80), (255, 110, 50), (240, 50, 40))))
    a.sprites('TARGET', [shrink(target(), w) for w in (12, 16, 21, 27, 34, 42, 50, 58)])     # signal strength 1 to 8
    a.text('S_TITLE', 'NIGHT GRID')
    a.text('S_READY', 'READY')
    a.text('S_WARN', 'SLOW DOWN')
    a.text('S_PHOTO', 'PHOTO')
    # distance of each ground line below the horizon, for the moving grid: 1/z perspective, 30 lines
    a.table8('DEPTH', [min(255, 900 // (d + 3)) for d in range(30)])
    a.table16('METER_C', [(0x3E5F, 0x3E5F, 0x3E5F, 0xFDE7, 0xFDE7, 0xFDE7, 0xF9A7, 0xF9A7)[i] for i in range(8)])
