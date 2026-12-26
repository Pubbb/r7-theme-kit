"""PC emulator for the Uniden R7 display processor (NU and ST). Used by kit.py.

It runs the real firmware code from the reset address, with stand-ins for the hardware around it:
  modelled:  OLED, 0.1 ms timer, settings memory, buttons, battery voltage, serial timing, watchdog,
             radar processor (version query, acknowledgements, and any fake signals you switch on)
  not here:  sound (requested prompt numbers are logged), brightness, USB updating, the bootloader
Fake signals: R7.signal() / R7.laser() / R7.gps(). They enter where the real ones do: radar as serial
messages from the radar processor, laser through the firmware's own "laser found" routine, GPS as values
in the GPS record. CPU and display-bus speed are approximate, so treat drawing times as estimates.
Anything the real chip would not forgive ends up in R7.fault or R7.bad: see _stray().
"""
import collections
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
from targets import NU  # noqa: E402
import r7container as rc  # noqa: E402
from unicorn import (Uc, UcError, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE, UC_PROT_EXEC,  # noqa: E402
                     UC_HOOK_MEM_UNMAPPED, UC_HOOK_MEM_PROT, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE)
from unicorn import arm_const as A  # noqa: E402

W, H = 176, 60
TRAP = 0x30000000                   # return address used for injected interrupts; neither chip has anything here
BATTERY = 2600
CHIP_ID = 0x44209                   # NUC442VG8AE with 64 KB of RAM, as read on another owner's R7 (register 0x40000000)
INSN = 1.4                          # clocks per instruction, roughly, on both chips
# The old chip as ui_nu sets it up; the ST chip's numbers are in r7emu_st.py
CLOCKS = 5019                       # per 0.1 ms: PLLCTL 0x85639 = 22.1184 MHz x 59 / 13 / 2 = 50.19 MHz, which is also what its own clock routine (0x548) works out
WDT_MS = 668                        # 2^14 clocks of HCLK/2048
LCD_CLOCKS = 13                     # a byte on the display bus: address 4, access 5, hold 2, and 2 to get there. 18 at worst
UART_CLOCK = 22118400
VOL_UP, MENU, VOL_DOWN = 0x4870, 0x4874, 0x4878
ACTIVE_HIGH = {0x4934, 0x4924}                # input pins that read 0 at rest; all others idle at 1
BANDS = {'X': (1, 10525), 'K': (2, 24150), 'Ka': (3, 34700), 'MRCD': (5, 24125), 'POP': (6, 24150)}   # message, MHz
DIRECTIONS = {'front': 2, 'rear': 4, 'side': 6}


class Oled:
    """The commands the firmware uses on the SSD1351-like panel (off 0 = command, 1 = data)."""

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
        else:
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


def load_ui(path_or_bytes, target=NU):
    data = path_or_bytes if isinstance(path_or_bytes, bytes) else Path(path_or_bytes).read_bytes()
    u = {s['name']: s for s in rc.parse(data)}[target.section]
    return rc.descramble(data[u['payload_off']:u['payload_off'] + u['length']], rc.KEYS[target.section])


