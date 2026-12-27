"""Uniden R7 (R-series "old model") firmware container: parse / extract / pack.

Written from scratch for this kit. Used by build.py and r7emu.py; it also works on its own.

Usage (python kit/r7container.py ...):
    info    <fw.bin>                 print section table, prove every byte accounted for
    extract <fw.bin> <outdir>        write payloads + manifest.json (+ *.plain.bin)
    pack    <indir> <out.bin> [--plain]
                                     rebuild container from <indir>/manifest.json.
                                     --plain: re-scramble each <name>.plain.bin with its key
                                     instead of using the scrambled <name>.bin
    selftest <fw.bin>...             extract+pack round trip, must be byte-identical

Container layout (all integers little-endian):
    0x00  u32  ui_nu length | (flags << 24)   flags bit0 = sound DB present
    0x04  u32  dsp_nu length
    0x08  u32  gps_nu length
    [if flags&1] 12-byte section header 'SNDD', u32 12, u32 sound_dbnu length
    ui_nu  payload, padded to pad512(len), + 9-byte trailer  <u16 mv>'DRSWMAI'
    dsp_nu payload, padded, + trailer 'DRSWDSP'
    gps_nu payload, padded, + trailer 'DRSWSUB'
    [sound_dbnu payload (len, unpadded) + 7 bytes 'DRSWSDB']
    tagged sections until EOF, each  <4s tag><u32 hdrlen=12><u32 length>:
        ST**/N2**/N3**/KEYS/LSRS : payload padded to pad512 (BLES: pad1024) + <u16 mv>'DRSW'+tag[:3]
        GPSD/STSD                : payload (length bytes, last 12 = info tail) + 'DRSW'+tag[:3]
        GASD/SUSD                : same, with 2 extra bytes before the terminator
        NMGF                     : header only, hdrlen=0, length=format version (100); last section
pad512(n) = (n//512 + 1)*512 for n != 0 (always adds >=1 byte, a full 512 block if n%512==0).
Pad bytes = scramble(0xFF..., key) i.e. descramble to 0xFF.
mv = (model << 10) | version  (model 6 bits, version 10 bits).
"""
import json
import struct
import sys
from pathlib import Path

PADDED_TAGS = {b'STUI', b'STDS', b'STGP', b'N2UI', b'N2DS', b'N3DS', b'N2GP', b'N3GP',
               b'BLES', b'KEYS', b'LSRS'}
TERMS = {b'GPSD': b'DRSWGDB', b'GASD': b'DRSWGAE'}  # others: 'DRSW' + tag[:3]
TAIL_TAGS = {b'GPSD', b'STSD', b'GASD', b'SUSD'}

# scramble keys (descramble.decode subtracts key after 2-bit de-interleave)
KEYS = {'ui_nu': 0xB6, 'dsp_nu': 0xB8, 'gps_nu': 0xB7, 'sound_dbnu': 0xE1,
        'STUI': 0xB6, 'STDS': 0xB8, 'STGP': 0xB7, 'STSD': 0xE1, 'GPSD': 0xD2}

HEAD_BLOBS = (('ui_nu', b'DRSWMAI'), ('dsp_nu', b'DRSWDSP'), ('gps_nu', b'DRSWSUB'))


