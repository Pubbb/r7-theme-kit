"""Builds a theme into a copy of the owner's official firmware file. Never changes the original, never flashes.

What goes where:
  * the engine, the theme and its art are added after the end of the display program (targets.py: stock_pad to limit)
  * one call in the main loop, "update the display", goes through a hook: for the home screen and radar/laser
    alerts stock still runs as usual but its drawing is silenced, then the theme is painted
  * the 8 lowest-level display routines get that silence switch, stock's own scan bar is switched off,
    and the boot logo call goes to the theme's start-up sequence
  * the start-up self test runs as always with its drawing silenced; each wait inside it paints a picture first
  * a guard checks all added code at every start. If it is damaged, stock's own screens are used
  * the display program gets a higher version number, so the update tool takes it without Recovery Mode
  * radar, GPS, sound and the display program for the other chip stay byte-identical, which is checked before anything is written
"""
import contextlib
import hashlib
import importlib.util
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import r7container as rc
from art import Art, common
from targets import NU

ROOT = Path(__file__).resolve().parent.parent
STOCK_VERSION, FIRST_VERSION = 153, 201           # of the display program; the detector shows 201 as 2.01
CODE_SHA = 'e8cc2ed70445684b34940aaf6e61ba90dea3ef167552de35b895f6a532e36f28'      # stock v1.53, all sections except the camera database
# its sections: name, header word, length. GPSD is the camera database
LAYOUT = [('HEADER', 1, 0), ('SNDD', 12, 2097152), ('ui_nu', None, 194776), ('dsp_nu', None, 114656), ('gps_nu', None, 40620), ('sound_dbnu', None, 2097152),
          ('GPSD', 12, None), ('STUI', 12, 200680), ('STDS', 12, 122788), ('STGP', 12, 43812), ('STSD', 12, 2097152), ('NMGF', 0, 100)]
HOLD_STEPS = 14                                   # the start-up picture stays 14 x 50 ms
HOOKS_LEN = 0x80                                  # room for hooks(), behind the guard; the art follows
RUST_TESTED = '1.100.1'


class Problem(Exception):
    """something the person or agent has to fix; shown without a traceback"""


def need(ok, what):
    """Proofs about the file that gets flashed. Not `assert`, which python -O leaves out."""
    if not ok:
        raise Problem('Stopped, because this must be true for a safe build and is not: ' + what)


def is_stock(data):
    """Unmodified R7 v1.53? Uniden reissues it with newer camera databases, so that one section may differ."""
    h = hashlib.sha256()
    try:
        secs = rc.parse(data)
        if [(t['name'], t.get('hdr_field', t.get('flags')), None if t['name'] == 'GPSD' else t['length']) for t in secs] != LAYOUT:
            return False
        db = next(t for t in secs if t['name'] == 'GPSD')
        if db['length'] % 4 or db['info_tail']['ident'] != 'LRDB' or not db['info_tail']['poi_count']:
            return False
        for t in secs:
            if t['name'] not in ('HEADER', 'GPSD'):
                h.update(t['name'].encode() + data[t['payload_off']:t['payload_off'] + t['padded']] + bytes.fromhex(t.get('trailer', '')))
    except (ValueError, KeyError, struct.error, IndexError):
        return False
    return h.hexdigest() == CODE_SHA


def stock_file():
    found = [p for p in sorted((ROOT / 'firmware').glob('*.bin')) if is_stock(p.read_bytes())]
    if not found:
        raise Problem('There is no original R7 v1.53 firmware in firmware/. Run:  python kit.py setup <the zip from Uniden>')
    return found[-1], found[-1].read_bytes()


def check_name(name):
    """_nu and _st at the end of a file name say which chip it is for"""
    if name.lower().endswith(('_nu', '_st')):
        raise Problem('A theme name must not end in _nu or _st: that is how finished files show which display chip they are for.')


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
    need(off % 2 == 0 and abs(off) < 1 << 24, 'a jump reaches its target')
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


