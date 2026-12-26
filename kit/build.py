"""Builds a theme into a copy of the owner's official firmware file. Never changes the original, never flashes.

What goes where:
  * the engine, the theme and its art are added after the end of the display program (0x2fa00 to 0x3f800)
  * one call in the main loop, "update the display", goes through a hook: for the home screen and radar/laser
    alerts stock still runs as usual but its drawing is silenced, then the theme is painted
  * the 8 lowest-level display routines get that silence switch, stock's own scan bar is switched off,
    and the boot logo call goes to the theme's start-up sequence
  * the start-up self test runs as always with its drawing silenced; each wait inside it paints a picture first
  * a guard in 296 blank bytes at 0x2f8d8 checks all added code at every start. If it is damaged, stock's own screens are used
  * the display program gets a higher version number, so the update tool takes it without Recovery Mode
  * radar, GPS, sound and the second display program stay byte-identical, which is checked before anything is written
"""
import hashlib
import importlib.util
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import r7container as rc
from art import Art, common

ROOT = Path(__file__).resolve().parent.parent
CODE_SHA = 'e8cc2ed70445684b34940aaf6e61ba90dea3ef167552de35b895f6a532e36f28'      # stock v1.53, all sections except the camera database
STOCK_LEN, STOCK_PAD = 0x2f8d8, 0x2fa00
LIMIT = 0x3f800                                   # the firmware keeps its own data in this flash page
GUARD_AT, HOOKS_AT, ART_AT = STOCK_LEN, 0x2fa00, 0x2fb40
VERSION_AT, STOCK_VERSION, FIRST_VERSION = 0x400, 7 << 10 | 153, 201      # model << 10 | version; the detector shows 201 as 2.01
CHECK_CALL, SET_COLOUR = 0x5052, 0x9d60           # the first call of the boot screen routine, also made after a watchdog restart
UPDATE_CALL, UPDATE = 0x1c05c, 0x700c             # main loop: update the display
SCAN_CALL, SCAN = 0x9296, 0x58dc                  # stock's scan bar
BOOT_CALL, BOOT_LOGO = 0x505e, 0x6dd4
HOLD_AT, HOLD_STEPS, DELAY_MS = 0x5076, 14, 0xf570      # the start-up picture stays 14 x 50 ms
TEST_CALL, TEST = 0x5088, 0x50e4                  # start-up self test, and the waits inside it:
TEST_WAITS = (0x50f6, 0x5108, 0x511c, 0x5140, 0x53ca, 0x53ee, 0x5408)      # the first four belong to the title
GATE = 0x20001200                                 # same as ST in engine.rs
LCD = {0x1785c: 'begin', 0x17866: 'begin', 0x17870: 'setx', 0x17880: 'setx', 0x17890: 'sety', 0x178a0: 'sety',
       0x17932: 'put', 0x1793e: 'put'}
RUST_TESTED = '1.100.1'


class Problem(Exception):
    """something the person or agent has to fix; shown without a traceback"""


def is_stock(data):
    """Unmodified R7 v1.53? Uniden reissues it with newer camera databases, so that one section may differ."""
    h = hashlib.sha256()
    try:
        for t in rc.parse(data):
            if t['name'] not in ('HEADER', 'GPSD'):
                h.update(t['name'].encode() + data[t['payload_off']:t['payload_off'] + t['padded']] + bytes.fromhex(t.get('trailer', '')))
    except (AssertionError, ValueError, KeyError, struct.error, IndexError):
        return False
    return h.hexdigest() == CODE_SHA


def stock_file():
    found = [p for p in sorted((ROOT / 'firmware').glob('*.bin')) if is_stock(p.read_bytes())]
    if not found:
        raise Problem('There is no original R7 v1.53 firmware in firmware/. Run:  python kit.py setup <the zip from Uniden>')
    return found[-1], found[-1].read_bytes()