def pad_len(n, block=512):
    return (n // block + 1) * block if n else 0


# --- scramble helpers ---
try:
    import numpy as _np
except ImportError:  # pragma: no cover
    _np = None


def _deint(b):
    if _np is not None:
        n = len(b) - len(b) % 4
        a = _np.frombuffer(bytes(b[:n]), _np.uint8).reshape(-1, 4)
        o = _np.zeros_like(a)
        for j in range(4):
            for i in range(4):
                o[:, j] |= ((a[:, i] >> (2 * j)) & 3) << (2 * i)
        return o.tobytes() + bytes(len(b) - n)
    out = bytearray(len(b))
    for g in range(0, len(b) - len(b) % 4, 4):
        a = b[g:g + 4]
        for j in range(4):
            v = 0
            for i in range(4):
                v |= ((a[i] >> (2 * j)) & 3) << (2 * i)
            out[g + j] = v
    return bytes(out)


def descramble(b, key):
    return bytes((x - key) & 0xFF for x in _deint(b))


def scramble(p, key):
    # 2-bit interleave is an involution (bit-pair transpose), so _deint == interleave
    return _deint(bytes((x + key) & 0xFF for x in p))


def ff_pad(key, n):
    return (scramble(b'\xff' * 4, key) * (n // 4 + 1))[:n]


def expect(ok, *what):
    if not ok:
        raise ValueError('damaged firmware file: %s' % (what,))


def mv_decode(mv):
    return {'mv': mv, 'model': (mv >> 10) & 0x3F, 'version': mv & 0x3FF}


# --------------------------------------------------------------------------------
def parse(path_or_bytes):
    """Return list of section dicts covering the file contiguously from 0 to EOF."""
    d = path_or_bytes if isinstance(path_or_bytes, (bytes, bytearray)) else Path(path_or_bytes).read_bytes()
    secs = []
    w0, dsp_len, gps_len = struct.unpack_from('<III', d, 0)
    flags, ui_len = w0 >> 24, w0 & 0xFFFFFF
    secs.append(dict(name='HEADER', tag=None, hdr_off=0, hdr_len=12, payload_off=12, length=0,
                     padded=0, flags=flags, lengths=[ui_len, dsp_len, gps_len]))
    pos = 12
    snd_len = 0
    if flags & 1:
        tag, hl, snd_len = struct.unpack_from('<4sII', d, pos)
        expect(tag == b'SNDD' and hl == 12, tag, hl)
        secs.append(dict(name='SNDD', tag='SNDD', hdr_off=pos, hdr_len=12, hdr_field=hl,
                         payload_off=pos + 12, length=snd_len, padded=0))
        pos += 12
    if flags & ~1:
        raise ValueError('unknown header flags %#x' % flags)
    for (name, term), ln in zip(HEAD_BLOBS, (ui_len, dsp_len, gps_len)):
        if not ln:
            continue
        P = pad_len(ln)
        tr = d[pos + P:pos + P + 9]
        expect(tr[2:] == term, name, tr)
        mv = struct.unpack_from('<H', tr)[0]
        secs.append(dict(name=name, tag=None, hdr_off=None, hdr_len=0, payload_off=pos, length=ln,
                         padded=P, trailer=tr.hex(), term=term.decode(), **mv_decode(mv)))
        pos += P + 9
    if snd_len:
        tail = d[pos + snd_len - 12:pos + snd_len]
        term = d[pos + snd_len:pos + snd_len + 7]
        expect(term == b'DRSWSDB', term)
        secs.append(dict(name='sound_dbnu', tag=None, hdr_off=None, hdr_len=0, payload_off=pos,
                         length=snd_len, padded=snd_len, trailer=term.hex(), term='DRSWSDB',
                         info_tail=tail_info('STSD', tail)))
        pos += snd_len + 7
    while pos < len(d):
        tag, hl, ln = struct.unpack_from('<4sII', d, pos)
        t = tag.decode('latin1')
        s = dict(name=t, tag=t, hdr_off=pos, hdr_len=12, hdr_field=hl, payload_off=pos + 12, length=ln)
        pos += 12
        if tag == b'NMGF':
            s.update(padded=0, format_version=ln)
            secs.append(s)
            continue
        term = TERMS.get(tag, b'DRSW' + tag[:3])
        if tag in PADDED_TAGS:
            P = pad_len(ln, 1024 if tag == b'BLES' else 512)
            tr = d[pos + P:pos + P + 9]
            expect(tr[2:] == term, t, tr)
            s.update(padded=P, trailer=tr.hex(), term=term.decode(),
                     **mv_decode(struct.unpack_from('<H', tr)[0]))
            pos += P + 9
        elif tag in TAIL_TAGS:
            extra = 2 if tag in (b'GASD', b'SUSD') else 0
            tr = d[pos + ln:pos + ln + extra + 7]
            expect(tr[extra:] == term, t, tr)
            s.update(padded=ln, trailer=tr.hex(), term=term.decode(),
                     info_tail=tail_info(t, d[pos + ln - 12:pos + ln]))
            pos += ln + extra + 7
        else:
            raise ValueError('unknown section tag %r at %#x' % (tag, pos - 12))
        secs.append(s)
    expect(pos == len(d), pos, len(d))
    # contiguity check: every byte accounted for
    cur = 0
    for s in secs:
        start = s['hdr_off'] if s['hdr_off'] is not None else s['payload_off']
        expect(start == cur, s['name'], start, cur)
        cur = s['payload_off'] + s['padded'] + len(bytes.fromhex(s.get('trailer', '')))
        s['end'] = cur
    expect(cur == len(d), cur, len(d))
    return secs


def tail_info(tag, tail):
    """Decode the 12-byte info tail at the end of GPSD/STSD payloads."""
    if tag in ('GPSD', 'GASD'):
        ident = tail[8:12].decode('latin1')
        key = {'LRDB': 0xD2, 'DFDB': 0xC2, 'IRDB': 0xE2}.get(ident)
        poi = struct.unpack('<I', descramble(tail[:4], key))[0] if key is not None \
            else struct.unpack('<I', tail[:4])[0]
        return dict(raw=tail.hex(), poi_count=poi, db_date=struct.unpack_from('<I', tail, 4)[0], ident=ident)
    # sound DB: whole tail scrambled with key 0xE1 -> <u32 version>'UNIDENFR'
    p = descramble(tail, 0xE1)
    return dict(raw=tail.hex(), version=struct.unpack_from('<I', p)[0], magic=p[4:].decode('latin1'))


# --------------------------------------------------------------------------------
def _fname(s):
    return {'STUI': 'ui_stm', 'STDS': 'dsp_stm', 'STGP': 'gps_stm', 'STSD': 'sound_dbla1',
            'GPSD': 'gps_db'}.get(s['name'], s['name'])


def extract(path, outdir, write_plain=True):
    d = Path(path).read_bytes()
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    secs = parse(d)
    man = dict(source=Path(path).name, size=len(d), header_flags=secs[0]['flags'], sections=[])
    for s in secs[1:]:
        if s['name'] in ('SNDD', 'NMGF'):
            e = dict(name=s['name'], kind='header_only', hdr_field=s['hdr_field'])
            if s['name'] == 'NMGF':
                e['format_version'] = s['format_version']
            man['sections'].append(e)
            continue
        fn = _fname(s)
        key = KEYS.get(s['tag'] or s['name'])
        payload = d[s['payload_off']:s['payload_off'] + s['length']]
        pad = d[s['payload_off'] + s['length']:s['payload_off'] + s['padded']]
        (out / (fn + '.bin')).write_bytes(payload)
        e = dict(name=s['name'], tag=s['tag'], file=fn + '.bin', key=key, length=s['length'],
                 hdr_field=s.get('hdr_field'))
        if s['padded'] != s['length']:
            if key is not None and pad == ff_pad(key, len(pad)):
                e['pad'] = 'ff'
            else:
                e['pad'] = 'raw'
                e['pad_hex'] = pad.hex()
        tr = bytes.fromhex(s['trailer'])
        if 'mv' in s:
            e.update(model=s['model'], version=s['version'])
        else:
            e['trailer_hex'] = tr.hex()
        if write_plain and key is not None:
            (out / (fn + '.plain.bin')).write_bytes(descramble(payload, key))
            e['plain'] = fn + '.plain.bin'
        man['sections'].append(e)
    (out / 'manifest.json').write_text(json.dumps(man, indent=1))
    return man


def pack(indir, outpath=None, from_plain=False):
    ind = Path(indir)
    man = json.loads((ind / 'manifest.json').read_text())
    bodies = {}
    for e in man['sections']:
        if 'file' not in e:
            continue
        if from_plain and e.get('plain'):
            bodies[e['name']] = scramble((ind / e['plain']).read_bytes(), e['key'])
        else:
            bodies[e['name']] = (ind / e['file']).read_bytes()
        expect(len(bodies[e['name']]) % 4 == 0 or e.get('key') is None, e['name'])
    L = lambda n: len(bodies.get(n, b''))
    flags = man['header_flags']
    expect(L('ui_nu') < (1 << 24), 'ui_nu too long')
    out = bytearray(struct.pack('<III', L('ui_nu') | (flags << 24), L('dsp_nu'), L('gps_nu')))
    for e in man['sections']:
        n = e['name']
        if n == 'SNDD':
            out += struct.pack('<4sII', b'SNDD', e['hdr_field'], L('sound_dbnu'))
            continue
        if n == 'NMGF':
            out += struct.pack('<4sII', b'NMGF', e['hdr_field'], e['format_version'])
            continue
        body = bodies[n]
        if e['tag']:
            out += struct.pack('<4sII', e['tag'].encode('latin1'), e['hdr_field'], len(body))
        out += body
        if 'model' in e:  # padded blob + 9-byte trailer
            P = pad_len(len(body), 1024 if e['tag'] == 'BLES' else 512)
            npad = P - len(body)
            if e.get('pad') == 'raw' and len(e['pad_hex']) // 2 == npad:
                out += bytes.fromhex(e['pad_hex'])
            else:
                out += ff_pad(e['key'], npad)
            term = dict(ui_nu=b'DRSWMAI', dsp_nu=b'DRSWDSP', gps_nu=b'DRSWSUB').get(n) \
                or b'DRSW' + e['tag'][:3].encode()
            out += struct.pack('<H', (e['model'] << 10) | e['version']) + term
        else:
            out += bytes.fromhex(e['trailer_hex'])
    if outpath:
        Path(outpath).write_bytes(out)
    return bytes(out)


def info(path):
    d = Path(path).read_bytes()
    secs = parse(d)
    print('%s  size=%d (%#x)' % (path, len(d), len(d)))
    print('%-11s %-8s %-8s %-9s %-9s %-9s %s' % ('name', 'hdr', 'payload', 'length', 'padded', 'end', 'info'))
    for s in secs:
        extra = ''
        if 'mv' in s:
            extra = 'model=%d ver=%d %s' % (s['model'], s['version'], s['term'])
        elif 'info_tail' in s:
            extra = '%s %s' % (s['term'], {k: v for k, v in s['info_tail'].items() if k != 'raw'})
        elif s['name'] == 'HEADER':
            extra = 'flags=%#x lengths=%s' % (s['flags'], [hex(x) for x in s['lengths']])
        elif s['name'] == 'NMGF':
            extra = 'format_version=%d hdrfield=%d' % (s['format_version'], s['hdr_field'])
        elif s['name'] == 'SNDD':
            extra = 'hdrfield=%d' % s['hdr_field']
        h = '%#x' % s['hdr_off'] if s['hdr_off'] is not None else '-'
        print('%-11s %-8s %-8x %-9x %-9x %-9x %s' % (s['name'], h, s['payload_off'], s['length'],
                                                    s['padded'], s['end'], extra))
    print('all %d bytes accounted for' % len(d))


def selftest(paths):
    """extract -> pack (raw and --plain) must reproduce each file byte-for-byte; scramble must invert."""
    import tempfile
    ok = True
    for p in paths:
        d = Path(p).read_bytes()
        with tempfile.TemporaryDirectory() as td:
            man = extract(p, td)
            r1, r2 = pack(td) == d, pack(td, from_plain=True) == d
            r3 = all(scramble(descramble(x, e['key']), e['key']) == x
                     for e in man['sections'] if e.get('key') is not None
                     for x in [(Path(td) / e['file']).read_bytes()])
        print('%s  pack==orig:%s  pack(--plain)==orig:%s  scramble(descramble(x))==x:%s' % (Path(p).name, r1, r2, r3))
        ok &= r1 and r2 and r3
    return ok


if __name__ == '__main__':
    a = sys.argv[1:]
    if not a:
        print(__doc__)
    elif a[0] == 'info':
        info(a[1])
    elif a[0] == 'extract':
        extract(a[1], a[2])
    elif a[0] == 'selftest':
        sys.exit(0 if selftest(a[1:]) else 1)
    elif a[0] == 'pack':
        pack(a[1], a[2], from_plain='--plain' in a)
    else:
        print(__doc__)
