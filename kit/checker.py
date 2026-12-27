"""Runs stock and a themed build side by side in the emulator, on identical input, and compares them.

Must hold in every scenario:
  * the radar decisions (band, level, direction, frequency, mute state, which screen) are the same, in the same order
  * everything sent to the radar processor, every voice prompt and the saved settings are the same
  * alert screens show what STOCK decided: band, full frequency, direction, signal strength, mute state
  * screens a theme does not own (menus, popups, camera alerts, dark mode) are pixel-identical to stock
  * the start-up self test has the same steps, voice, length and skip button
  * no crash, no stray memory access, enough stack left, and the main loop is not slowed down
"""
import functools
import hashlib
import inspect
import os
import pickle
import struct
import time
from pathlib import Path

import numpy as np

import art
import r7emu as E
import targets as T
from workers import pool

ENGINE_SIZE = 0x5c0                                 # bytes of engine data below the stack
FILL = 0xA5C3
LATE = 40                                            # ms between the same change in stock and in the theme. Measured: 99 % within 5, at most 20. A missed radar report would make it 100
WAITED = 'watchdog waited %.0f ms (it may reset the detector after %d)'
# the start-up self test runs before the main loop, so it has its own comparison: name -> (settings, press a button after ms)
SELF_TESTS = {'self test': ({}, None), 'self test, skipped at K': ({}, 3300), 'self test, skipped at title': ({}, 700), 'self test, skipped at laser': ({}, 6150),
              'self test, other left box': ({1: 0}, None), 'self test, noise in memory': ({'noise': 1}, None)}


DAMAGED = 'damaged theme, stock takes over'


