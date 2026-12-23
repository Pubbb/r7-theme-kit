"""Pictures of every screen of a built theme, taken from the emulator."""
import os
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageDraw

import r7emu as E

GPS = dict(mph=64, heading=1, hour=9, minute=41, altitude=310)
# title, settings, steps (method, arguments, ms)
SHOTS = [
    ('home, speed', {0xd4: 4}, [('gps', GPS, 1500)]),
    ('home, voltage, no GPS', {0xd4: 2}, []),
    ('home, altitude', {0xd4: 1}, [('gps', dict(GPS, altitude=12345), 1500)]),
    ('home, display set to "time"', {0xd1: 0, 0xd4: 5}, [('gps', GPS, 1500)]),
    ('Ka ahead, weak', {}, [('signal', ('Ka', 0x20, 'front', 34712), 1200)]),
    ('Ka ahead, medium', {}, [('signal', ('Ka', 0x70, 'front', 34712), 1200)]),
    ('Ka ahead, strongest', {}, [('signal', ('Ka', 0xFF, 'front', 34712), 1200)]),
    ('K behind, X beside', {}, [('signal', ('X', 0x30, 'side'), 900), ('signal', ('K', 0x80, 'rear'), 1500)]),
    ('K, muted', {}, [('signal', ('K', 0x60, 'front'), 900), ('press', (0x4860,), 4500)]),
    ('POP', {}, [('signal', ('POP', 0x60, 'front'), 1200)]),
    ('MRCD', {}, [('signal', ('MRCD', 0x60, 'front'), 1200)]),
    ('laser, gun known', {0xa: 0}, [('laser', (2,), 900)]),
    ('laser, names off', {0xa: 1}, [('laser', (2,), 900)]),
]


def shot(job):
    image, i = job
    if i < 0:
        m = E.R7(image, pokes={0xc8: 0, 0xd1: 1, 0xd4: 4}).run(3500)
        if i == -2:
            m.run(1500)
            E.demo(m)
            return m.frames, m.t, m.fault
        end = max([t for t, p in m.frames if t < (m.main_at or 3500) - 100 and p[:5].any()] or [1])
        return [next((p for t, p in reversed(m.frames) if t <= end * k / 8), m.oled.fb) for k in range(1, 9)], m.main_at, m.fault
    _, pokes, steps = SHOTS[i]
    m = E.R7(image, pokes={0xc8: 0, 0xd1: 1, **pokes}).run(4500)
    for act, args, ms in steps:
        if act == 'press':
            m.pins[args[0]] = 0
            m.run(120)
            m.pins[args[0]] = 1
        elif isinstance(args, dict):
            getattr(m, act)(**args)
        else:
            getattr(m, act)(*args)
        m.run(ms)
    m.run(300)
    at = m.t / 10
    two = [m.oled.fb.copy()]                     # a second look 180 ms earlier shows what moves
    two.insert(0, next((p for t, p in reversed(m.frames) if t <= at - 180), two[0]))
    return two, m.main_at, m.fault


def save(image, stem, gif=False, scale=3):
    ids = [-1] + list(range(len(SHOTS))) + ([-2] if gif else [])
    with ProcessPoolExecutor(max(1, min(14, (os.cpu_count() or 2) - 1))) as ex:
        res = dict(zip(ids, ex.map(shot, [(image, i) for i in ids])))
    for i in ids:
        if res[i][2]:
            print('STOPPED in "%s": %s' % (SHOTS[i][0] if i >= 0 else 'start-up', res[i][2]))
    w, h, gap, top = E.W * scale, E.H * scale, 10, 16
    cells = [('start-up %d of 8' % (k + 1), p) for k, p in enumerate(res[-1][0])]
    for i in range(len(SHOTS)):
        cells += [(SHOTS[i][0], res[i][0][0]), ('  0.2 s later', res[i][0][1])]
    cols = 4
    rows = -(-len(cells) // cols)
    sheet = Image.new('RGB', (gap + cols * (w + gap), gap + rows * (h + top + gap)), (52, 52, 58))
    d = ImageDraw.Draw(sheet)
    for n, (title, p) in enumerate(cells):
        x, y = gap + n % cols * (w + gap), gap + n // cols * (h + top + gap)
        d.text((x, y + 2), title, fill=(230, 230, 230))
        sheet.paste(Image.fromarray(E.rgb(p)).resize((w, h), Image.Resampling.NEAREST), (x, y + top))
    out = [stem.with_name(stem.name + '_screens.png')]
    sheet.save(out[0])
    if gif:
        frames, end, _ = res[-2]
        out.append(stem.with_name(stem.name + '_drive.gif'))
        E.save_gif(type('Run', (), dict(frames=frames, t=end)), out[1])
    return out
