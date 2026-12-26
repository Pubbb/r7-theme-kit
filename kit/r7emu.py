"""PC emulator for the Uniden R7 display processor (the Nuvoton ui_nu image). Used by kit.py.

It runs the real firmware code from the reset address, with stand-ins for the hardware around it:
  modelled:  OLED, 0.1 ms timer, settings memory, buttons, battery voltage, serial timing, watchdog,
             radar processor (version query, acknowledgements, and any fake signals you switch on)
  not here:  sound (requested prompt numbers are logged), brightness, USB updating, the bootloader
Fake signals: R7.signal() / R7.laser() / R7.gps(). They enter where the real ones do: radar as serial
messages from the radar processor, laser through the firmware's own "laser found" routine, GPS as values
in the GPS record. CPU and display-bus speed are approximate, so treat drawing times as estimates.
"""
import collections
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import r7container as rc  # noqa: E402
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE,  # noqa: E402
                     UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_WRITE)
from unicorn import arm_const as A  # noqa: E402

W, H = 176, 60
FLASH, RAM = 0x80000, 0x10000
CHIP_ID = 0x44209                   # NUC442VG8AE with 64 KB of RAM, as read on another owner's R7 (register 0x40000000)
TRAP = 0x7ff00                      # return address used for injected interrupts
IMAGE_LIMIT = 0x3f800                # the firmware keeps its own data in flash from here
MAIN_LOOP, SETTINGS_LOADED = 0x1112a, 0x17c2c
CONFIG = 0x200008ec
BATTERY = 2600
CPU_MHZ = 50.19                     # stock sets the PLL to 22.1184 MHz x 59 / 13 / 2 (0x85639 at 0x40000240)
WDT_MS = 668                        # 2^14 clocks of HCLK/2048, as the firmware sets it
TICK_INSNS = 3585                   # approx instructions per 0.1 ms: 5019 clocks at about 1.4 per instruction
VOL_UP, MENU, VOL_DOWN = 0x4870, 0x4874, 0x4878
ACTIVE_HIGH = {0x4934, 0x4924}                # input pins that read 0 at rest; all others idle at 1
TX_WAIT = {0x1b67e: 5, 0x1b66a: 5, 0x1b8aa: 4, 0x1b8be: 4, 0x1b8d0: 4, 0x1b8fa: 4, 0x1b90e: 4}
LASER_FOUND, LASER_GUN, GPS_RECORD, GPS_LOST_IN = 0x10860, 0x20000edc, 0x200005be, 0x2000008c
BANDS = {'X': (1, 10525), 'K': (2, 24150), 'Ka': (3, 34700), 'MRCD': (5, 24125), 'POP': (6, 24150)}   # message, MHz
DIRECTIONS = {'front': 2, 'rear': 4, 'side': 6}
IDLE = (0xf592, 0x1b37a)            # polling points inside the firmware's two delay_ms loops


class Oled:
    """The commands the firmware uses on the SSD1351-like panel (command at +0, data at +1)."""

    def __init__(self):
        self.fb = np.zeros((H, W), np.uint16)
        self.cmd, self.args = None, []
        self.win = [0, W - 1, 0, H - 1]
        self.x = self.y = 0
        self.hi = None
        self.pixels = self.oob = 0
        self.dirty = False
        self.on = False
        self.cmds = collections.Counter()

    def write(self, off, v):
        if off == 0:
            self.cmd, self.args, self.hi = v, [], None
            self.cmds[v] += 1
            if v == 0x5C:
                self.x, self.y = self.win[0], self.win[2]
            elif v in (0xAE, 0xAF):
                self.on = v == 0xAF
                self.dirty = True
        elif off == 1:
            if self.cmd == 0x5C:
                if self.hi is None:
                    self.hi = v
                    return
                if self.x < W and self.y < H:
                    self.fb[self.y, self.x] = self.hi << 8 | v
                else:
                    self.oob += 1
                self.hi = None
                self.pixels += 1
                self.dirty = True
                self.x += 1
                if self.x > self.win[1]:
                    self.x, self.y = self.win[0], self.y + 1
            elif self.cmd in (0x15, 0x75) and len(self.args) < 2:
                self.args.append(v)
                k = 0 if self.cmd == 0x15 else 2
                self.win[k + len(self.args) - 1] = v