class R7:
    def __init__(self, image, eeprom=None, pokes=None, target=NU, chip=CHIP_ID, ram=None):
        self.target = target
        self.st = None
        self.tick_insns, self.wdt_ms = round(CLOCKS / INSN), WDT_MS
        self.lcd_insns, self.owed = LCD_CLOCKS / INSN, 0         # what a byte to the display costs, and how much of that is still to be waited
        self.base = target.base
        self.own = range(self.base + target.guard[0], self.base + len(image))      # the code we added; empty for stock
        if target.name == 'st':
            from r7emu_st import STM32
            self.st = STM32(self)
        self.main_loop = self.base + target.main_loop
        self.pokes, self.main_at, self.txbusy = pokes or {}, None, {}
        self.kick, self.kick_gap = None, (0, 0)  # watchdog: last service time, (longest gap, when)
        self.uc = uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        uc.ctl_set_cpu_model(A.UC_CPU_ARM_CORTEX_M4)
        self.image = image
        end, flash_end = self.base + len(image), self.base + target.flash
        uc.mem_map(self.base, target.flash)
        uc.mem_write(self.base, image + b'\xff' * (flash_end - end))
        uc.mem_map(TRAP, 0x1000, UC_PROT_EXEC)
        uc.mem_write(TRAP, b'\xfe\xe7')
        self.ram_size = ram or target.ram_size
        uc.mem_map(target.ram, self.ram_size)
        self.oled, self.ee = Oled(), Eeprom(eeprom)
        self.dsp = Dsp()
        self.rx = collections.defaultdict(collections.deque)          # received by the serial port, not yet read
        self.wire = collections.defaultdict(collections.deque)        # still on its way (old chip)
        self.part, self.last_rx, self.lost = collections.Counter(), {}, set()
        self.pending, self.in_irq = {}, False    # interrupts that wait to be served
        self.spi, self.voice = b'', []            # (ms, prompt number)
        self.resumed = None
        self.regs = {} if self.st else {0: chip}
        self.pins = {}
        self.t = 0                              # 0.1 ms ticks
        self.frames = []                        # (ms, picture)
        self.unknown = collections.Counter()
        self.uart_tx = collections.defaultdict(bytearray)
        self.fault = None
        self.bad = []
        if self.st:
            self.st.map(uc)
        else:
            self.mmio(0x40000000, 0x100000, self._rd, self._wr)
        for a in sorted({target.lcd_cmd & ~0xFFF, target.lcd_data & ~0xFFF}):
            uc.mmio_map(a, 0x1000, self._lcdrd, a, self._lcdwr, a)
        self.mmio(0xE0000000, 0x100000, self._srd, self._swr)
        self.sys = {}
        self.air = {}                           # signals being received: band -> (op, body)
        self.gun = self.gps_values = None
        self.calls = []                         # firmware routines to run at the top of the main loop
        self.loop_at, self.loop_gap = None, 0   # longest main loop pass, in ticks
        uc.hook_add(UC_HOOK_MEM_UNMAPPED | UC_HOOK_MEM_PROT, self._unmapped)
        for off in target.idle:                      # nothing happens in a delay: go straight to the next tick
            a = self.base + off
            uc.hook_add(UC_HOOK_CODE, self._idle, begin=a, end=a)
        for a in target.tx_wait:
            uc.hook_add(UC_HOOK_CODE, self._txwait, begin=a, end=a)
        for a in (self.main_loop, self.base + target.settings_loaded):
            uc.hook_add(UC_HOOK_CODE, self._once, begin=a, end=a)
        uc.hook_add(UC_HOOK_MEM_WRITE, self._flashwr, begin=self.base, end=flash_end - 1)
        if self.st or self.own:                      # the old chip's firmware has data of its own up there
            uc.hook_add(UC_HOOK_MEM_READ, self._pastrd, begin=end, end=flash_end - 1)
            uc.hook_add(UC_HOOK_CODE, self._pastrun, begin=end, end=flash_end - 1)
        if self.own:
            for a, b in ((target.ram, target.engine_ram), (target.stack_top, target.ram + self.ram_size)):
                uc.hook_add(UC_HOOK_MEM_WRITE, self._ramwr, begin=a, end=b - 1)
        sp, pc = struct.unpack_from('<II', image, 0)
        uc.reg_write(A.UC_ARM_REG_SP, sp)
        self.pc = pc
        self.vtor = self.base

    def _txwait(self, uc, addr, size, d):       # a byte takes about one tick at 115200 baud
        if self.txbusy.get(self.target.tx_wait[addr], -1) == self.t:
            uc.emu_stop()

    def _once(self, uc, addr, size, d):
        if addr == self.base + self.target.settings_loaded:
            for off, v in self.pokes.items():
                uc.mem_write(self.target.settings + off, bytes([v]))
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

    # -- what the real chip would not forgive ---------------------------------------------
    def _stray(self, what, a):
        self.bad.append((what, hex(a), hex(self.uc.reg_read(A.UC_ARM_REG_PC))))

    def ours(self):
        return self.uc.reg_read(A.UC_ARM_REG_PC) in self.own

    def mmio(self, base, size, read, write):
        """Chip registers. Stock may use them; the engine and the themes never need one."""
        def rd(uc, off, size, d):
            if self.ours():
                self._stray('theme reads a chip register', base + off)
            return read(uc, off, size, d)

        def wr(uc, off, size, v, d):
            if self.ours():
                self._stray('theme writes to a chip register', base + off)
            write(uc, off, size, v, d)
        self.uc.mmio_map(base, size, rd if self.own else read, None, wr if self.own else write, None)

    def _lcdrd(self, uc, off, size, page):
        self._stray('read from the display', page + off)
        return 0

    def _lcdwr(self, uc, off, size, v, page):
        port = {self.target.lcd_cmd: 0, self.target.lcd_data: 1}.get(page + off)
        if port is None or size != 1:
            return self._stray('%d-byte write next to the display ports' % size, page + off)
        self.owed += self.lcd_insns
        self.oled.write(port, v & 0xFF)

    def _ramwr(self, uc, t, a, size, v, d):          # besides its own memory and the stack, the engine only writes stock's "redraw everything" flag
        if self.ours() and (a, size) != (self.target.redraw, 1):
            self._stray("theme writes to stock's memory", a)

    def _pastrd(self, uc, t, a, size, v, d):
        if self.st or self.ours():
            self._stray('read past the end of the program', a)

    def _pastrun(self, uc, a, size, d):
        self._stray('running past the end of the program', a)

    # -- peripherals ------------------------------------------------------------------
    def _rd(self, uc, off, size, d):
        if 0x4800 <= off < 0x4a40:
            if off == 0x4804:
                return self.ee.out if self.sda_input() else self.pins.get(off, 1)
            return self.pins.get(off, int(off not in ACTIVE_HIGH))
        if 0x70000 <= off < 0x76000:
            q, r = self.rx[(off >> 12) & 7], off & 0xFFF
            if r == 0x18:                        # transmitter empty; receiver full, empty, has lost a byte
                return ((off >> 12) & 7 in self.lost) | (len(q) == 16) << 15 | (0 if self.txbusy.get((off >> 12) & 7, -1) == self.t else 1 << 28) | 1 << 22 | (0 if q else 1 << 14)
            if r == 0x1c:
                return self._rx_cause((off >> 12) & 7)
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

    def _uart(self, n):
        """Bytes arrive at the speed the firmware chose. Not 0 if the port wants an interrupt."""
        base = 0x70000 + (n << 12)
        baud = UART_CLOCK / ((self.regs.get(base + 0x24, 0) & 0xFFFF) + 2)
        self.part[n] = self.part[n] + baud / 100000 if self.wire[n] else 0
        while self.wire[n] and self.part[n] >= 1:
            self.part[n] -= 1
            if len(self.rx[n]) == 16:
                self.lost.add(n)
                self._stray('serial port receives more than its 16 bytes of memory hold', base)
                self.wire[n].popleft()
            else:
                self.rx[n].append(self.wire[n].popleft())
            self.last_rx[n] = self.t
        return self._rx_cause(n) & self.regs.get(base + 4, 0)

    def _rx_cause(self, n):
        """The port's interrupt status, which the firmware reads too: 1 = as many bytes as it asked for, 16 = fewer, but then a pause"""
        base, have = 0x70000 + (n << 12), len(self.rx[n])
        baud = UART_CLOCK / ((self.regs.get(base + 0x24, 0) & 0xFFFF) + 2)
        enough = (1, 4, 8, 14)[self.regs.get(base + 8, 0) >> 4 & 3]
        pause = (self.regs.get(base + 0x20, 0) & 0xFF) * 10000 / baud
        return (have >= enough) | (0 < have and self.t - self.last_rx[n] >= pause) << 4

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
                    self.wire[5].extend(self.dsp.receive(v & 0xFF))
        if off == 0x40000 and v & 0x80:          # watchdog switched on, or serviced
            if v & 1 or self.kick is None:
                self._kick()
        if off == 0x60020:
            self._voice(v)
        if off in (0x4800, 0x4804, 0x4000):
            self.ee.line(self.pins.get(0x4800, 1), 1 if self.sda_input() else self.pins.get(0x4804, 1))

    def _kick(self):
        if self.kick is not None and self.t - self.kick > self.kick_gap[0]:
            self.kick_gap = (self.t - self.kick, self.t)
        self.kick = self.t

    def _voice(self, v):
        self.spi = (self.spi + bytes([v & 0xFF]))[-3:]
        if len(self.spi) == 3 and self.spi[0] == 0xA6:
            self.voice.append((self.t / 10, self.spi[1] << 8 | self.spi[2]))

    def _srd(self, uc, off, size, d):
        return self.sys.get(off, 0)

    def _swr(self, uc, off, size, v, d):
        if 0xE100 <= off < 0xE120:
            v |= self.sys.get(off, 0)
        if self.st and off == 0xED08:
            self.vtor = v
        if 0xE180 <= off < 0xE1A0:
            self.sys[off - 0x80] = self.sys.get(off - 0x80, 0) & ~v
        self.sys[off] = v

    def _flashwr(self, uc, t, a, s, v, d):
        self._stray('write to flash', a)

    def _unmapped(self, uc, t, a, s, v, d):
        self._stray('unmapped access', a)
        return False

    # -- running ----------------------------------------------------------------------
    def irq_enabled(self, n):
        return self.sys.get(0xE100 + n // 32 * 4, 0) >> n % 32 & 1

    def _serve(self):
        """Run the interrupts that are waiting. If the program holds them off just now, let it go on until it no longer does."""
        uc = self.uc
        masked = lambda: uc.reg_read(A.UC_ARM_REG_PRIMASK) & 1  # noqa: E731
        ready = [n for n in self.pending if self.irq_enabled(n)]
        for _ in range(self.tick_insns // 20):
            if not ready or not masked():
                break
            self.resumed = self.pc
            uc.emu_start(self.pc | 1, 0xFFFFFFFE, count=20)
            self.pc = uc.reg_read(A.UC_ARM_REG_PC)
            self.owed += 20
        for n in ready:
            if not masked() and self.irq_enabled(n):  # else it stays pending
                del self.pending[n]
                self.irq(n)

    def irq(self, n):
        uc = self.uc
        ctx = uc.context_save()
        vec = struct.unpack('<I', uc.mem_read(self.vtor + 4 * (16 + n), 4))[0]
        uc.reg_write(A.UC_ARM_REG_LR, TRAP | 1)
        uc.reg_write(A.UC_ARM_REG_SP, (uc.reg_read(A.UC_ARM_REG_SP) - 0x68) & ~7)
        self.in_irq = True
        uc.emu_start(vec | 1, TRAP, count=2_000_000)
        self.in_irq = False
        if uc.reg_read(A.UC_ARM_REG_PC) != TRAP:
            raise RuntimeError('interrupt %d did not return' % n)
        uc.context_restore(ctx)

    def call(self, addr):
        """Run one firmware routine to completion with the main program paused."""
        uc, ctx = self.uc, self.uc.context_save()
        uc.reg_write(A.UC_ARM_REG_LR, TRAP | 1)
        uc.emu_start(addr | 1, TRAP, count=2_000_000)
        if uc.reg_read(A.UC_ARM_REG_PC) != TRAP:
            raise RuntimeError('routine 0x%x did not return' % addr)
        uc.context_restore(ctx)

    # -- things in the air ------------------------------------------------------------
    def key(self, name, down):
        keys = self.st.keys if self.st else dict(VOL_UP=VOL_UP, MENU=MENU, VOL_DOWN=VOL_DOWN, MUTE=0x4860)
        if down:
            self.pins[keys[name]] = 0
        else:
            self.pins.pop(keys[name], None)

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
            (self.rx if self.st else self.wire)[5].extend(radar_msg(op, body))
        if self.gun is not None:
            self.uc.mem_write(self.target.laser_gun, bytes([self.gun]))
            self.calls.append(self.base + self.target.laser_found)
        if self.gps_values:
            self.uc.mem_write(self.target.gps, self.gps_values)
            self.uc.mem_write(self.target.gps_lost_in, struct.pack('<H', 5000))      # ms until "GPS Not Connected"

    def tick(self):
        uc = self.uc
        if self.main_at is not None and self.t % 1000 == 0:      # ten reports a second
            self._receive()
        try:
            wait = min(int(self.owed), self.tick_insns)      # the display bus first; what doesn't fit goes to the next tick
            self.owed -= wait
            if wait < self.tick_insns:
                self.resumed = self.pc
                uc.emu_start(self.pc | 1, 0xFFFFFFFE, count=self.tick_insns - wait)
                self.pc = uc.reg_read(A.UC_ARM_REG_PC)
            while self.calls and self.pc == self.main_loop:
                self.call(self.calls.pop(0))
            if self.st:
                self.st.interrupts()
            else:
                if self.regs.get(0x50000, 0) >> 30 & 1:
                    self.pending[32] = True
                for n, vec in ((0, 104), (3, 107), (4, 108), (5, 109)):
                    if self._uart(n):
                        self.pending[vec] = True
            self._serve()
        except UcError as e:
            self.fault = '%s at pc 0x%x %s' % (e, uc.reg_read(A.UC_ARM_REG_PC), self.bad[-1:])
            return False
        self.t += 1
        if self.kick is not None and self.t - self.kick > self.wdt_ms * 10:
            self.fault = 'watchdog reset: not serviced for %d ms (pc 0x%x)' % (self.wdt_ms, self.pc)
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


def play(image, title, scale=5, target=NU):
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
        st.update(m=R7(image, target=target), t0=time.perf_counter(), last=None, seen=0)

    def bind(label, pin, key):
        b = tk.Button(bar, text='%s  (%s)' % (label, key), width=16)
        b.pack(side='left', padx=4)
        down, up = (lambda e: st['m'].key(pin, True)), (lambda e: st['m'].key(pin, False))
        b.bind('<ButtonPress-1>', down)
        b.bind('<ButtonRelease-1>', up)
        root.bind('<KeyPress-%s>' % key, down)
        root.bind('<KeyRelease-%s>' % key, up)

    bind('Vol -', 'VOL_DOWN', 'Left')
    bind('Menu', 'MENU', 'Down')
    bind('Vol +', 'VOL_UP', 'Right')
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
