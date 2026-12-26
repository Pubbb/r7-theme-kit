"""STM32F4 peripherals used by STUI. Offsets are relative to 0x40000000."""
from unicorn.arm_const import UC_ARM_REG_PC

from r7emu import INSN

# Logical port -> USART, IRQ, receive DMA stream (if any).
UART = {0: (0x11000, 37, 0x26488), 3: (0x4800, 39, None), 4: (0x4c00, 52, 0x26040), 5: (0x5000, 53, 0x26010)}
PORT = {base: n for n, (base, _, _) in UART.items()}


class STM32:
    keys = dict(VOL_UP=(0x20410, 8), VOL_DOWN=(0x21010, 0), MENU=(0x20410, 9), MUTE=(0x20410, 4))

    def __init__(self, m):
        self.m = m
        m.tick_insns = round(11600 / INSN)       # 116 MHz
        # STUI sets the display bus to address setup 3, data 20; one more clock ends the write
        m.lcd_insns = (3 + 20 + 1) / INSN
        self.length = {}

    def map(self, uc):
        uc.mmio_map(0, 0x1000, None, None, self.boot_write, None)
        self.m.mmio(0x40000000, 0x100000, self.read, self.write)
        self.m.mmio(0x42000000, 0x2000000, self.bit_read, self.bit_write)
        bus = {}                                 # FSMC bank timing
        self.m.mmio(0xa0000000, 0x1000, lambda uc, off, size, d: bus.get(off, 0), lambda uc, off, size, v, d: bus.update({off: v}))

    def boot_write(self, uc, off, size, v, d):
        # The early delay loop services IWDG before its pointer is set. Boot flash is locked.
        if off == 0 and size == 4 and v == 0xaaaa and self.m.kick is None:
            return
        self.m._flashwr(uc, None, off, size, v, d)

    def bit_read(self, uc, off, size, d):
        return self.read(uc, off >> 7 << 2, 4, d) >> (off >> 2 & 31) & 1

    def bit_write(self, uc, off, size, v, d):
        reg, bit = off >> 7 << 2, off >> 2 & 31
        self.write(uc, reg, 4, (self.m.regs.get(reg, 0) & ~(1 << bit)) | ((v & 1) << bit), d)

    def read(self, uc, off, size, d):
        m = self.m
        v = m.regs.get(off, 0)
        if off == 0x23800:                       # HSI, HSE, PLL ready follow enable
            return (v & ~0x2020002) | ((v & 0x1010001) << 1)
        if off == 0x23808:
            return (v & ~12) | ((v & 3) << 2)
        if off == 0x23874:
            return v | ((v & 1) << 1)
        if off == 0x7004:
            return v | 0x4000
        if off in (0x12000, 0x12100):
            return 2
        if off in (0x1204c, 0x1214c):
            return 2600
        if 0x12000 <= off < 0x12400 or off in self.length or off in (0x800, 0x80c, 0x810, 0x13400):
            return v
        if off == 0x13408:
            return 3
        if off == 0x1340c:
            return 0x40
        if 0x20000 <= off < 0x21400 and off & 0x3ff == 0x10:
            v = {0x20010: 0xfffb, 0x21010: 0xdfff, 0x20810: 0xfdff | m.ee.out << 9}.get(off, 0xffff)
            for port, bit in m.pins:
                if port == off:
                    v &= ~(1 << bit)
            return v
        n = PORT.get(off & ~0x3ff)
        if n is not None:
            if off & 0x3ff == 0:
                if not m.in_irq and m.txbusy.get(n) == m.t:
                    uc.emu_stop()               # transmitter polling loop
                    return 0
                return 0xc0 | (0x20 if m.rx[n] else 0)
            if off & 0x3ff == 4:
                return m.rx[n].popleft() if m.rx[n] else 0
            if off & 0x3ff in (8, 12, 16, 20):
                return v
        if off in (0x300c, 0x7000, 0x23c00) or 0x20000 <= off < 0x21400 or 0x23800 <= off < 0x23890:
            return v
        m.unknown['r', off, uc.reg_read(UC_ARM_REG_PC)] += 1
        return v

    def write(self, uc, off, size, v, d):
        m = self.m
        m.regs[off] = v
        if off in (0x20018, 0x20818):            # PA8 clock, PC9 data, BSRR set/reset
            mask = 256 if off == 0x20018 else 512
            if v & (mask * 0x10001):
                level = int(bool(v & mask))
                m.ee.line(level if mask == 256 else m.ee.scl, level if mask == 512 else m.ee.sda)
        if off == 0x1340c:
            m._voice(v)
        if off == 0x3000 and v in (0xaaaa, 0xcccc):
            m.wdt_ms = (m.regs.get(0x3008, 4095) + 1) * (4 << min(m.regs.get(0x3004, 0), 6)) // 47      # its clock is 17 to 47 kHz
            m._kick()
        if off in (0x2648c, 0x26044, 0x26014):
            self.length[off] = v
        if off - 4 in PORT:
            n = PORT[off - 4]
            m.uart_tx[n].append(v & 255)
            m.txbusy[n] = m.t
            if n == 5:
                m.rx[n].extend(m.dsp.receive(v & 255))

    def interrupts(self):
        m = self.m
        if m.regs.get(0x800, 0) & m.regs.get(0x80c, 0) & 1:
            m.pending[30] = True
        for n, (base, irq, stream) in UART.items():
            if not m.rx[n] or not m.regs.get(base + 12, 0) & 32:
                continue
            if stream:
                if not m.regs.get(stream, 0) & 1 or not m.regs.get(stream + 4):
                    continue
                count = stream + 4
                pos = self.length[count] - m.regs[count]
                m.uc.mem_write(m.regs[stream + 12] + pos, bytes([m.rx[n].popleft()]))
                m.regs[count] = m.regs[count] - 1 or self.length[count]
            m.pending[irq] = True
