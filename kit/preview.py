"""Pictures of every screen of a built theme, taken from the emulator."""
import os
from concurrent.futures import ProcessPoolExecutor

from PIL import Image, ImageDraw

import r7emu as E

AUTO_MUTE, BLOCKED = 0x2000036e, 0x2000099c     # held at 1 to get these states without the menus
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
    # the awkward ones: long texts, full rows, empty screens. One picture each
    ('Ka beside, strongest', {}, [('signal', ('Ka', 0xFF, 'side', 33412), 1200)]),
    ('three signals', {}, [('signal', ('K', 0x30, 'rear'), 900), ('signal', ('X', 0x40, 'side'), 900), ('signal', ('Ka', 0xA0, 'side', 35519), 1500)]),
    ('long status', {}, [('hold', (AUTO_MUTE, 1), 1500), ('signal', ('K', 0x60, 'front'), 1500)]),
    ('blocked, from the side', {}, [('hold', (BLOCKED, 1), 1500), ('signal', ('K', 0xF0, 'side'), 1500)]),
    ('laser, long name', {0xa: 0}, [('laser', (4,), 900)]),
    ('laser, muted', {0xa: 0}, [('hold', (AUTO_MUTE, 1), 500), ('laser', (4,), 1500)]),
    ('home, km/h', {0xd4: 4, 0xc0: 0}, [('gps', dict(GPS, mph=199, hour=12, minute=59), 1500)]),
    ('home, below sea level', {0xd4: 1, 0xc0: 0}, [('gps', dict(GPS, altitude=-1234, hour=12, heading=3), 1500)]),
    ('home, speed, no GPS', {0xd4: 4}, []),
    ('home, value off', {0xd4: 0}, [('gps', dict(GPS, hour=12, minute=59), 1500)]),
    ('home, value off, no GPS', {0xd4: 0}, []),
]
AWKWARD = next(i for i, s in enumerate(SHOTS) if s[0] == 'Ka beside, strongest')


def shot(job):
    image, i = job
    if i == -3:                                  # the start-up self test
        m, t0 = E.R7(image, pokes={0xc8: 1, 0xd1: 1}), []
        m.uc.hook_add(E.UC_HOOK_CODE, lambda *_: t0.append(m.t), begin=0x50e4, end=0x50e4)
        while not t0 and not m.fault and m.t < 60000:
            m.run(5)
        out = []
        for ms in (500, 900, 1450, 2300, 3800, 5600, 6300, 6900):
            m.run(ms - (m.t - t0[0]) / 10)
            out.append(m.oled.fb.copy())
        return out, m.main_at, m.fault
    if i < 0:
        m = E.R7(image, pokes={0xc8: 0, 0xd1: 1, 0xd4: 4}).run(3500)
        if i == -2:
            m.run(1500)
            E.demo(m)
            return m.frames, m.t, m.fault
        # only finished pictures: painting pauses after each one, and the panel stays black until the first
        shown = [(t, p) for (t, p), (n, _) in zip(m.frames, m.frames[1:] + [(1e9, None)]) if n - t >= 12 and p.any() and t < (m.main_at or 3500)]
        if not shown:
            return [m.oled.fb] * 8, m.main_at, m.fault
        a, b = shown[0][0], shown[-1][0]
        return [next(p for t, p in reversed(shown) if t <= a + (b - a) * k / 7 + 1) for k in range(8)], m.main_at, m.fault
    _, pokes, steps = SHOTS[i]
    m = E.R7(image, pokes={0xc8: 0, 0xd1: 1, **pokes}).run(4500)
    held = []

    def run(ms):
        for _ in range(0, ms, 5):
            for addr, value in held:
                m.uc.mem_write(addr, bytes([value]))
            m.run(5)
    for act, args, ms in steps:
        if act == 'hold':
            held.append(args)
        elif act == 'press':
            m.pins[args[0]] = 0
            m.run(120)
            m.pins[args[0]] = 1
        elif isinstance(args, dict):
            getattr(m, act)(**args)
        else:
            getattr(m, act)(*args)
        run(ms)
    run(300)
    at = m.t / 10
    two = [m.oled.fb.copy()]                     # a second look 180 ms earlier shows what moves
    two.insert(0, next((p for t, p in reversed(m.frames) if t <= at - 180), two[0]))
    return two, m.main_at, m.fault


def save(image, stem, gif=False, scale=3):
    ids = [-1, -3] + list(range(len(SHOTS))) + ([-2] if gif else [])
    with ProcessPoolExecutor(max(1, min(14, (os.cpu_count() or 2) - 1))) as ex:
        res = dict(zip(ids, ex.map(shot, [(image, i) for i in ids])))
    for i in ids:
        if res[i][2]:
            print('STOPPED in "%s": %s' % (SHOTS[i][0] if i >= 0 else 'start-up or self test', res[i][2]))
    w, h, gap, top = E.W * scale, E.H * scale, 10, 16
    cells = [('start-up %d of 8' % (k + 1), p) for k, p in enumerate(res[-1][0])]
    cells += [('self test, ' + n, p) for n, p in zip(('title', 'title', 'X weak', 'X strong', 'K strong', 'Ka strong', 'laser', 'laser'), res[-3][0])]
    for i in range(len(SHOTS)):
        cells += [(SHOTS[i][0], res[i][0][0]), ('  0.2 s later', res[i][0][1])] if i < AWKWARD else [(SHOTS[i][0], res[i][0][1])]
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