class Eeprom:
    """Bit-banged I2C memory at 0x50 with one address byte (PA0 = clock, PA1 = data)."""

    def __init__(self, data=None):
        self.mem = bytearray(data or b'\xff' * 256)
        self.scl = self.sda = 1
        self.out = 1
        self.state, self.bits, self.n, self.ptr = 'idle', 0, 0, 0
        self.reads = self.writes = 0

    def line(self, scl, sda):
        if self.scl and scl and sda != self.sda:
            self.out, self.bits, self.n = 1, 0, 0
            self.state = 'dev' if not sda else 'idle'
        elif scl and not self.scl and self.state != 'idle':       # rising edge: sample
            if self.n < 8:
                if self.state != 'read':
                    self.bits = (self.bits << 1 | sda) & 0xFF
            elif self.state == 'read' and sda:
                self.state = 'idle'                                # master NACK ends the read
            self.n += 1
        elif self.scl and not scl and self.state != 'idle':        # falling edge: drive
            if self.n == 9:
                self.n = 0
                self.state = {'dev_w': 'addr', 'dev_r': 'read'}.get(self.state, self.state)
                self.out = 1
            if self.state == 'read':
                if self.n < 8:
                    if self.n == 0:
                        self.bits = self.mem[self.ptr]
                        self.ptr = (self.ptr + 1) & 0xFF
                        self.reads += 1
                    self.out = self.bits >> (7 - self.n) & 1
                else:
                    self.out = 1
            elif self.n == 8:
                self.out = 0
                if self.state == 'dev':
                    if self.bits >> 1 != 0x50:
                        self.out, self.state = 1, 'idle'
                    else:
                        self.state = 'dev_r' if self.bits & 1 else 'dev_w'
                elif self.state == 'addr':
                    self.ptr, self.state = self.bits, 'data'
                elif self.state == 'data':
                    self.mem[self.ptr] = self.bits
                    self.ptr = (self.ptr + 1) & 0xFF
                    self.writes += 1
        self.scl, self.sda = scl, sda


class Dsp:
    """Stand-in for the radar processor on UART5: answers version queries, acknowledges settings."""
    LENGTHS = {0x0f: 4, 0x10: 32, 0x11: 18, 0x32: 2, 0x33: 2, 0x70: 2}

    def __init__(self):
        self.op, self.args = None, b''
        self.log = []

    def receive(self, b):
        if b & 0x80:
            self.op, self.args = b & 0x7F, b''
        elif self.op is not None:
            self.args += bytes([b])
        if self.op is None or len(self.args) < self.LENGTHS.get(self.op, 0):
            return b''
        op, self.op = self.op, None
        self.log.append((op, self.args))
        if op == 0x32:
            return b'\xb2' + b'%04X' % 150        # firmware version
        if op == 0x33:
            return b'\xb3' + b'00'
        return b'\xfe' + b'%02X' % op            # acknowledge


def radar_msg(op, body):
    b = bytes([op | 0x80]) + body.encode()
    x = 0
    for v in b:
        x ^= v
    return b + b'%02X' % x


def load_ui(path_or_bytes):
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    u = {s['name']: s for s in rc.parse(data)}['ui_nu']
    return rc.descramble(data[u['payload_off']:u['payload_off'] + u['length']], rc.KEYS['ui_nu'])