def compile_theme(gen, theme_rs, at, folder):
    """Works in a folder of its own, so that two builds of a theme at the same time can't mix their files. The result (or all.rs with the error) ends up in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='run_', dir=folder))
    try:
        return compile_in(work, gen, theme_rs, at)
    except Problem as e:
        raise Problem(str(e).replace(str(work), str(folder))) from None
    finally:
        for p in work.glob('all.*'):
            with contextlib.suppress(OSError):              # only for people to look at
                os.replace(p, folder / p.name)
        shutil.rmtree(work, ignore_errors=True)


def compile_in(work, gen, theme_rs, at):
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


def addresses(t):
    """Where stock keeps things, as AT_... constants for engine.rs."""
    at = {k: getattr(t, k) for k in ('engine_ram lcd_cmd lcd_data alert bands others popup1 popup2 gps status left_box settings dark dark2 '
                                     'screen redraw clock battery gun sweep city').split()}
    at.update((k, t.base + getattr(t, k)) for k in ('font1', 'font2', 'font9', 'photo_label'))
    return ''.join('const AT_%s: u32 = 0x%x;\n' % (k.upper(), v) for k, v in at.items()) + 'const SLICE: i32 = %d;\nconst FIRST_SLICE: i32 = %d;\nconst TEST_DRAW: i32 = %d;\n' % (t.slice, t.first_slice, t.test_draw)


def load(reg, value):
    """Thumb-2 movw + movt: register = 32-bit value"""
    return movw(reg, value & 0xFFFF) + movw(reg, value >> 16, 0xF2C0)


def movw(reg, v, op=0xF240):
    return struct.pack('<HH', op | (v >> 11 & 1) << 10 | v >> 12, (v >> 8 & 7) << 12 | reg << 8 | v & 0xFF).hex() + ' '


def stock_lcd(t):
    """The display routines exactly as they must be in the original, with the address the pixel data goes to."""
    if t.lcd_data - t.lcd_cmd == 1:
        window, put = '%02x21 4ff0c042 1170 5070 %02x21 5170 7047', '0112 4ff0c042 5170 5070 7047'
    else:                                                      # here that address is a number after the code
        port = ' 0000 ' + struct.pack('<I', t.lcd_data).hex()
        window, put = '%02x21 4ff0c042 1170 024a 1070 %02x21 1170 7047' + port, '0112 024a 1170 1070 7047' + port
    return {k: bytes.fromhex(v) for k, v in dict(begin='5c20 4ff0c041 0870 7047', setx=window % (0x15, 175), sety=window % (0x75, 59), put=put).items()}


def assemble(src, start, end, pool=()):
    """Hex as it is; a number is a call to that address, ('jump', x) goes there without coming back, ('load', r, n) is: register r = number n of `pool`,
    which stands at the very end. Every piece starts on a multiple of 4."""
    out, at, end = b'', {}, end - 4 * len(pool)
    for k, parts in src.items():
        at[k] = start + len(out)
        for x in parts:
            here = start + len(out)
            if isinstance(x, str):
                out += bytes.fromhex(x)
            elif isinstance(x, int):
                out += branch(here, x)
            elif x[0] == 'jump':
                out += branch(here, x[1], link=False)
            else:
                far = end + 4 * x[2] - (here + 4 & ~3)
                need(0 <= far < 1024 and far % 4 == 0 and x[1] < 8, 'a number can be loaded from the end of the guard')
                out += struct.pack('<H', 0x4800 | x[1] << 8 | far // 4)
        out += b'\0' * (-len(out) % 4)
    need(len(out) <= end - start, 'the added instructions fit in their place')
    return out + b'\xff' * (end - start - len(out)) + struct.pack('<%dI' % len(pool), *pool), at


def hooks(t, syms, boot_frames, boot_ms):
    """The few instructions that connect stock to the engine. Hex on the left, meaning on the right; an address is a call to it."""
    out, at = assemble({
        'update': ['70b5', syms['classify'],                                # save registers; r0 = whose screen is it?
                   '0446 ' + load(5, t.engine_ram),                         # r4 = answer, r5 = the gate
                   '0cb1 0121 2970',                                        # ours: close the gate
                   t.update,                                                # stock does all its work, unseen if the gate is closed
                   '0021 2970 2046', syms['render'],                        # open the gate; paint(answer)
                   '70bd'],                                                 # restore and return
        'boot': ['10b5 0024', '2046', syms['boot_frame'],                   # r4 = 0; again: boot_frame(r4)
                 '%02x20' % boot_ms, t.delay_ms,                            # wait
                 '641c %02x2c f6db' % boot_frames, '10bd'],                 # r4 += 1; if r4 < boot_frames: again; return
        'test': ['10b5 0120', syms['test_switch'], t.test, '0020', syms['test_switch'], '10bd'],
        # stock's self test keeps r4 = which signal, r6 = which strength, r8 = number for the left-hand box
        'wait': ['08b5 0021 ' + load(3, t.base + t.test_waits[3] + 6) + '9e45 02d3',       # r0 = ms (from stock), r1 = 0; called for the title: skip the next line
                 '611c 3246 4346',                                          # r1 = r4 + 1, r2 = r6, r3 = r8
                 syms['test_wait'], t.delay_ms, '08bd'],
        'nothing': ['7047']}, t.guard[1], t.guard[1] + HOOKS_LEN)
    return out, {**at, 'start_up': syms['start_up']}


def added_sum(b):
    n = 0
    for w, in struct.iter_unpack('<I', b):
        n = (n * 33 + w) & 0xFFFFFFFF
    return n


def guard(t, high, added):
    """The part that has to work even when everything behind it is missing or damaged. On the Nuvoton chip it fits in bytes that stock leaves blank.
    'check' runs at every start: r2 = r2 * 33 + word over all that was added behind the guard. Only if the sum is right is gate + 3 set to 1,
    and only then do the others go to the theme. If not, they go where stock went, and the detector shows stock's own screens."""
    GATE, BEGIN, WORDS, SUM = range(4)                          # the four numbers at the end

    def gated(body):                                           # r1 = byte at the gate; if set, jump over the body to the final "return"
        n = len(bytes.fromhex(body)) - 2                       # ... with cbnz r1
        need(n % 2 == 0 and 0 <= n < 64, 'a hook is short enough to jump over')
        return [('load', 1, GATE), '0978 ' + struct.pack('<H', 0xB901 | n // 2 << 3).hex(), body, '7047']

    # The original routines, with the same registers left behind. Data goes to r2 + 1 on one chip; the other needs a new r2.
    near = t.lcd_data - t.lcd_cmd
    need(t.lcd_cmd == 0x60000000 and (near == 1 or t.lcd_data & 0xFFFF == 0), 'the hooks can form the display addresses')
    to_data = '' if near == 1 else movw(2, t.lcd_data >> 16, 0xF2C0)       # movt r2
    data = lambda reg: struct.pack('<H', 0x7010 | (near == 1) << 6 | reg).hex() + ' '                # noqa: E731    display data = register
    window = lambda cmd, last: '%02x21 4ff0c042 1170 ' % cmd + to_data + data(0) + '%02x21 ' % last + data(1)      # noqa: E731
    either = lambda ours, stocks: [('load', 3, GATE), 'db78 012b 01d1', ('jump', ours), ('jump', stocks)]          # noqa: E731    r3 = gate + 3; 1: ours
    return assemble({
        'begin': gated('5c20 4ff0c041 0870'),                               # command 0x5c: pixels follow
        'setx': gated(window(0x15, 175)),                                   # command 0x15: from column r0 to 175
        'sety': gated(window(0x75, 59)),                                    # command 0x75: from line r0 to 59
        'put': gated('0112 4ff0c042 ' + to_data + data(1) + data(0)),       # pixel: high byte, low byte
        'update': either(high['update'], t.update),
        'boot': either(high['boot'], t.boot_logo),
        'test': either(high['test'], t.test),
        'wait': either(high['wait'], t.delay_ms),
        'scan': either(high['nothing'], t.scan),
        'check': [('load', 3, GATE), '01b5', ('load', 0, BEGIN), ('load', 1, WORDS), '0022',       # keep r0; r2 = 0
                  '50f804cb 02eb4212 6244 0139 f8d1',                       # again: r2 = r2 * 33 + next word; one less; not 0: again
                  '1970', ('load', 0, SUM), '9042 01d1 4ff00101 d970 01d1',                # gate open; is r2 the right sum? gate + 3 = 1, or 0; if 0 skip the next
                  high['start_up'],
                  'bde80140', ('jump', t.set_colour)]},                     # r0 back; on to what stock wanted to call
        *t.guard, (t.engine_ram, t.base + t.guard[1], len(added) // 4, added_sum(added)))


def next_version():
    """Every file gets a higher number than the last, as the update tool skips a number that is already on the detector."""
    seen = [int(m[1]) for p in (ROOT / 'out').glob('R7_v*_*.bin') for m in [re.match(r'R7_v(\d+)_', p.name)] if m]
    return max([v for v in seen if v < 1000] + [FIRST_VERSION - 1]) + 1


def build(name, target=NU, version=FIRST_VERSION):
    """Returns (finished file, info). Writes only into build/."""
    t = target
    check_name(name)
    need(t.name != 'st' or t.base + t.limit <= 0x08040000, 'the theme ends before 0x08040000 (an update may never have erased the flash after that)')
    _, stock = stock_file()
    folder, theme = load_theme(name)
    frames, boot_ms, frame_ms = (getattr(theme, k, d) for k, d in (('BOOT_FRAMES', 20), ('BOOT_MS', 60), ('FRAME_MS', 60)))
    if not (1 <= frames <= 60 and 20 <= boot_ms <= 200 and frames * (boot_ms + 15) <= 2600):
        raise Problem('Start-up too long: BOOT_FRAMES x (BOOT_MS + 15) must stay under 2600 ms, because the radar only starts afterwards.')
    if not 40 <= frame_ms <= 200:
        raise Problem('FRAME_MS must be 40 to 200.')
    u = {s['name']: s for s in rc.parse(stock)}[t.section]
    need((u['length'], u['padded']) == (t.stock_len, t.stock_pad), 'the display program has the length in targets.py')
    key, start = rc.KEYS[t.section], u['payload_off']
    plain = bytearray(rc.descramble(stock[start:start + t.stock_pad], key))
    orig = bytes(plain)
    need(all(struct.pack('<I', t.base + f) in orig for f in (t.font1, t.font2, t.font9)), 'stock points at its fonts, so `base` is right')
    art_at = t.guard[1] + HOOKS_LEN
    a = Art(t.base + art_at, folder)
    common(a, getattr(theme, 'BAND_COLOURS', {}), t)
    a.number('BOOT_FRAMES', frames)
    used = len(a.b)
    try:
        theme.art(a)
    except AssertionError as e:
        raise Problem('Art: %s' % e)
    a._add(None, b'', 16)
    gen = addresses(t) + a.rust() + 'const FRAME_TICKS: u32 = %d;\n' % (frame_ms * 10)
    code_at = art_at + len(a.b)
    code, syms = compile_theme(gen, folder / 'theme.rs', t.base + code_at, ROOT / 'build' / (name if t.name == 'nu' else name + '_' + t.name))
    hk, high = hooks(t, {k: v - t.base for k, v in syms.items()}, frames, boot_ms)
    added = hk + bytes(a.b) + code
    added += b'\xff' * (-len(added) % 4)
    first, at = guard(t, high, added)
    lcd = stock_lcd(t)
    need(sorted(t.lcd.values()) == sorted([*lcd] * 2) and all(orig[x:x + len(lcd[k])] == lcd[k] for x, k in t.lcd.items()),
         'the display routines are those of this program, and use lcd_cmd and lcd_data')
    patches = {x: branch(x, at[k], link=False) for x, k in t.lcd.items()}
    for x, old, new in ((t.update_call, t.update, at['update']), (t.boot_call, t.boot_logo, at['boot']), (t.test_call, t.test, at['test']),
                        (t.scan_call, t.scan, at['scan']), (t.check_call, t.set_colour, at['check']), *((w, t.delay_ms, at['wait']) for w in t.test_waits)):
        need(plain[x:x + 4] == branch(x, old), 'the call to replace is at 0x%x' % x)
        patches[x] = branch(x, new)
    need(plain[t.hold_at:t.hold_at + 2].hex() == '142c', 'the logo wait (cmp r4, #20) is where targets.py says')
    patches[t.hold_at] = struct.pack('<H', 0x2C00 | HOLD_STEPS)
    old_mark, new_mark = (struct.pack('<H', 7 << 10 | v) for v in (STOCK_VERSION, version))        # model 7 = R7. The program carries it, and so does the end of its section
    trailer = start + t.stock_pad
    need(plain[t.version_at:t.version_at + 2] == old_mark == stock[trailer:trailer + 2], 'both version marks are where targets.py says')
    need(STOCK_VERSION < version < 1000, 'the version number is above that of stock and fits')
    patches[t.version_at] = new_mark
    for x, b in patches.items():
        plain[x:x + len(b)] = b
    need(set(orig[t.guard[0]:]) <= {0xff}, 'the place of the guard is blank')
    new = bytes(plain[:t.guard[0]]) + first + added
    need(len(new) == t.guard[1] + len(added) and new[:t.guard[0]] == plain[:t.guard[0]], 'the guard ends where the rest begins')
    padded = rc.pad_len(len(new))
    room = t.limit - rc.pad_len(1) - code_at + len(a.b) - used
    if padded > t.limit:
        big = sorted(a.sizes.items(), key=lambda kv: -kv[1])[:6]
        raise Problem('Too big by %d bytes. Largest art: %s' % (padded - t.limit, ', '.join('%s %d' % kv for kv in big)))
    touched = {i for x, b in patches.items() for i in range(x, x + len(b))}
    need({i for i in range(t.stock_len) if new[i] != orig[i]} <= touched, 'nothing else in the display program changed')
    if u['hdr_off'] is None:                                   # the length is in the file header, or else just before the section
        head = struct.pack('<I', stock[3] << 24 | len(new)) + stock[4:start]
    else:
        head = stock[:start - 4] + struct.pack('<I', len(new))
    out = head + rc.scramble(new, key) + rc.ff_pad(key, padded - len(new)) + new_mark + stock[trailer + 2:]
    for x, y in zip(rc.parse(stock), rc.parse(out), strict=True):
        want = new_mark.hex() + x['trailer'][4:] if x['name'] == t.section else x.get('trailer')
        need(x['name'] == y['name'] and want == y.get('trailer'), 'section %s is still in its place' % x['name'])
        if x['name'] == 'HEADER' and t.section == 'ui_nu':
            need(x['flags'] == y['flags'] and x['lengths'][1:] == y['lengths'][1:], 'only one length in the file header changed')
        elif x['name'] != t.section:
            need(stock[x['payload_off'] - x['hdr_len']:x['end']] == out[y['payload_off'] - y['hdr_len']:y['end']], 'section %s is unchanged' % x['name'])
    return out, dict(art=len(a.b) - used, code=len(code), room=room, left=t.limit - padded, changed=sum(map(len, patches.values())), places=len(patches), version=version)
