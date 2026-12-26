"""R7 theme kit.

  python kit.py setup [official.zip or .bin]   check this computer and store the official firmware
  python kit.py new <theme>                    start a theme as a copy of the example
  python kit.py preview <theme> [--gif]        build it and save pictures of every screen in out/
  python kit.py play <theme>                   live window with fake radar signals
  python kit.py check <theme> [--quick]        compare it with stock (--quick is for while you work)
  python kit.py build <theme>                  full check, then write the file to flash in out/

Nothing here can flash a detector, download anything, or change the official file.
"""
import argparse
import hashlib
import shutil
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / 'kit'))
OUT = ROOT / 'out'


def setup(a):
    ok = True

    def line(good, text):
        nonlocal ok
        ok &= good
        print('%-5s %s' % ('ok' if good else 'TODO', text))
    line(sys.version_info >= (3, 10), 'Python %d.%d (3.10 or newer needed)' % sys.version_info[:2])
    for m, p in (('numpy', 'numpy'), ('PIL', 'pillow'), ('unicorn', 'unicorn')):
        try:
            __import__(m)
            line(True, 'package ' + p)
        except ImportError:
            line(False, 'package %s: run  python -m pip install -r requirements.txt' % p)
    if not ok:
        return 1
    import build as B
    try:
        v = B.rust('--version').stdout.split()[1]
        root = Path(B.rust('--print', 'sysroot').stdout.strip())
        line(any(root.glob('lib/rustlib/*/bin/rust-lld*')), 'linker that comes with Rust')
        libs = B.rust('--print', 'target-libdir', '--target', 'thumbv7em-none-eabi').stdout.strip()
        line(v == B.RUST_TESTED or any(Path(libs).glob('libcore-*')), 'Rust %s%s' % (v, '' if v == B.RUST_TESTED else ' (tested: %s, see "Set up" in README.md)' % B.RUST_TESTED))
    except B.Problem as e:
        line(False, str(e))
    if a.file:
        src = Path(a.file)
        if not src.exists():
            raise B.Problem('No such file: %s' % src)
        # a folder such as Downloads: try the files in it that are named like Uniden's
        tries = [p for p in sorted(src.iterdir()) if p.is_file() and p.name.lower().startswith('r7') and p.suffix.lower() in ('.zip', '.bin')] if src.is_dir() else [src]
        if not tries:
            raise B.Problem('No R7 firmware (R7_....zip) in %s. Give the path of the file you downloaded.' % src)
        files, good = {}, []
        for p in tries:
            files = {p.name: p.read_bytes()}
            if zipfile.is_zipfile(p):
                with zipfile.ZipFile(p) as z:
                    files = {n.rsplit('/', 1)[-1]: z.read(n) for n in z.namelist() if n.lower().endswith('.bin')}
            good = [n for n in files if B.is_stock(files[n])]
            if good:
                break
        if not good:
            raise B.Problem(('Nothing in the folder %s is' if src.is_dir() else '%s is not') % src.name + ' the original R7 v1.53 firmware. Other models, other versions and modified files cannot be used.')
        (ROOT / 'firmware').mkdir(exist_ok=True)
        (ROOT / 'firmware' / good[0]).write_bytes(files[good[0]])
    try:
        line(True, 'official firmware, unmodified: ' + B.stock_file()[0].name)
    except B.Problem:
        line(False, 'official firmware: download "Firmware Update V1.53" for the R7 from Uniden (see README.md), then run  python kit.py setup <the zip>')
    print('Ready.' if ok else 'Not ready yet.')
    return 0 if ok else 1


def new(a):
    import build as B
    if not a.theme.isidentifier() or not a.theme.isascii():
        raise B.Problem('Use only letters, digits and _ in the name.')
    to = ROOT / 'themes' / a.theme
    if to.exists():
        raise B.Problem('themes/%s already exists.' % a.theme)
    shutil.copytree(ROOT / 'themes' / 'night_grid', to, ignore=shutil.ignore_patterns('__pycache__'))
    print('Created themes/%s. Edit theme.py (art, colours) and theme.rs (layout, animation).' % a.theme)
    return 0


RISK = '''USE AT YOUR OWN RISK. Flashing this can leave your detector unusable. You alone are responsible for what you flash and
how you use it; the authors are not responsible for bricked detectors, missed alerts, tickets or any other loss.
This method was tested on one detector only: a Uniden R7 with firmware 153.150.127 and the Nuvoton display chip.
Your theme itself has only been tested in an emulator.'''


def make(name, version=None):
    import build as B
    import r7emu as E
    out, info = B.build(name, version or B.FIRST_VERSION)
    print('Built %s: art %d bytes, code %d, %d of %d bytes still free. %d stock bytes changed in %d places.'
          % (name, info['art'], info['code'], info['left'], info['room'], info['changed'], info['places']), flush=True)
    return out, info, E.load_ui(B.stock_file()[1]), E.load_ui(out), B.load_theme(name)[1]


def preview(a):
    _, _, _, image, _ = make(a.theme)
    import preview as P
    OUT.mkdir(exist_ok=True)
    for p in P.save(image, OUT / a.theme, a.gif):
        print('saved', p)
    return 0


def play(a):
    _, _, _, image, _ = make(a.theme)
    import r7emu as E
    E.play(image, a.theme)
    return 0


def check(a):
    _, _, stock, image, theme = make(a.theme)
    import checker as C
    ok, lines = C.check(ROOT, stock, image, theme, a.quick)
    print('\n'.join(lines))
    return 0 if ok else 1


def build(a):
    import build as B
    out, info, stock, image, theme = make(a.theme, B.next_version())
    print('Running the full check. This takes a few minutes.', flush=True)
    import checker as C
    ok, lines = C.check(ROOT, stock, image, theme)
    if not ok:
        print('\n'.join(x for x in lines if not x.startswith('ok ')))
        print('No file was written, because the check failed.')
        return 1
    OUT.mkdir(exist_ok=True)
    p = OUT / ('R7_v%d_%s_%s.bin' % (info['version'], a.theme, time.strftime('%Y%m%d_%H%M%S')))
    p.write_bytes(out)
    p.with_suffix('.txt').write_text('\n'.join(['theme:   ' + a.theme, 'version: %d (stock is 153)' % info['version'], 'made from: ' + B.stock_file()[0].name, 'sha256:  ' + hashlib.sha256(out).hexdigest(),
                                                'size:    %d bytes' % len(out), '%d stock bytes changed in %d places' % (info['changed'], info['places']), '', RISK, ''] + lines) + '\n')
    print('\n'.join(x for x in lines if not x.startswith('ok ')))
    print('\nReady to flash: %s\n\n%s\n\nRead docs/FLASHING.md first. This file contains Uniden\'s firmware: keep it to yourself and share themes/%s instead.' % (p, RISK, a.theme))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True, metavar='command')
    for fn in (setup, new, preview, play, check, build):
        s = sub.add_parser(fn.__name__)
        s.set_defaults(fn=fn)
        if fn is setup:
            s.add_argument('file', nargs='?')
        else:
            s.add_argument('theme')
        if fn is preview:
            s.add_argument('--gif', action='store_true', help='also save a one-minute drive as a GIF')
        if fn is check:
            s.add_argument('--quick', action='store_true')
    a = ap.parse_args()
    try:
        return a.fn(a)
    except Exception as e:
        if type(e).__name__ != 'Problem':
            raise
        print(e)
        return 1


if __name__ == '__main__':
    sys.exit(main())