class R7:
    def __init__(self, image, eeprom=None, pokes=None, chip=CHIP_ID, ram=RAM):
        self.pokes, self.main_at, self.txbusy = pokes or {}, None, {}
        self.kick, self.kick_gap = None, (0, 0)  # watchdog: last service time, (longest gap, when)
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_M4)
        self.image = image
        uc.mem_map(0, FLASH)
        uc.mem_write(0, image + b'\xff' * (FLASH - len(image)))
        uc.mem_write(TRAP, b'\xfe\xe7')
        uc.mem_map(0x20000000, ram)
        self.oled, self.ee = Oled(), Eeprom(eeprom)
        self.dsp = Dsp()
        self.rx = collections.defaultdict(collections.deque)
        self.spi, self.voice = b'', []            # (ms, prompt number)
        self.resumed = None
        self.regs = {0: chip}
        self.pins = {}
        self.t = 0                              # 0.1 ms ticks
        self.frames = []                        # (ms, picture)
        self.unknown = collections.Counter()
        self.uart_tx = collections.defaultdict(bytearray)
        self.fault = None
        self.bad = []
        uc.mmio_map(0x40000000, 0x100000, self._rd, None, self._wr, None)
        uc.mmio_map(0x60000000, 0x1000, lambda u, o, s, d: 0, None, lambda u, o, s, v, d: self.oled.write(o, v & 0xFF), None)
        uc.mmio_map(0xE0000000, 0x100000, self._srd, None, self._swr, None)
        self.sys = {}
        self.air = {}                           # signals being received: band -> (op, body)
        self.gun = self.gps_values = None
        self.calls = []                         # firmware routines to run at the top of the main loop
        self.loop_at, self.loop_gap = None, 0   # longest main loop pass, in ticks
        uc.hook_add(UC_HOOK_MEM_UNMAPPED, self._unmapped)
        for a in IDLE:                          # nothing happens in a delay: go straight to the next tick
            uc.hook_add(UC_HOOK_CODE, self._idle, begin=a, end=a)
        for a in TX_WAIT:
            uc.hook_add(UC_HOOK_CODE, self._txwait, begin=a, end=a)
        for a in (MAIN_LOOP, SETTINGS_LOADED):
            uc.hook_add(UC_HOOK_CODE, self._once, begin=a, end=a)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flashwr, begin=0, end=FLASH - 1)
        sp, pc = struct.unpack_from('<II', image, 0)
        uc.reg_write(A.UC_ARM_REG_SP, sp)
        self.pc = pc
        self.vtor = 0

    def _txwait(self, uc, addr, size, d):       # a byte takes about one tick at 115200 baud
        if self.txbusy.get(TX_WAIT[addr], -1) == self.t:
            uc.emu_stop()

    def _once(self, uc, addr, size, d):
        if addr == SETTINGS_LOADED:
            for off, v in self.pokes.items():
                uc.mem_write(CONFIG + off, bytes([v]))
            return
        if self.main_at is None:
            self.main_at = self.t / 10
        else:
            self.loop_gap = max(self.loop_gap, self.t - self.loop_at)
        self.loop_at = self.t
        if self.calls:
            uc.emu_stop()

    def _idle(self, uc, addr, size, d):
        if self.resumed == addr:
            self.resumed = None
        else:
            uc.emu_stop()

    # -- peripherals ------------------------------------------------------------------
    def _rd(self, uc, off, size, d):
        if 0x4800 <= off < 0x4a40:
            if off == 0x4804:
                return self.ee.out if self.sda_input() else self.pins.get(off, 1)
            return self.pins.get(off, int(off not in ACTIVE_HIGH))
        if 0x70000 <= off < 0x76000:
            q, r = self.rx[(off >> 12) & 7], off & 0xFFF
            if r == 0x18:                        # transmitter empty; receiver empty if no data
                return (0 if self.txbusy.get((off >> 12) & 7, -1) == self.t else 1 << 28) | 1 << 22 | (0 if q else 1 << 14)
            if r == 0x1c:
                return int(bool(q))
            if r == 0:
                return q.popleft() if q else 0
        if off == 0x44020:                       # battery voltage
            return BATTERY
        if off == 0x60014:                       # SPI0: transfer done
            return 0
        if off == 0x60030:                       # voice chip status: ready, not playing
            return 0x40
        if off == 0x100:                         # register-lock status: 1 = unlocked
            return int(self.regs.get(off) == 0x88)
        if off == 0x250:                         # clock status: everything stable
            return 0xFFFFFF7F
        self.unknown['r', off, uc.reg_read(A.UC_ARM_REG_PC)] += 1
        return self.regs.get(off, 0)

    def sda_input(self):
        return self.regs.get(0x4000, 0) >> 2 & 3 == 0

    def _wr(self, uc, off, size, v, d):
        if 0x4800 <= off < 0x4a40:
            self.pins[off] = v & 1
        else:
            self.regs[off] = v
            if 0x70000 <= off < 0x76000 and off & 0xFFF == 0:
                n = (off >> 12) & 7
                self.uart_tx[n].append(v & 0xFF)
                self.txbusy[n] = self.t
                if n == 5:
                    self.rx[5].extend(self.dsp.receive(v & 0xFF))
        if off == 0x40000 and v & 0x80:          # watchdog switched on, or serviced
            if v & 1 or self.kick is None:
                if self.kick is not None and self.t - self.kick > self.kick_gap[0]:
                    self.kick_gap = (self.t - self.kick, self.t)
                self.kick = self.t
        if off == 0x60020:
            self.spi = (self.spi + bytes([v & 0xFF]))[-3:]
            if len(self.spi) == 3 and self.spi[0] == 0xA6:
                self.voice.append((self.t / 10, self.spi[1] << 8 | self.spi[2]))
        if off in (0x4800, 0x4804, 0x4000):
            self.ee.line(self.pins.get(0x4800, 1), 1 if self.sda_input() else self.pins.get(0x4804, 1))

    def _srd(self, uc, off, size, d):
        return self.sys.get(off, 0)

    def _swr(self, uc, off, size, v, d):
        if 0xE100 <= off < 0xE120:
            v |= self.sys.get(off, 0)
        self.sys[off] = v

    def _flashwr(self, uc, t, a, s, v, d):
        self.bad.append(('write to flash', hex(a), hex(uc.reg_read(A.UC_ARM_REG_PC))))

    def _unmapped(self, uc, t, a, s, v, d):
        self.bad.append(('unmapped access', hex(a), hex(uc.reg_read(A.UC_ARM_REG_PC))))
        return False

    # -- running ----------------------------------------------------------------------
    def irq_enabled(self, n):
        return self.sys.get(0xE100 + n // 32 * 4, 0) >> n % 32 & 1

    def irq(self, n):
        uc = self.uc
        if uc.reg_read(A.UC_ARM_REG_PRIMASK) & 1:
            return False
        ctx = uc.context_save()
        vec = struct.unpack('<I', uc.mem_read(self.vtor + 4 * (16 + n), 4))[0]
        uc.reg_write(A.UC_ARM_REG_LR, TRAP | 1)
        uc.reg_write(A.UC_ARM_REG_SP, (uc.reg_read(A.UC_ARM_REG_SP) - 0x68) & ~7)
        uc.emu_start(vec | 1, TRAP, count=2_000_000)
        assert uc.reg_read(A.UC_ARM_REG_PC) == TRAP, 'interrupt %d did not return' % n
        uc.context_restore(ctx)
        return True

    def call(self, addr):
        """Run one firmware routine to completion with the main program paused."""
        uc, ctx = self.uc, self.uc.context_save()
        uc.reg_write(A.UC_ARM_REG_LR, TRAP | 1)
        uc.emu_start(addr | 1, TRAP, count=2_000_000)
        assert uc.reg_read(A.UC_ARM_REG_PC) == TRAP, 'routine 0x%x did not return' % addr
        uc.context_restore(ctx)

    # -- things in the air ------------------------------------------------------------
    def signal(self, band, strength=0x80, direction='front', mhz=None):
        """Receive `band` ('X', 'K', 'Ka', 'MRCD', 'POP') until told otherwise; strength 0 stops it."""
        self.air.pop(band, None)
        if strength:
            op, f = BANDS[band]
            self.air[band] = (op, '%X%02X%04X' % (DIRECTIONS[direction], strength, mhz or f))

    def laser(self, gun=0):
        """Be hit by laser from gun number `gun` until laser(None)."""
        self.gun = gun

    def gps(self, mph=0, heading=0, hour=12, minute=0, altitude=0):
        """A GPS fix with these values (heading 0-7 = N, NE, ...)."""
        self.gps_values = bytes([1, hour, minute, heading, mph, 0]) + struct.pack('<hB', abs(altitude), altitude < 0)

    def quiet(self):
        self.air.clear()
        self.gun = None

    def _receive(self):
        for op, body in self.air.values():
            self.rx[5].extend(radar_msg(op, body))
        if self.gun is not None:
            self.uc.mem_write(LASER_GUN, bytes([self.gun]))
            self.calls.append(LASER_FOUND)
        if self.gps_values:
            self.uc.mem_write(GPS_RECORD, self.gps_values)
            self.uc.mem_write(GPS_LOST_IN, struct.pack('<H', 5000))      # ms until "GPS Not Connected"

    def tick(self):
        uc = self.uc
        if self.main_at is not None and self.t % 1000 == 0:      # ten reports a second
            self._receive()
        try:
            self.resumed = self.pc
            uc.emu_start(self.pc | 1, 0xFFFFFFFE, count=TICK_INSNS)
            self.pc = uc.reg_read(A.UC_ARM_REG_PC)
            while self.calls and self.pc == MAIN_LOOP:
                self.call(self.calls.pop(0))
            if self.irq_enabled(32) and self.regs.get(0x50000, 0) >> 30 & 1:
                self.irq(32)
            for n, vec in ((0, 104), (3, 107), (4, 108), (5, 109)):
                if self.rx[n] and self.irq_enabled(vec):
                    self.irq(vec)
        except UcError as e:
            self.fault = '%s at pc 0x%x %s' % (e, uc.reg_read(A.UC_ARM_REG_PC), self.bad[-1:])
            return False
        self.t += 1
        if self.kick is not None and self.t - self.kick > WDT_MS * 10:
            self.fault = 'watchdog reset: not serviced for %d ms (pc 0x%x)' % (WDT_MS, self.pc)
            return False
        if self.t % 10 == 0 and self.oled.dirty:
            self.oled.dirty = False
            pic = self.oled.fb.copy()
            if not self.frames or (pic != self.frames[-1][1]).any():
                self.frames.append((self.t / 10, pic))
        return True

    def run(self, ms):
        for _ in range(int(ms * 10)):
            if not self.tick():
                break
        return self


# ---- pictures and the live window -----------------------------------------------------------------------
def rgb(p):
    p = p.astype(np.uint32)
    return np.dstack([(p >> 11) * 255 // 31, ((p >> 5) & 63) * 255 // 63, (p & 31) * 255 // 31]).astype(np.uint8)


def demo(m):
    """Drive past one of everything: approaching Ka, passing K, X, POP, MRCD, laser."""
    m.gps(mph=64, heading=1, hour=9, minute=41, altitude=310)
    m.run(3000)
    for s in (0x20, 0x40, 0x60, 0x80, 0xA0, 0xC0):
        m.signal('Ka', s, 'front', 34712)
        m.run(700)
    m.signal('Ka', 0xA0, 'side', 34712)
    m.run(900)
    for s in (0x80, 0x40):
        m.signal('Ka', s, 'rear', 34712)
        m.run(700)
    m.quiet()
    m.run(6000)
    for band, d in (('K', 'front'), ('X', 'rear'), ('POP', 'front'), ('MRCD', 'front')):
        m.signal(band, 0x70, d)
        m.run(1500)
        m.quiet()
        m.run(6000)
    m.laser(2)
    m.run(2500)
    m.quiet()
    m.run(5000)


def save_gif(m, path, scale=4):
    from PIL import Image
    ends = [t for t, _ in m.frames[1:]] + [m.t / 10]
    ims, dur, carry = [], [], 0.0
    for (t, p), e in zip(m.frames, ends):
        carry += e - t
        if carry < 20 and e != ends[-1]:          # GIF players can't show anything shorter
            continue
        ims.append(Image.fromarray(rgb(p)).resize((W * scale, H * scale), Image.NEAREST))
        dur.append(max(20, int(round(carry, -1))))
        carry = 0.0
    if ims:
        ims[0].save(path, save_all=True, append_images=ims[1:], duration=dur, loop=0)


def play(image, title, scale=5):
    """live window with clickable buttons and fake signals"""
    import time
    import tkinter as tk
    from PIL import Image, ImageTk
    root = tk.Tk()
    root.title('R7 emulator - ' + title)
    root.configure(bg='#222')
    view = tk.Label(root, bd=0)
    view.pack(padx=12, pady=12)
    bar = tk.Frame(root, bg='#222')
    bar.pack()
    info = tk.Label(root, fg='#aaa', bg='#222', font=('Segoe UI', 9))
    info.pack(pady=6)
    st = {}

    air = tk.Frame(root, bg='#222')
    air.pack(pady=(8, 0))
    want, where, power = tk.StringVar(value='None'), tk.StringVar(value='front'), tk.IntVar(value=5)

    def receive(*_):
        m = st['m']
        m.quiet()
        if want.get() == 'Laser':
            m.laser(2)
        elif want.get() != 'None':
            m.signal(want.get(), min(255, power.get() * 0x18), where.get())

    dark = dict(bg='#222', fg='#ddd', activebackground='#222', activeforeground='#fff', highlightthickness=0)
    tk.Label(air, text='Fake signal:', **{k: dark[k] for k in ('bg', 'fg')}).pack(side='left')
    for t in ('None', 'X', 'K', 'Ka', 'POP', 'MRCD', 'Laser'):
        tk.Radiobutton(air, text=t, value=t, variable=want, command=receive, selectcolor='#444', **dark).pack(side='left')
    tk.OptionMenu(air, where, *DIRECTIONS, command=receive).pack(side='left', padx=6)
    tk.Scale(air, from_=1, to=10, orient='horizontal', variable=power, command=receive, label='strength',
             **{k: v for k, v in dark.items() if k != 'activeforeground'}).pack(side='left')

    def restart():
        want.set('None')
        st.update(m=R7(image), t0=time.perf_counter(), last=None, seen=0)

    def bind(label, pin, key):
        b = tk.Button(bar, text='%s  (%s)' % (label, key), width=16)
        b.pack(side='left', padx=4)
        down, up = (lambda e: st['m'].pins.__setitem__(pin, 0)), (lambda e: st['m'].pins.pop(pin, None))
        b.bind('<ButtonPress-1>', down)
        b.bind('<ButtonRelease-1>', up)
        root.bind('<KeyPress-%s>' % key, down)
        root.bind('<KeyRelease-%s>' % key, up)

    bind('Vol -', VOL_DOWN, 'Left')
    bind('Menu', MENU, 'Down')
    bind('Vol +', VOL_UP, 'Right')
    tk.Button(bar, text='Power cycle', command=restart).pack(side='left', padx=4)

    def step():
        m = st['m']
        behind = (time.perf_counter() - st['t0']) * 1000 - m.t / 10
        if behind > 200:                          # can't keep up: slow down rather than jump
            st['t0'] += (behind - 200) / 1000
        if m.fault is None and behind > 0:
            m.run(min(behind, 40))
        if m.t != st['last']:
            st['last'] = m.t
            st['img'] = ImageTk.PhotoImage(Image.fromarray(rgb(m.oled.fb)).resize((W * scale, H * scale), Image.NEAREST))
            view.configure(image=st['img'])
            info.configure(text=m.fault or 'emulated time %.1f s     voice prompts: %s'
                           % (m.t / 10000, ' '.join(str(v) for _, v in m.voice[-6:]) or '-'))
        root.after(5, step)

    restart()
    step()
    root.mainloop()
    print('closed after %.1f emulated s, %s' % (st['m'].t / 10000, st['m'].fault or 'no faults'))