def load_theme(name):
    d = ROOT / 'themes' / name
    if not (d / 'theme.py').exists():
        raise Problem('No theme called %r. Themes here: %s' % (name, ', '.join(p.parent.name for p in ROOT.glob('themes/*/theme.py'))))
    spec = importlib.util.spec_from_file_location('theme_' + name, d / 'theme.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return d, m


def branch(src, dst, link=True):
    """Thumb-2 bl / b.w instruction"""
    off = dst - (src + 4)
    assert off % 2 == 0 and abs(off) < 1 << 24
    s_ = off >> 24 & 1
    j1, j2 = 1 ^ (off >> 23 & 1) ^ s_, 1 ^ (off >> 22 & 1) ^ s_
    return struct.pack('<HH', 0xF000 | s_ << 10 | off >> 12 & 0x3FF, (0xD000 if link else 0x9000) | j1 << 13 | j2 << 11 | off >> 1 & 0x7FF)


_exe = []


def rust(*args, **kw):
    """Runs rustc: R7_RUSTC if set, else the tested version if rustup has it, else whatever is installed."""
    if not _exe:
        own = os.environ.get('R7_RUSTC')
        pinned = ['rustc', '+' + RUST_TESTED]
        _exe[:] = own.split() if own else ['rustc']
        if not own and shutil.which('rustup') and shutil.which('rustc'):
            have = subprocess.run(['rustup', 'toolchain', 'list'], capture_output=True, text=True).stdout
            if any(line.startswith(RUST_TESTED + '-') for line in have.splitlines()):
                _exe[:] = pinned
    if not shutil.which(_exe[0]):
        raise Problem('Rust is not installed. See "Set up" in README.md.')
    return subprocess.run([*_exe, *args], capture_output=True, text=True, **kw)


def compile_theme(gen, theme_rs, at, work):
    work.mkdir(parents=True, exist_ok=True)
    eng = ROOT / 'engine'
    read = lambda p: p.read_text(encoding='utf-8')  # noqa: E731
    body = gen + read(eng / 'engine.rs') + '\n// ======== theme.rs ========\n' + read(theme_rs)
    target = 'thumbv7em-none-eabi'
    libdir = Path(rust('--print', 'target-libdir', '--target', target).stdout.strip() or '.')
    corelib = sorted(libdir.glob('libcore-*.rlib'))
    heads = [('built-in support', '#![feature(no_core, lang_items, intrinsics, rustc_attrs)]\n#![allow(internal_features, dead_code)]\n#![no_core]\n#![no_std]\n'
              '#![no_builtins]\n#![crate_type = "rlib"]\n' + read(eng / 'mini.rs'), [])]
    if corelib:
        heads.append(('Rust core library', '#![allow(dead_code)]\n#![no_std]\n#![no_builtins]\n#![crate_type = "rlib"]\n' + read(eng / 'with_core.rs'),
                      [str(corelib[0]), *map(str, libdir.glob('libcompiler_builtins-*.rlib'))]))
    errs = []
    for how, head, libs in heads:
        (work / 'all.rs').write_text(head + body, encoding='utf-8')
        r = rust('--target', target, '-C', 'opt-level=2', '-C', 'overflow-checks=off', '-C', 'panic=abort', '--emit=obj', '-o', str(work / 'all.o'),
                 str(work / 'all.rs'), env=dict(os.environ, RUSTC_BOOTSTRAP='1'))
        if r.returncode == 0:
            break
        errs.append('--- with %s:\n%s' % (how, r.stderr[-3500:]))
    else:
        have = rust('--version').stdout.split()[1:2]
        first = next(i for i, l in enumerate((head + body).splitlines(), 1) if '======== theme.rs' in l)
        raise Problem('\n'.join(errs) + '\n\nThe theme did not compile. In build/.../all.rs your theme.rs starts at line %d.' % (first + 1)
                      + ('' if have == [RUST_TESTED] else '\nIf the errors are about lang items: this kit was tested with Rust %s and you have %s. See "Set up" in README.md.'
                         % (RUST_TESTED, ' '.join(have))))
    (work / 'link.ld').write_text('ENTRY(render)\nSECTIONS { . = 0x%x; .text : { *(.text .text.* .rodata .rodata.*) }\n'
                                  '.data : { *(.data .data.* .bss .bss.*) }\n/DISCARD/ : { *(.ARM.* .comment .note.*) } }\n' % at)
    root = Path(rust('--print', 'sysroot').stdout.strip())
    lld = next((p for p in root.glob('lib/rustlib/*/bin/rust-lld*') if p.is_file()), None)
    if lld is None:
        raise Problem('rust-lld was not found. Install Rust with rustup (https://rustup.rs), not from a Linux package manager.')
    r = subprocess.run([str(lld), '-flavor', 'gnu', '-T', str(work / 'link.ld'), '--gc-sections', *sum((['-u', x] for x in ('boot_frame', 'classify', 'test_switch', 'test_wait', 'start_up')), []),
                        '-o', str(work / 'all.elf'), str(work / 'all.o'), *libs], capture_output=True, text=True)
    if r.returncode:
        raise Problem('Linking failed. If it says "undefined symbol: core::panicking...", theme.rs divides by a variable or indexes an array.\n' + r.stderr[-2500:])
    e = (work / 'all.elf').read_bytes()
    shoff, = struct.unpack_from('<I', e, 32)
    n, strx = struct.unpack_from('<HH', e, 48)
    sh = [struct.unpack_from('<10I', e, shoff + i * 40) for i in range(n)]
    name = lambda t, o: e[sh[t][4] + o:e.index(b'\0', sh[t][4] + o)].decode()  # noqa: E731
    secs = {name(strx, h[0]): h for h in sh}
    text = secs['.text']
    if text[3] != at or secs.get('.data', (0,) * 10)[5]:
        raise Problem('theme.rs uses a static variable. There is no room for those: use v(0..15) and set() instead.')
    syms = {}
    for i in range(secs['.symtab'][5] // 16):
        nm, val, *_ = struct.unpack_from('<IIIBBH', e, secs['.symtab'][4] + i * 16)
        syms[name(secs['.symtab'][6], nm)] = val & ~1
    return e[text[4]:text[4] + text[5]], syms


def assemble(src, start, end):
    """Hex as it is; a number is a call to that address, ('jump', x) goes there without coming back. Every piece starts on a multiple of 4."""
    out, at = b'', {}
    for k, parts in src.items():
        at[k] = start + len(out)
        for x in parts:
            here = start + len(out)
            out += bytes.fromhex(x) if isinstance(x, str) else branch(here, x) if isinstance(x, int) else branch(here, x[1], link=False)
        out += b'\0' * (-len(out) % 4)
    assert len(out) <= end - start
    return out + b'\xff' * (end - start - len(out)), at


def hooks(syms, boot_frames, boot_ms):
    """The few instructions that connect stock to the engine. Hex on the left, meaning on the right; an address is a call to it."""
    assert GATE == 0x20001200                                  # written into the instructions below
    out, at = assemble({
        'update': ['70b5', syms['classify'],                                # save registers; r0 = whose screen is it?
                   '0446 41f20025 c2f20005',                                # r4 = answer, r5 = GATE
                   '0cb1 0121 2970',                                        # ours: close the gate
                   UPDATE,                                                  # stock does all its work, unseen if the gate is closed
                   '0021 2970 2046', syms['render'],                        # open the gate; paint(answer)
                   '70bd'],                                                 # restore and return
        'boot': ['10b5 0024', '2046', syms['boot_frame'],                   # r4 = 0; again: boot_frame(r4)
                 '%02x20' % boot_ms, DELAY_MS,                              # wait
                 '641c %02x2c f6db' % boot_frames, '10bd'],                 # r4 += 1; if r4 < boot_frames: again; return
        'test': ['10b5 0120', syms['test_switch'], TEST, '0020', syms['test_switch'], '10bd'],
        # stock's self test keeps r4 = which signal, r6 = which strength, r8 = number for the left-hand box
        'wait': ['08b5 0021 45f24613 9e45 02d3',                            # r0 = ms (from stock), r1 = 0; called from before 0x5146, the title: skip the next line
                 '611c 3246 4346',                                          # r1 = r4 + 1, r2 = r6, r3 = r8
                 syms['test_wait'], DELAY_MS, '08bd'],
        'nothing': ['7047']}, HOOKS_AT, ART_AT)
    return out, {**at, 'start_up': syms['start_up']}


def added_sum(b):
    t = 0
    for w, in struct.iter_unpack('<I', b):
        t = (t * 33 + w) & 0xFFFFFFFF
    return t


def guard(high, added):
    """The part that has to work even when everything after 0x2fa00 is missing or damaged. It fits in bytes that stock leaves blank.
    'check' runs at every start: r2 = r2 * 33 + word over all that was added. Only if the sum is right is GATE + 3 set to 1,
    and only then do the others go to the theme. If not, they go where stock went, and the detector shows stock's own screens.
    The four numbers it needs stand at the very end; '49', '4b' and '48' in the first instructions load them from there."""
    rest = '4ff0c042 1170 5070'                                # r2 = display; command r1; data r0
    either = lambda load, ours, stocks: [load + ' db78 012b 01d1', ('jump', ours), ('jump', stocks)]       # noqa: E731    r3 = byte at GATE + 3; 1: ours
    end = HOOKS_AT - 16
    out, at = assemble({
        'begin': ['4549 0978 19b9', '5c20 4ff0c041 0870', '7047'],                   # r1 = byte at GATE, if set: return. command 0x5c: pixels follow
        'setx': ['4149 0978 31b9', '1521', rest, 'af21 5170', '7047'],               # command 0x15: from column r0 to 175
        'sety': ['3b49 0978 31b9', '7521', rest, '3b21 5170', '7047'],               # command 0x75: from line r0 to 59
        'put': ['3549 0978 21b9', '0112 4ff0c042 5170 5070', '7047'],                # pixel: high byte, low byte
        'update': either('304b', high['update'], UPDATE),
        'boot': either('2c4b', high['boot'], BOOT_LOGO),
        'test': either('284b', high['test'], TEST),
        'wait': either('244b', high['wait'], DELAY_MS),
        'scan': either('204b', high['nothing'], SCAN),
        'check': ['1c4b 01b5 1c48 1d49 0022',                                        # r3 = GATE; keep r0; r0 = 0x2fa00, r1 = number of words, r2 = 0
                  '50f804cb 02eb4212 6244 0139 f8d1',                                # again: r2 = r2 * 33 + next word; one less; not 0: again
                  '1970 1948 9042 01d1 4ff00101 d970 01d1',                          # gate open; is r2 the right sum? GATE + 3 = 1 or 0; if 0 skip the next
                  high['start_up'],
                  'bde80140', ('jump', SET_COLOUR)]}, GUARD_AT, end)                 # r0 back; on to what stock wanted to call
    return out + struct.pack('<4I', GATE, HOOKS_AT, len(added) // 4, added_sum(added)), at


def next_version():
    """Every file gets a higher number than the last, as the update tool skips a number that is already on the detector."""
    seen = [int(m[1]) for p in (ROOT / 'out').glob('R7_v*_*.bin') for m in [re.match(r'R7_v(\d+)_', p.name)] if m]
    return max([v for v in seen if v < 1000] + [FIRST_VERSION - 1]) + 1


def build(name, version=FIRST_VERSION):
    """Returns (finished file, info). Writes only into build/."""
    _, stock = stock_file()
    folder, theme = load_theme(name)
    frames, boot_ms, frame_ms = (getattr(theme, k, d) for k, d in (('BOOT_FRAMES', 20), ('BOOT_MS', 60), ('FRAME_MS', 60)))
    if not (1 <= frames <= 60 and 20 <= boot_ms <= 200 and frames * (boot_ms + 15) <= 2600):
        raise Problem('Start-up too long: BOOT_FRAMES x (BOOT_MS + 15) must stay under 2600 ms, because the radar only starts afterwards.')
    if not 40 <= frame_ms <= 200:
        raise Problem('FRAME_MS must be 40 to 200.')
    u = {t['name']: t for t in rc.parse(stock)}['ui_nu']
    key = rc.KEYS['ui_nu']
    plain = bytearray(rc.descramble(stock[u['payload_off']:u['payload_off'] + STOCK_PAD], key))
    orig = bytes(plain)
    a = Art(ART_AT, folder)
    common(a, getattr(theme, 'BAND_COLOURS', {}))
    a.number('BOOT_FRAMES', frames)
    used = len(a.b)
    try:
        theme.art(a)
    except AssertionError as e:
        raise Problem('Art: %s' % e)
    a._add(None, b'', 16)
    gen = a.rust() + 'const FRAME_TICKS: u32 = %d;\n' % (frame_ms * 10)
    code_at = ART_AT + len(a.b)
    code, syms = compile_theme(gen, folder / 'theme.rs', code_at, ROOT / 'build' / name)
    hk, high = hooks(syms, frames, boot_ms)
    added = hk + bytes(a.b) + code
    added += b'\xff' * (-len(added) % 4)
    blank, at = guard(high, added)
    patches = {x: branch(x, at[k], link=False) for x, k in LCD.items()}
    for x, old, new in ((UPDATE_CALL, UPDATE, at['update']), (BOOT_CALL, BOOT_LOGO, at['boot']), (TEST_CALL, TEST, at['test']),
                        (SCAN_CALL, SCAN, at['scan']), (CHECK_CALL, SET_COLOUR, at['check']), *((w, DELAY_MS, at['wait']) for w in TEST_WAITS)):
        assert plain[x:x + 4] == branch(x, old)
        patches[x] = branch(x, new)
    assert plain[VERSION_AT:VERSION_AT + 2] == struct.pack('<H', STOCK_VERSION) and 153 < version < 1000
    number = struct.pack('<H', STOCK_VERSION - 153 + version)
    patches[VERSION_AT] = number
    patches[HOLD_AT] = struct.pack('<H', 0x2C00 | HOLD_STEPS)
    for x, b in patches.items():
        plain[x:x + len(b)] = b
    assert plain[GUARD_AT:] == b'\xff' * (HOOKS_AT - GUARD_AT)
    plain[GUARD_AT:] = blank
    new = bytes(plain) + added
    padded = rc.pad_len(len(new))
    room = LIMIT - rc.pad_len(1) - code_at + len(a.b) - used
    if padded > LIMIT:
        big = sorted(a.sizes.items(), key=lambda kv: -kv[1])[:6]
        raise Problem('Too big by %d bytes. Largest art: %s' % (padded - LIMIT, ', '.join('%s %d' % kv for kv in big)))
    touched = {i for x, b in patches.items() for i in range(x, x + len(b))}
    assert {i for i in range(STOCK_LEN) if new[i] != orig[i]} <= touched
    w0, = struct.unpack_from('<I', stock, 0)
    out = (struct.pack('<I', w0 & 0xFF000000 | len(new)) + stock[4:u['payload_off']] + rc.scramble(new, key)
           + rc.ff_pad(key, padded - len(new)) + number + stock[u['payload_off'] + STOCK_PAD + 2:])
    for x, y in zip(rc.parse(stock), rc.parse(out), strict=True):
        assert x['name'] == y['name']
        if x['name'] != 'ui_nu':
            assert stock[x['payload_off']:x['payload_off'] + x['padded']] == out[y['payload_off']:y['payload_off'] + y['padded']], x['name']
    return out, dict(art=len(a.b) - used, code=len(code), room=room, left=LIMIT - padded, changed=sum(map(len, patches.values())), places=len(patches), version=version)
