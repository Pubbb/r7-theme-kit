# How it works

For people who want to change the kit, or move it to a new firmware version. Facts below are for R7 firmware **v1.53** and were found by reading the public update file and by running it in the emulator.

## The update file

`kit/r7container.py` describes the container. The part that matters here is `ui_nu`, the program of the display processor (Cortex-M4F, loaded at address 0).
It is stored with a simple reversible byte transformation. The file also carries a second display program (`STUI`) for a different chip, which the kit leaves alone.

## What a build changes

| Where | Stock | With a theme |
| --- | --- | --- |
| 0x1c05c | call "update display" (0x700c) in the main loop | call our `update` |
| 0x505e | call "draw boot logo" (0x6dd4) | call our `boot` |
| 0x5076 | wait 20 x 50 ms after the logo | 14 x 50 ms |
| 0x5088 | call "self test" (0x50e4) | the same, with stock's drawing silenced |
| 0x50f6, 0x5108, 0x511c, 0x5140, 0x53ca, 0x53ee, 0x5408 | waits inside the self test (0xf570) | paint a picture, then wait for the rest of the time |
| 0x9296 | call "scan bar" (0x58dc) | nothing |
| 0x1785c, 0x17866, 0x17870, 0x17880, 0x17890, 0x178a0, 0x17932, 0x1793e | the eight lowest-level display routines | same, but they do nothing while the gate byte is set |
| 0x2fa00 to 0x3f800 | empty flash | hooks, art, engine, theme |

That is 78 bytes of stock code in 20 places. Flash from 0x3f800 belongs to the firmware's own data and is never used.
`build.py` proves before it writes a file that nothing else differs, including every other section.

## A frame

1. The main loop calls `update`. `classify()` looks at the same variables as stock's own screen switch: a pop-up, camera alert or dark mode stays with stock.
2. For the home screen and radar or laser alerts it sets the gate byte. Stock's display code still runs in full, so all its decisions and side effects happen. Its pixels go nowhere.
3. The gate opens and `render()` paints 15 lines of our frame. Four passes make a picture. When an alert changes, a new frame starts at once.
4. When a screen goes back to stock, `classify()` sets stock's own "redraw everything" flag (0x20000348).

## Memory

The engine keeps its data at 0x20001200 to 0x200017b8. That is inside the 4 KB stack area (0x20000ef8 to 0x20001ef8), of which stock uses at most about 500 bytes from the top.
The checker measures how much is left in every scenario.

## Variables it reads

| Address | Meaning |
| --- | --- |
| 0x20000abc | Current alert: +0 type (4 laser, 5 X, 6 K, 7 Ka, 8 POP, 10 MRCD, 11 and 12 photo radar), +4 level, +8 MHz, +12 direction |
| 0x20000030 (u16) | Bands being received |
| 0x2000088c | Three more signals, 8 bytes each: band, level, direction, -, MHz (u16) |
| 0x2000004d, 0x20000050 | Pop-up showing |
| 0x200005be | GPS: fix, hour, minute, heading, speed, -, altitude (u16), below zero; +9 camera type (0x7f none) |
| 0x200001e2 | Status icon: 2, 5 quiet ride; 3 mute memory; 4, 6, 7 mute; 8 auto mute memory; 9 blocked |
| 0x200001e0 | Value in the left-hand box |
| 0x200008ec | Settings: +0xa hide gun names, +0xc9 mode, +0xd1 main display |
| 0x2000036c, 0x200001a9 | Dark mode |
| 0x20000349 | Which screen stock is on: 1 home, 2 alert |
| 0x20000080 | Clock, 0.1 ms |
| 0x20000022, 0x20000036, 0x20000355 | Battery (0.1 V), laser gun number, radar sweep flag |

## The display

176 x 60, RGB565. Commands go to 0x60000000 and data to 0x60000001: 0x15 columns, 0x75 lines, 0x5c pixels follow.

## The emulator and the checker

`kit/r7emu.py` runs the real program from reset, with stand-ins for the display, timer, settings memory, buttons, voice chip, GPS and radar processor.
`kit/checker.py` feeds stock and the theme the same input in about 60 situations and compares every decision, everything sent to the other chips, and the pictures.
It can't tell you how the real display looks, how fast its bus is, or anything about the updater. Photo radar alerts can't be triggered in it, so those screens are untested.

## Moving to a new firmware version

Every address in `build.py`, `engine.rs`, `art.py`, `checker.py` and `r7emu.py` has to be found again and `CODE_SHA` updated. `build.py` stops if a call it wants to replace isn't where it expects it.
Compare the old and new `ui_nu` first: often most code only moved. Don't skip the checker's full run, and try it on a detector whose owner accepts the risk.
