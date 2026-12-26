"""The two display processors an R7 can have, and where everything is in the program of each.

Uniden's update file carries a program for both. `NU` is the Nuvoton chip (hardware 0.x.x), `ST` the ST chip (hardware 1.x.x).
Both programs come from the same source, so each address below has a counterpart. Same names in both. Every address inside the
two programs and in their memory is here, and no other code may contain any; the emulator files only know the registers and pins of the chips.
Flash addresses are offsets into the program; add `base` for the address the chip uses.
"""
from types import SimpleNamespace

NU = SimpleNamespace(
    name='nu', section='ui_nu', base=0, flash=0x80000, ram=0x20000000, ram_size=0x10000,
    stock_len=0x2f8d8, stock_pad=0x2fa00, version_at=0x400,
    guard=(0x2f8d8, 0x2fa00),           # where guard() in build.py goes: bytes that stock leaves blank
    limit=0x3f800,                      # the firmware keeps its own data in flash from here
    lcd_cmd=0x60000000, lcd_data=0x60000001,
    engine_ram=0x20001200, stack_top=0x20001ef8,
    # slice: lines painted per pass of the main loop. So few, because a pass must be shorter than a radar report takes on the wire (about 1 ms):
    # stock handles the reports of several signals one by one only if it sees them in different passes.
    # first_slice: the same for the first frame after an alert has changed, which should be there quickly
    # test_draw: 0.1 ms that stock's own drawing takes per step of the self test, on average. We leave it out, so our waits must be that much longer
    slice=1, first_slice=3, test_draw=7,
    # calls and routines that build.py changes or uses
    update_call=0x1c05c, update=0x700c, scan_call=0x9296, scan=0x58dc, boot_call=0x505e, boot_logo=0x6dd4,
    check_call=0x5052, set_colour=0x9d60,       # the first call of the boot screen routine, also made after a watchdog restart
    hold_at=0x5076, delay_ms=0xf570, test_call=0x5088, test=0x50e4, test_over=0x508c, draw_alert=0x90d4,
    test_waits=(0x50f6, 0x5108, 0x511c, 0x5140, 0x53ca, 0x53ee, 0x5408),      # the first four belong to the title
    lcd={0x1785c: 'begin', 0x17866: 'begin', 0x17870: 'setx', 0x17880: 'setx', 0x17890: 'sety', 0x178a0: 'sety', 0x17932: 'put', 0x1793e: 'put'},
    # art inside the firmware
    font1=0x2d379, font2=0x2bd92, font9=0x2c024, photo_label=0x1ff54,
    band_labels={5: 0x1fd9a, 6: 0x1fd4a, 7: 0x1fcfa, 8: 0x1fdea, 10: 0x1fe3a, 11: 0x1fe8a, 12: 0x1feda},   # by alert type
    # places the emulator needs
    main_loop=0x1112a, settings_loaded=0x17c2c, idle=(0xf592, 0x1b37a), laser_found=0x10860,
    tx_wait={0x1b67e: 5, 0x1b66a: 5, 0x1b8aa: 4, 0x1b8be: 4, 0x1b8d0: 4, 0x1b8fa: 4, 0x1b90e: 4},      # loops that wait for serial port 4 or 5
    # variables
    alert=0x20000abc, bands=0x20000030, others=0x2000088c, popup1=0x2000004d, popup2=0x20000050, popup_time=0x2000038e, gps=0x200005be,
    status=0x200001e2, left_box=0x200001e0, settings=0x200008ec, dark=0x2000036c, dark2=0x200001a9, mute1=0x2000036d, mute2=0x2000036e,
    mute3=0x2000036f, screen=0x20000349, redraw=0x20000348, clock=0x20000080, battery=0x20000022, gun=0x20000036, sweep=0x20000355,
    city=0x200003c4, gps_lost_in=0x2000008c, laser_gun=0x20000edc, quiet_ride=0x200009c3, blocked=0x2000099c)

# Found by matching code around each NU address, then confirmed by disassembly.
ST = SimpleNamespace(
    name='st', section='STUI', base=0x08008000, flash=0x78000, ram=0x20000000, ram_size=0x20000,      # 512 KB of flash; the first 32 belong to the boot program
    stock_len=0x30fe8, stock_pad=0x31000, version_at=0x400,
    guard=(0x31000, 0x31100),           # only 24 blank bytes in this program, so the guard is the first thing we add
    limit=0x38000,                      # end of the last flash sector stock itself occupies; nobody knows if an update erases the next one
    lcd_cmd=0x60000000, lcd_data=0x60010000,
    engine_ram=0x20001ba0, stack_top=0x20002898,
    slice=2, first_slice=5, test_draw=5,
    update_call=0x1d8c4, update=0x8594, scan_call=0xa81e, scan=0x6e70, boot_call=0x65f2, boot_logo=0x835c, check_call=0x65e6, set_colour=0xb2e8,
    hold_at=0x660a, delay_ms=0x10c70, test_call=0x661c, test=0x6678, test_over=0x6620, draw_alert=0xa65c,
    test_waits=(0x668a, 0x669c, 0x66b0, 0x66d4, 0x6960, 0x6984, 0x699e),
    lcd={0x18f04: 'begin', 0x18f0e: 'begin', 0x18f18: 'setx', 0x18f30: 'setx', 0x18f48: 'sety', 0x18f60: 'sety', 0x18ffc: 'put', 0x1900c: 'put'},
    font1=0x2ea81, font2=0x2d49a, font9=0x2d72c, photo_label=0x2165c,
    band_labels={5: 0x214a2, 6: 0x21452, 7: 0x21402, 8: 0x214f2, 10: 0x21542, 11: 0x21592, 12: 0x215e2},
    main_loop=0x12866, settings_loaded=0x19322, idle=(0x10c92, 0x1c864), laser_found=0x11fa8, tx_wait={},
    alert=0x2000145c, bands=0x20000024, others=0x2000122c, popup1=0x20000041, popup2=0x20000044, popup_time=0x20000332, gps=0x20000610,
    status=0x2000018e, left_box=0x2000018c, settings=0x2000128c, dark=0x20000314, dark2=0x20000159, mute1=0x20000315, mute2=0x20000316,
    mute3=0x20000317, screen=0x200002f5, redraw=0x200002f4, clock=0x20000070, battery=0x20000016, gun=0x2000002a, sweep=0x20000301,
    city=0x2000035c, gps_lost_in=0x20000082, laser_gun=0x2000187c, quiet_ride=0x20001363, blocked=0x2000133c)

TARGETS = {t.name: t for t in (NU, ST)}