def damage(image, t):
    b = bytearray(image)
    b[(t.guard[1] + len(b)) // 2] ^= 4
    return bytes(b)


def state_spec(t):
    return (('flags', t.bands, 'H'), ('type', t.alert, 'B'), ('level', t.alert + 4, 'B'), ('dir', t.alert + 12, 'B'), ('freq', t.alert + 8, 'I'),
            ('mute', t.mute1, 'B'), ('m2', t.mute2, 'B'), ('m3', t.mute3, 'B'), ('icon', t.status, 'B'), ('screen', t.screen, 'B'),
            ('pop1', t.popup1, 'B'), ('pop2', t.popup2, 'B'), ('dark', t.dark, 'B'))


def scenarios(quick=False, target=T.NU):
    """name -> (settings, steps); a step is (action, args, ms to run, what to check at the end)"""
    t, out = target, {}
    for band in E.BANDS:
        for d in E.DIRECTIONS:
            if quick and (band, d) not in (('Ka', 'front'), ('K', 'rear'), ('X', 'side'), ('MRCD', 'front'), ('POP', 'front')):
                continue
            out['%s %s' % (band, d)] = ({}, [('signal', (band, s, d), 240, 'alert') for s in range(8, 256, 18 if quick else 6)] + [('quiet', (), 0, 'home')])
    fr = {'X': (10501, 10514, 10527, 10538, 10549), 'K': (24056, 24093, 24127, 24168, 24239), 'Ka': (33412, 33798, 34703, 34956, 35519, 35984)}
    out['frequencies'] = ({}, [('signal', (b, 0x80, 'front', f), 700, 'alert') for b in fr for f in fr[b]])
    out['laser guns, names on'] = ({0xa: 0}, [('laser', (g,), 400, 'laser') for g in (range(0, 23, 6) if quick else range(23))] + [('quiet', (), 0, 'home')])
    out['several at once'] = ({}, [('signal', ('K', 0x40, 'front'), 900, 'alert'), ('signal', ('Ka', 0x90, 'rear'), 900, 'alert'),
                                   ('signal', ('X', 0x60, 'side'), 900, 'alert'), ('laser', (2,), 900, None), ('laser', (None,), 5000, None),
                                   ('signal', ('Ka', 0, 'rear'), 5000, 'alert'), ('quiet', (), 0, 'home')])
    key = lambda name: [('down', (name,), 120, None), ('up', (name,), 700, 'any')]  # noqa: E731
    out['mute button'] = ({}, [('signal', ('K', 0x60, 'front'), 900, 'alert')] + key('MUTE') + [('wait', (), 4000, 'alert')]
                          + key('MUTE') + [('wait', (), 4000, 'alert'), ('quiet', (), 0, 'home')])
    out['menu'] = ({}, key('MENU') + key('VOL_UP') + key('VOL_UP') + key('MENU') + key('VOL_DOWN') + key('MENU') + [('wait', (), 17000, 'any')])
    out['camera, radar, camera'] = ({}, [('hold', (t.gps + 9, 1), 1500, 'same'), ('signal', ('Ka', 0x80, 'front'), 1500, 'alert'), ('quiet', (), 0, 'same'),
                                         ('laser', (2,), 900, 'laser'), ('quiet', (), 0, 'same'), ('hold', (t.dark, 1), 1500, 'same'),
                                         ('unhold', (t.gps + 9, 0x7f), 1500, 'same')])
    gps = ((64, 1, 9, 41, 310), (8, 0, 0, 5, -20), (128, 7, 23, 59, 12345), (199, 2, 12, 0, 0))
    for k, u in ((0, 1), (1, 1), (1, 0), (2, 1), (4, 1), (4, 0), (5, 1)):      # off, altitude, battery, speed, compass
        if not quick or (k, u) in ((1, 1), (4, 1)):
            out['left box %d%s' % (k, ' metric' * (1 - u))] = ({0xd4: k, 0xc0: u}, [('wait', (), 500, 'home')] + [('gps', v, 700, 'home') for v in gps]
                                                                + [('signal', ('K', 0x60, 'front'), 900, 'alert'), ('quiet', (), 0, 'home')])
    for v, c in (('quiet ride', t.quiet_ride), ('blocked', t.blocked), ('auto mute memory', t.mute2))[:1 if quick else 3]:
        out[v] = ({}, [('hold', (c, 1), 1500, 'home'), ('signal', ('K', 0x60, 'front'), 1500, 'alert'), ('quiet', (), 0, 'home')])
    for u, slow, fast in ((1, 6, 7), (0, 9, 10)):          # parked, the heading from GPS is noise: the theme keeps the one from when the car last moved
        out['compass, parked' + ' metric' * (1 - u)] = ({0xd4: 5, 0xc0: u}, [('gps', v, 700, 'home') for v in ((0, 5), (slow, 1), (60, 1), (slow, 3), (0, 7), (2, 5), (fast, 3), (0, 1))]
                                                        + [('signal', ('K', 0x60, 'front'), 900, 'alert'), ('gps', (60, 5), 700, 'alert'), ('gps', (0, 1), 700, 'alert'), ('quiet', (), 0, 'home')])
    if quick:
        return out
    out['laser guns, names off'] = ({0xa: 1}, [('laser', (g,), 400, 'laser') for g in (0, 9, 20)] + [('quiet', (), 0, 'home')])
    out['volume'] = ({}, key('VOL_UP') + [('wait', (), 4000, 'home'), ('signal', ('Ka', 0x60, 'front'), 900, 'alert')] + key('VOL_DOWN') + [('wait', (), 4000, 'alert')])
    out['dim button'] = ({}, sum([key('MUTE') for _ in range(6)], []) + [('wait', (), 3000, 'any'), ('signal', ('K', 0x60, 'front'), 900, 'any'), ('quiet', (), 0, 'any')])
    out['dark mode'] = ({}, [('hold', (t.dark, 1), 1500, 'same'), ('signal', ('Ka', 0x80, 'rear'), 900, 'any'), ('quiet', (), 0, 'same'), ('hold', (t.dark, 5), 1500, 'home')])
    for k, n in ((0, 'time'), (2, 'mode')):
        out['home display: ' + n] = ({0xd1: k}, [('wait', (), 500, 'home'), ('gps', (64, 1, 9, 41, 310), 900, 'home'), ('signal', ('K', 0x60, 'front'), 900, 'alert'),
                                                 ('quiet', (), 0, 'home')])
    for k, n in ((0, 'advanced'), (1, 'city'), (2, 'other')):
        out['driving mode: ' + n] = ({0xc9: k}, [('wait', (), 500, 'home'), ('signal', ('X', 0x60, 'front'), 900, 'alert'), ('quiet', (), 0, 'home')])
    for c in (0, 1, 2, 3, 5, 8, 12):
        out['camera alert %d' % c] = ({}, [('gps', (50, 1, 9, 41, 310), 1000, 'home'), ('hold', (t.gps + 9, c), 1500, 'same'), ('unhold', (t.gps + 9, 0x7f), 2500, 'home')])
    for at, codes in ((t.popup1, (1, 2, 3, 4, 5, 11, 12, 16)), (t.popup2, (13, 14, 15, 17))):
        for c in codes:
            # stock clears a popup once its countdown (2 s, in ms) is over and the voice is silent, so hold that too
            # (2600: the signal comes after the repeated settings, see boot())
            on, off = ('hold', (t.popup_time, 2000, 2), 0, None), ('unhold', (t.popup_time, 0, 2), 0, None)
            out['popup %d' % c] = ({}, [on, ('hold', (at, c), 700, 'any'), off, ('unhold', (at, 0), 2600, 'home'), ('signal', ('K', 0x40, 'front'), 900, 'alert'),
                                        on, ('hold', (at, c), 700, 'same'), off, ('unhold', (at, 0), 1500, 'alert')])
    out['popup that runs out'] = ({}, [('put', (t.popup_time, 2000, 2), 0, None), ('put', (t.popup1, 11), 1000, 'same'), ('wait', (), 2000, 'home')])
    out['self test on'] = ({0xc8: 1}, [('wait', (), 9000, 'home'), ('signal', ('X', 0x60, 'front'), 900, 'alert')])
    # the added code damaged, as after a bad update: the detector has to run with stock's own screens. The first home screen isn't compared:
    # it comes 0.3 s sooner than on stock, so the scan bar is elsewhere in its sweep. After an alert the sweep starts afresh and has to match
    out[DAMAGED] = ({}, [('wait', (), 500, None), ('signal', ('Ka', 0x80, 'front'), 900, 'same'), ('signal', ('K', 0x40, 'rear'), 900, 'same'), ('quiet', (), 0, 'same')])
    out['no GPS'] = ({}, [('wait', (), 2000, 'home'), ('wait', (), 9000, 'home')])
    return out


def rd(m, a, f):
    return struct.unpack('<' + f, m.uc.mem_read(a, struct.calcsize(f)))[0]


def mark_stack(m, sp):
    """Fill the unused part of the stack, to see later how deep it went."""
    end = m.target.engine_ram + ENGINE_SIZE
    m.uc.mem_write(end, struct.pack('<H', FILL) * ((sp - 64 - end) // 2))


def stack_left(m):
    end = m.target.engine_ram + ENGINE_SIZE
    hit = np.nonzero(np.frombuffer(bytes(m.uc.mem_read(end, m.target.stack_top - end)), '<u2') != FILL)[0]
    return int(hit[0]) * 2 if len(hit) else 0


def boot(image, pokes, target=T.NU):
    """Start it and run to the first whole second after it repeats its settings to the radar processor (every 3 s while that is silent),
    so stock and theme are in step with the 1 s timers, and the next repeat is 1.9 to 3 s away in both."""
    m = E.R7(image, pokes={0xc8: 0, 0xd1: 1, **pokes}, target=target)
    while m.main_at is None and m.fault is None and m.t < 80000:
        m.run(5)
    mark_stack(m, m.uc.reg_read(E.A.UC_ARM_REG_SP))
    m.run(1500 + (6000 if pokes.get(0xc8) else 0))
    n, end = len(m.dsp.log), m.t + 40000
    while len(m.dsp.log) == n and m.fault is None and m.t < end:
        m.run(5)
    m.run(50)
    m.run(-m.t % 10000 / 10)
    return m


def run(job):
    try:
        return run_(job)
    except Exception as e:                      # one broken scenario must not hide the others
        import traceback
        return dict(name=job[2], which=job[1], error=''.join(traceback.format_exception(e))[-900:])


def run_(job):
    image, which, name, (pokes, steps), tname = job
    t = T.TARGETS[tname]
    st_spec = state_spec(t)
    m = boot(image, pokes, t)
    held, ev, shots, base, starts, early = {}, [], [], m.t, [], list(m.dsp.log)
    going = None                                # heading while the car last moved, None before that
    radar, said, sent = [], len(m.dsp.log), {k: len(v) for k, v in m.uart_tx.items()}
    for act, args, ms, what in steps:
        starts.append((m.t - base) / 10)
        if act in ('down', 'up'):
            m.key(args[0], act == 'down')
        elif act in ('hold', 'unhold'):
            held[args[0]] = args[1].to_bytes(*args[2:] or (1,), 'little')
        elif act == 'put':
            m.uc.mem_write(args[0], args[1].to_bytes(*args[2:] or (1,), 'little'))
        elif act != 'wait':
            getattr(m, act)(*args)
        settle = act == 'quiet'                 # wait for the alert to fade, in whole seconds
        for i in range(3200 if settle else int(ms / 5)):
            if settle and i and i % 200 == 0 and s[0] == 0:
                break
            for a, v in held.items():
                m.uc.mem_write(a, v)
            if m.fault:
                break
            m.run(5)
            radar += [((m.t - base) / 10, v) for v in m.dsp.log[said:]]
            said = len(m.dsp.log)
            fix, _, _, way, speed = m.uc.mem_read(t.gps, 5)
            if fix == 1 and way < 8 and speed >= (7 if rd(m, t.settings + 0xc0, 'B') == 1 else 10):
                going = way
            s = tuple(rd(m, a, f) for _, a, f in st_spec)
            if not ev or ev[-1][1] != s:
                ev.append(((m.t - base) / 10, s))
        pair = []                               # three looks, as any one can catch a picture half painted
        for _ in range(3 if what else 0):
            pair.append((dict(zip([n for n, _, _ in st_spec], (rd(m, a, f) for _, a, f in st_spec)), box=rd(m, t.left_box, 'B'),
                              gps=bytes(m.uc.mem_read(t.gps, 9)), volt=rd(m, t.battery, 'B'), gun=rd(m, t.gun, 'B'), going=going, held=rd(m, t.engine_ram + 0x5bc, 'B'),
                              names=rd(m, t.settings + 0xa, 'B') != 1, main=rd(m, t.settings + 0xd1, 'B'), on=m.oled.on), m.oled.fb.copy()))
            for a, v in held.items():
                m.uc.mem_write(a, v)
            m.run(12)
        moves = len([1 for tm, _ in m.frames if tm > m.t / 10 - 2000])
        shots.append((act, args, what, pair, moves))
        if act == 'unhold':
            m.uc.mem_write(args[0], held.pop(args[0]))       # a step of 0 ms has not written it yet
    return dict(name=name, which=which, fault=m.fault, bad=m.bad[:2], oob=m.oled.oob, events=ev, shots=shots, radar=radar, starts=starts, early=early, spare=stack_left(m),
                voice=[(round(tm - base / 10), v) for tm, v in m.voice if tm * 10 >= base], settings=bytes(m.ee.mem), loop=m.loop_gap / 10, wdt=m.kick_gap[0] / 10, wdt_ms=m.wdt_ms,
                main_at=m.main_at, uart={k: sorted(set(bytes(v[sent.get(k, 0):]).split(b'\xd2')[1:-1])) for k, v in m.uart_tx.items() if k != 5})


def reaction(job):
    """ms from a Ka signal in the air until the finished alert is on the panel"""
    image, im, meter, tname = job
    t = T.TARGETS[tname]
    st_spec = state_spec(t)
    m = boot(image, {}, t)
    m.signal('Ka', 0x60, 'front', 34712)
    t0 = m.t
    while m.t - t0 < 20000 and not m.fault:
        m.run(1)
        if m.oled.on and m.oled.fb.any() and rd(m, t.screen, 'B') == 2 and (m.t - t0) % 10 == 0:
            st = {n: rd(m, a, f) for n, a, f in st_spec}
            if st['type'] == 7 and not check_alert(im, st, m.oled.fb, meter, t):
                return (m.t - t0) / 10
    return None


def stale(job):
    """The strength changes every 3 ms, faster than a picture can be painted: the longest time (ms) until the whole panel has been painted again"""
    image, tname = job
    t = T.TARGETS[tname]
    m = boot(image, {}, t)
    m.signal('Ka', 0x60, 'front')
    m.run(1000)
    done, there = [m.t], t.engine_ram + 4                # NEXT in engine.rs, 60 = finished
    m.uc.hook_add(E.UC_HOOK_MEM_WRITE, lambda uc, k, a, size, v, d: done.append(m.t) if v == 60 else None, begin=there, end=there)
    for i in range(300):
        m.uc.mem_write(t.alert + 4, bytes([2 + i % 2 * 5]))
        m.run(3)
    return None if m.fault else max(y - x for x, y in zip(done, done[1:] + [m.t])) / 10


def selftest(job):
    """Records what stock asks to be drawn, and the picture on the panel when each step ends."""
    image, which, name, tname = job
    t = T.TARGETS[tname]
    pokes, press = SELF_TESTS[name]
    m = E.R7(image, pokes={0xc8: 1, 0xd1: 1, **{k: v for k, v in pokes.items() if k != 'noise'}}, target=t)
    if 'noise' in pokes:                        # memory holds anything after power-on
        m.uc.mem_write(t.ram, np.random.default_rng(1).integers(0, 256, t.ram_size, np.uint8).tobytes())
    began, over, steps = [], [], []
    regs = (E.A.UC_ARM_REG_R0, E.A.UC_ARM_REG_R1, E.A.UC_ARM_REG_R2, E.A.UC_ARM_REG_R3)

    def drawn(uc, *_):
        if not over:
            steps.append([m.t, [uc.reg_read(r) & 0xFFFFFFFF for r in regs], None, None])
    # the stack is marked at the call that shows the first start-up picture: nothing below the stack pointer is in use then
    for a, fn in ((t.boot_call, lambda uc, *_: mark_stack(m, uc.reg_read(E.A.UC_ARM_REG_SP))), (t.test, lambda *_: began.append(m.t)),
                  (t.test_over, lambda *_: over.append(m.t)), (t.draw_alert, drawn)):
        m.uc.hook_add(E.UC_HOOK_CODE, fn, begin=t.base + a, end=t.base + a)
    while m.main_at is None and not m.fault and m.t < 150000:
        if press and began:
            m.key('MENU', press <= (m.t - began[0]) / 10 < press + 150)
        m.run(1)
        if steps and not over:
            steps[-1][2:] = (m.oled.fb.copy(), m.oled.on) if m.t - steps[-1][0] > 300 else (None, None)
    if not began or not over:
        return dict(which=which, error='the self test did not run to its end: %s' % m.fault)
    m.run(1500)
    t0 = began[0]
    return dict(which=which, fault=m.fault, bad=m.bad[:2], oob=m.oled.oob, steps=[((tm - t0) / 10, a, f, on) for tm, a, f, on in steps], length=(over[0] - t0) / 10,
                spare=stack_left(m), wdt=m.kick_gap[0] / 10, wdt_ms=m.wdt_ms, voice=[(tm - t0 / 10, v) for tm, v in m.voice if tm * 10 >= t0],
                radar=list(m.dsp.log), settings=bytes(m.ee.mem))


def compare_selftest(job):
    im, a, b, meter, tname = job
    t = T.TARGETS[tname]
    for r in (a, b):
        if 'error' in r:
            return ['%s: %s' % (r['which'], r['error'])], [], 0
    bad, hints, n = [], set(), 0
    if b['fault'] or b['bad'] or b['oob']:
        bad.append('crash or stray access: %s %s, %d pixels outside the screen' % (b['fault'], b['bad'], b['oob']))
    if [s[1] for s in a['steps']] != [s[1] for s in b['steps']] or [v for _, v in a['voice']] != [v for _, v in b['voice']]:
        bad.append('steps or voice prompts differ')
    lag = max([abs(x[0] - y[0]) for k in ('steps', 'voice') for x, y in zip(a[k], b[k])] + [abs(a['length'] - b['length'])])
    if lag > 80:
        bad.append('timing differs by %.0f ms: a frame takes too long to paint, or the waits come out too short' % lag)
    if a['radar'] != b['radar'] or a['settings'] != b['settings']:
        bad.append('data sent to other chips differs')
    if b['spare'] < 600:
        bad.append('only %d bytes of stack left' % b['spare'])
    if b['wdt'] > 200:
        bad.append(WAITED % (b['wdt'], b['wdt_ms']))
    for (tm, arg, fb, on), nxt in zip(b['steps'], b['steps'][1:] + [(0, None)]):
        if arg == nxt[1] or fb is None:         # stock asks for each first strength twice in a row
            continue
        n += 1
        typ, freq, level, d = arg
        if not on:
            bad.append('at %.0f ms: the display is switched off' % tm)
        p = check_alert(im, dict(type=typ, level=level, dir=d, freq=freq, icon=1), fb, meter, t) if typ != 4 else [] if has_text(im, fb, 'LASER', t) else ['LASER not found']
        bad += ['at %.0f ms: %s' % (tm, x) for x in p]
        if not has_text(im, fb, 'SELF TEST', t):
            hints.add('sample alerts in the self test look like real ones: show S_SELFTEST while testing()')
    return bad, sorted(hints), n


# ---- finding things in a picture -------------------------------------------------------------------
LUM = np.array((.55, .77, .33))


def bits(im, a, w, h):
    rb = (w + 7) // 8
    return np.unpackbits(np.frombuffer(im[a:a + rb * h], np.uint8)).reshape(h, rb * 8)[:, :w].astype(bool)


def ring(mask):
    """the pixels right next to the shape, inside its own box"""
    m = np.pad(mask, 1)
    return (m[:-2, 1:-1] | m[2:, 1:-1] | m[1:-1, :-2] | m[1:-1, 2:]) & ~mask


def find(fb, mask):
    """Is this shape somewhere in the picture, in one single colour that clearly differs from the pixels around it?"""
    h, w = mask.shape
    if h > E.H or w > E.W:
        return False
    on, off = np.argwhere(mask), np.argwhere(ring(mask))
    y, x = (g.ravel() for g in np.mgrid[:E.H - h + 1, :E.W - w + 1])
    ink = fb[y + on[0][0], x + on[0][1]]
    for k in range(max(len(on), len(off))):
        ok = np.ones(len(y), bool)
        if k < len(on):
            ok &= fb[y + on[k][0], x + on[k][1]] == ink
        if k < len(off):
            ok &= fb[y + off[k][0], x + off[k][1]] != ink
        y, x, ink = y[ok], x[ok], ink[ok]
        if not len(y):
            return False
    for yy, xx, c in zip(y, x, ink):
        around = E.rgb(fb[yy:yy + h, xx:xx + w])[ring(mask)].astype(float)
        ink_rgb = E.rgb(np.array([[c]], np.uint16))[0, 0].astype(float)
        if (((around - ink_rgb) * LUM) ** 2).sum(1).mean() ** .5 > 45:
            return True
    return False


@functools.lru_cache(None)
def small(text, size=1):
    """`text` in the kit's 5x7 letters, exactly as text() spaces it"""
    m = np.hstack([np.pad(art.glyph(c), ((0, 0), (0, 1)))[:, :4 if c in ' .:' else 6] for c in text])[:, :-1]
    return np.kron(m, np.ones((size, size), bool))


def stock_text(im, font, text, t=T.NU):
    """`text` in one of the fonts inside the firmware, as stock_text() draws it; None if the font lacks a letter"""
    at, first, last, stride, w, h, k = {1: (t.font1, 0x2d, 0x39, 33, 16, 16, 1), 2: (t.font2, 0x28, 0x39, 14, 8, 13, 2),
                                        9: (t.font9, 0x20, 0x7a, 49, 16, 24, 1)}[font]
    out, x = np.zeros((h * k, 400), bool), 0
    for c in text:
        if not first <= ord(c) <= last:
            return None
        q = at + (ord(c) - first) * stride
        g = np.kron(bits(im, q + 1, w, h), np.ones((k, k), bool))
        if font == 9:
            g = g | np.pad(g, ((0, 0), (1, 0)))[:, :-1]
        out[:, x:x + g.shape[1]] |= g
        x += 6 * k if c == '.' else (im[q] + 1) * k + (font == 9)
    cols = np.nonzero(out.any(0))[0]
    return out[:, :cols[-1] + 1] if len(cols) else None


def has_text(im, fb, text, t=T.NU):
    return any(find(fb, small(text, s)) for s in (1, 2, 3)) or any(m is not None and find(fb, m) for m in (stock_text(im, f, text, t) for f in (1, 2, 9)))


def arrow_mask(d):
    a = art.Art(0)
    art.common(a, {})
    r = struct.unpack_from('<15I', a.b, a.names['ARROWS'] + (d - 1) * 60)
    return np.array([[v >> (31 - i) & 1 for i in range(17)] for v in r], bool)


def check_alert(im, st, fb, meter, t=T.NU):
    points, off = meter
    bad = []
    if not (find(fb, bits(im, t.band_labels[st['type']], 32, 20)) or has_text(im, fb, art.BANDS[st['type'] - 5], t)):
        bad.append('band %s not found (use stock_band() or band_text())' % art.BANDS[st['type'] - 5])
    if st['type'] < 11:
        f = '%.3f' % (min(st['freq'], 99999) / 1000)
        if not has_text(im, fb, f, t):
            bad.append('frequency %s not found (use num(freq_mhz(), 3))' % f)
    lit = [int(fb[y, x]) != off for x, y in points]
    if lit != [i < max(st['level'], 1) for i in range(8)]:
        bad.append('signal bars %s, should be %d lit (METER_POINTS / METER_OFF in theme.py)' % (''.join('.#'[v] for v in lit), max(st['level'], 1)))
    if not (find(fb, arrow_mask(st['dir'])) or has_text(im, fb, art.DIRECTIONS[st['dir'] - 1], t)):
        bad.append('direction %s not found (use arrow() or direction_text())' % art.DIRECTIONS[st['dir'] - 1])
    return bad + status(im, st, fb, t)


def status(im, st, fb, t=T.NU):
    want = art.STATUS[min(st['icon'], 9)] if st['icon'] > 1 else None
    if want and not has_text(im, fb, want, t):
        return ['status "%s" not found (use muted() and status_text())' % want]
    if not want and find(fb, small('MUTED')):
        return ['says MUTED although it is not']
    return []


def check_home(im, st, fb, t=T.NU):
    """returns (must fix, good to have)"""
    hint, g, k = [], st['gps'], st['box']
    fix = g[0] == 1
    text = ''
    if k == 4:
        text = '%.1f' % (st['volt'] / 10)
    elif k in (6, 7):
        text = str(g[4]) if fix else ''
    elif k in (2, 3):
        text = ('-' if g[8] == 1 else '') + str(g[6] | g[7] << 8) if fix else ''
    elif k in (5, 8) and fix:
        text = '' if st['going'] is None else art.COMPASS[st['going']]
        if g[3] % 2 and g[3] < 8 and g[3] != st['going'] and has_text(im, fb, art.COMPASS[g[3]], t):
            hint.append('home screen shows the heading of a parked car, which is noise (use heading() or box_text()), here ' + art.COMPASS[g[3]])
    if text and not has_text(im, fb, text, t):
        hint.append('home screen does not show the value the owner chose in the menu (box_text()), here ' + text)
    if fix and not has_text(im, fb, '%d:%02d %s' % ((g[1] % 12) or 12, g[2], 'AM' if g[1] < 12 else 'PM'), t):
        hint.append('home screen does not show the time (clock_text())')
    return status(im, st, fb, t), hint


def check_laser(im, st, fb, t=T.NU):
    hint = []
    if st['names'] and st['gun'] < 21 and not has_text(im, fb, art.GUNS[st['gun']], t):
        hint.append('laser screen does not show the gun name (gun_text()), here ' + art.GUNS[st['gun']])
    return ([] if has_text(im, fb, 'LASER', t) else ['the word LASER not found (S_LASER)']) + status(im, st, fb, t), hint


# ---- comparing --------------------------------------------------------------------------------------
def steady(ev):
    """the states that lasted more than 30 ms (shorter ones may fall between two samples)"""
    out = []
    for (t, s), nxt in zip(ev, [t for t, _ in ev[1:]] + [1e9]):
        if nxt - t > 30 and (not out or out[-1][1] != s):
            out.append((t, s))
    return out


def same_steps(ea, eb):
    """The very same states, short ones included, where any state that steady() keeps in one run only lasts equally long (within two samples) in both.
    So a state of 30 ms in one run and 35 in the other is no difference."""
    if [s for _, s in ea] != [s for _, s in eb]:
        return False
    last = lambda ev: [y - x for (x, _), (y, _) in zip(ev, ev[1:])]  # noqa: E731
    return all((p > 30) == (q > 30) or abs(p - q) <= 10 for p, q in zip(last(ea), last(eb)))


def latest(a, b):
    """The change of state that is furthest from its time in the stock run, both counted from the input before it: (ms, state), or None if the states differ."""
    ea, eb = steady(a['events']), steady(b['events'])
    if [s for _, s in ea] != [s for _, s in eb]:
        ea, eb = a['events'], b['events']
    if [s for _, s in ea] != [s for _, s in eb]:
        return None
    step = lambda x: max(i for i, s in enumerate(a['starts']) if s <= x)  # noqa: E731
    return max((((y - b['starts'][step(x)]) - (x - a['starts'][step(x)]), s) for (x, s), (y, _) in zip(ea, eb)), key=lambda d: abs(d[0]), default=None)


def beeps(voice):
    out = []
    for _, v in voice:
        if out and out[-1][0] == v:
            out[-1][1] += 1
        else:
            out.append([v, 1])
    return out


def compare(job):
    """Returns (problems, hints, screens checked)."""
    im, a, b, meter, tname = job                # a = stock run, b = theme run
    t = T.TARGETS[tname]
    for r in (a, b):
        if 'error' in r:
            return ['%s: %s' % (r['which'], r['error'])], [], 0
    bad, hints, n = [], set(), 0
    if b['fault'] or b['bad'] or b['oob']:
        bad.append('crash or stray access: %s %s, %d pixels outside the screen' % (b['fault'], b['bad'], b['oob']))
    ea, eb = steady(a['events']), steady(b['events'])
    va, vb = [e[1] for e in ea], [e[1] for e in eb]
    if va != vb and not same_steps(a['events'], b['events']):
        k = next((i for i, (p, q) in enumerate(zip(va, vb)) if p != q), min(len(va), len(vb)))
        bad.append('radar decisions differ at change %d of %d/%d: %s | %s' % (k, len(va), len(vb), ea[k:k + 2], eb[k:k + 2]))
    off = latest(a, b)
    if off and abs(off[0]) > LATE:
        bad.append('a radar decision comes %.0f ms %s than with stock: %s' % (abs(off[0]), 'later' if off[0] > 0 else 'earlier', off[1]))
    if a['early'] != b['early']:           # from reset to the start of the scenario, where boot() waits for the settings to be repeated
        bad.append('radar processor data differs before the scenario starts: %d messages, stock %d' % (len(b['early']), len(a['early'])))
    if [v for _, v in a['radar']] != [v for _, v in b['radar']]:
        bad.append('radar processor data differs')
    for k in ('settings', 'uart'):
        if a[k] != b[k]:
            bad.append(k + ' data differs')
    ba, bb = beeps(a['voice']), beeps(b['voice'])
    if [v for v, _ in ba] != [v for v, _ in bb] or any(abs(p[1] - q[1]) > 1 + p[1] // 40 for p, q in zip(ba, bb)):
        bad.append('voice prompts differ: %s | %s' % (ba, bb))
    if b['spare'] < 600:
        bad.append('only %d bytes of stack left: theme functions are nested too deeply' % b['spare'])
    # where stock itself stalls (it waits for the voice chip), one slice of our picture comes on top
    if b['loop'] > max(a['loop'], 44) + (25 if a['loop'] > 100 else 15):
        bad.append('main loop held up for %.0f ms (stock %.0f): theme_row() or a frame is too slow' % (b['loop'], a['loop']))
    if b['main_at'] and a['main_at'] and b['main_at'] > a['main_at'] + 2000:
        bad.append('the radar starts %.1f s later than with stock: the start-up pictures are too slow or too many' % ((b['main_at'] - a['main_at']) / 1000))
    if b['wdt'] > 200:
        bad.append(WAITED % (b['wdt'], b['wdt_ms']))
    for (act, args, what, pa, _), (_, _, _, pb, moves) in zip(a['shots'], b['shots']):
        if not what:
            continue
        n += 1
        tries = []
        for (st, fa), (sb, fb) in zip(pa, pb):
            same, hint, on = (fa == fb).all(), [], st['on']
            if what == 'same':
                p = [] if same else ['this screen belongs to stock, but %d pixels differ' % (fa != fb).sum()]
            elif same and what == 'any':
                p = []
            elif st['type'] in t.band_labels and st['screen'] == 2 and st['flags'] and what in ('alert', 'any'):
                p, on = check_alert(im, st, fb, meter, t), on or what == 'alert'
            elif st['type'] == 4 and st['flags'] == 8 and what in ('laser', 'any'):
                p, hint = check_laser(im, st, fb, t)
                on = on or what == 'laser'
            elif st['screen'] == 1 and what in ('home', 'any'):
                p, hint = check_home(im, st, fb, t)
                if sb['held'] != (0 if st['going'] is None else st['going'] + 1):
                    p = p + ['the heading does not follow the moving car, or does not hold while it is parked (HEAD in engine.rs)']
                if what == 'home' and act == 'quiet' and st['main'] == 1 and moves < 2:
                    hint.append('nothing moves on the home screen, although the owner chose "Scan" (wants_scan(), heartbeat())')
            else:
                p = ['expected %s, stock shows something else (%s)' % (what, st)]
            if sb['on'] != on:
                p = p + ['the display is switched ' + ('off' if on else 'on, but stock has it off')]
            tries.append((p, hint))
        p, hint = min(tries, key=lambda x: (len(x[0]), len(x[1])))
        bad += ['%s %s: %s' % (act, args, v) for v in p]
        hints |= set(hint)
    return bad, sorted(hints), n


def stock_cache(root, stock_image, scen, target=T.NU):
    src = ''.join(inspect.getsource(f) for f in (run_, boot, mark_stack, stack_left)) + repr((target, ENGINE_SIZE)) + ''.join(p.read_text(encoding='utf-8') for p in sorted(Path(E.__file__).parent.glob('r7emu*.py')))
    return (root / 'build' / ('stock_runs_%s.pkl' % target.name),
            {n: hashlib.sha256(repr(s).encode() + src.encode() + stock_image).hexdigest() for n, s in scen.items()})


def check(root, stock_image, image, theme, quick=False, say=print, target=T.NU, workers=None):
    """Returns (ok, report lines)."""
    t0 = time.time()
    meter = [tuple(p) for p in getattr(theme, 'METER_POINTS', [])], art.c565(getattr(theme, 'METER_OFF', (0, 0, 0)))
    if len(meter[0]) != 8 or not all(0 <= x < 176 and 0 <= y < 60 for x, y in meter[0]):
        return False, ['FAIL theme.py needs METER_POINTS: 8 (x, y) points, one inside each signal bar, and METER_OFF: the colour of an unlit bar']
    scen = scenarios(quick, target)
    path, key = stock_cache(root, stock_image, scen, target)
    try:
        cache = pickle.loads(path.read_bytes())           # our own results from an earlier run; stock never changes
    except (OSError, pickle.PickleError, EOFError):
        cache = {}
    jobs = [(damage(image, target) if n == DAMAGED else image, 'theme', n, scen[n], target.name) for n in scen] + [(stock_image, 'stock', n, scen[n], target.name) for n in scen if key[n] not in cache]
    jobs.sort(key=lambda j: -sum(s[2] for s in j[3][1]))
    names = list(SELF_TESTS)[:2 if quick else None]
    res, lines, fails, hints, total = {}, [], 0, set(), 0
    with pool(workers) as ex:
        quickest = ex.submit(reaction, (image, stock_image, meter, target.name))
        behind = ex.submit(stale, (image, target.name))
        selfs = [[ex.submit(selftest, (im, w, n, target.name)) for im, w in ((stock_image, 'stock'), (image, 'theme'))] for n in names]
        for r in ex.map(run, jobs):
            res[r['name'], r['which']] = r
            if r['which'] == 'stock' and 'error' not in r:
                cache[key[r['name']]] = r
        path.parent.mkdir(exist_ok=True)
        part = path.with_suffix('.%d' % os.getpid())
        part.write_bytes(pickle.dumps(cache))
        os.replace(part, path)
        res.update({(n, 'stock'): cache[key[n]] for n in scen if key[n] in cache})
        both = [(stock_image, res[n, 'stock'], res[n, 'theme'], meter, target.name) for n in scen]
        tests = [(stock_image, *(f.result() for f in fs), meter, target.name) for fs in selfs]
        for n, (bad, hint, checked) in zip([*scen, *names], [*ex.map(compare, both), *ex.map(compare_selftest, tests)]):
            fails += bool(bad)
            total += checked
            hints |= set(hint)
            lines.append('%-4s %-28s %2d screens' % ('FAIL' if bad else 'ok', n, checked))
            lines += ['       ' + b[:900] for b in bad[:4]] + (['       ... and %d more' % (len(bad) - 4)] if len(bad) > 4 else [])
        react, old = quickest.result(), behind.result()
    ok = lambda w, k: [r[k] for (n, q), r in res.items() if q == w and k in r and n != DAMAGED]  # noqa: E731
    if react is None or react > 150:
        fails += 1
        lines.append('FAIL the alert screen takes %s to appear' % ('forever' if react is None else '%.0f ms' % react))
    if old is None or old > 100:
        fails += 1
        lines.append('FAIL when an alert changes quickly, ' + ('the theme crashes' if old is None else 'a part of the picture is %.0f ms old' % old))
    if ok('theme', 'main_at') and all(ok('theme', 'main_at')) and ok('stock', 'main_at'):
        lines.append('from signal to finished alert: %s ms (stock paints its own from about 43 to 70). Start-up: %.1f s, stock %.1f s. Slowest main loop (gaps of 1 s or more left out): %.0f ms, stock %.0f. Stack left: %d bytes.'
                     % (react, min(ok('theme', 'main_at')) / 1000, min(ok('stock', 'main_at')) / 1000, *(max([v for v in ok(w, 'loop') if v < 1000] or [0]) for w in ('theme', 'stock')), min(ok('theme', 'spare'))))
    lines += ['note ' + h for h in sorted(hints)][:8]
    lines.append('%s: %d scenarios, %d problems, %d screens checked, %.0f s' % ('FAIL' if fails else 'PASS', len(scen) + len(names), fails, total, time.time() - t0))
    return not fails, lines
