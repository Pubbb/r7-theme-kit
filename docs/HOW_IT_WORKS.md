# How it works

For people who want to change the kit, or move it to a new firmware version. Facts below are for R7 firmware **v1.53** and were found by reading the public update file and by running it in the emulator.

## The update file

`kit/r7container.py` describes the container. The part that matters here is `ui_nu`, the program of the display processor (Cortex-M4F, loaded at address 0).
It is stored with a simple reversible byte transformation. The file also carries the same program compiled for an ST chip (`STUI`). A build changes one of the two, never both.

The addresses on this page are those of `ui_nu`. `kit/targets.py` lists them for both programs, and no other code contains any. (The two emulator files contain addresses of chip registers and pins, which are not part of the programs.) What differs on the ST chip:

- It runs at 0x08008000. The 32 KB before that belong to the boot program, which is not in the update file.
- Display commands go to 0x60000000 as well, but data goes to 0x60010000.
- A theme must end at offset 0x38000. Up to there it stays in the flash sector where the original program ends, which an update has to erase anyway. Nothing in `STUI` uses the
  flash after that, but we can't see whether an update erases it. `build.py` refuses a higher limit.
- `STUI` contains no check of its own length or contents that we could find. What the boot program checks is unknown.

## What a build changes

| Where | Stock | With a theme |
| --- | --- | --- |
| 0x400 | version number 153 (u16: model << 10, plus version) | 201 or higher, also in the trailer behind the program |
| 0x5052 | call "set colour" (0x9d60), the first call at every start | check the added code, then the same |
| 0x1c05c | call "update display" (0x700c) in the main loop | call our `update` |
| 0x505e | call "draw boot logo" (0x6dd4) | call our `boot` |
| 0x5076 | wait 20 x 50 ms after the logo | 14 x 50 ms |
| 0x5088 | call "self test" (0x50e4) | the same, with stock's drawing silenced |
| 0x50f6, 0x5108, 0x511c, 0x5140, 0x53ca, 0x53ee, 0x5408 | waits inside the self test (0xf570) | paint a picture, then wait for the rest of the time |
| 0x9296 | call "scan bar" (0x58dc) | nothing, or the scan bar if the check failed |
| 0x1785c, 0x17866, 0x17870, 0x17880, 0x17890, 0x178a0, 0x17932, 0x1793e | the eight lowest-level display routines | same, but they do nothing while the gate byte is set |
| 0x2f8d8 to 0x2fa00 | blank | the guard: the check, and the choice between theme and stock |
| 0x2fa00 to 0x3f800 | empty flash | hooks, art, engine, theme |

That is 84 bytes of stock code in 22 places, plus the blank bytes. Flash from 0x3f800 belongs to the firmware's own data and is never used.
`build.py` proves before it writes a file that nothing else differs, including every other section.

## The guard

At every start, `check` adds up all words from 0x2fa00 to the end of the theme and compares the result with the number `build.py` stored. Only if it matches is the byte at 0x20001203 set to 1.
Every call into the theme goes through the guard, which looks at that byte and otherwise goes where stock went. So a theme whose tail is damaged or only half written gives stock's own screens.
It can't help when stock's part of the program, the redirected calls or the guard itself are missing or damaged, or against a mistake in a theme that arrived intact.

`STUI` has only 24 blank bytes at its end, so there the guard is the first thing behind the program, at 0x31000. It is weaker for that: if those first 256 bytes themselves are missing or damaged, nothing catches it.

## The version number

Without Recovery Mode, the update tool sends a part when its number differs from the one on the detector, higher or lower. `kit.py build` uses 201, 202 and so on, one more than the newest file in `out/`.

## A frame

1. The main loop calls `update`. `classify()` looks at the same variables as stock's own screen switch: a pop-up, camera alert or dark mode stays with stock.
2. For the home screen and radar or laser alerts it sets the gate byte. Stock's display code still runs in full, so all its decisions and side effects happen. Its pixels go nowhere.
3. The gate opens and `render()` paints a few lines of our frame. When an alert changes (band, level, direction, frequency or mute), a new frame starts at once.
   If the frame for the change before it is still being painted, that one is finished first. Otherwise quick changes would only ever repaint the top, and the signal bars at the bottom would stay old.
   Stock empties its radar buffer once per pass, and a report takes about 1 ms on the wire. With longer passes the reports of two signals arrive in the same pass more often,
   and stock may then show only one of them. So a pass is short. The numbers are in `kit/targets.py`:

   | Lines per pass | Nuvoton | ST |
   | --- | --- | --- |
   | first frame after an alert has changed (`first_slice`) | 3 | 5 |
   | all others, home screen included (`slice`) | 1 | 2 |

   In the emulator a new alert is complete about 74 ms after the signal on the Nuvoton chip and 59 ms on the ST chip. Stock paints its own from about 43 to 70 ms.
   A new laser gun name or a change in the list of other signals waits for the next frame; at 60 ms per frame that took up to 95 ms on the Nuvoton chip.
4. When a screen goes back to stock, `classify()` sets stock's own "redraw everything" flag (0x20000348).

In the start-up self test each wait first paints a whole picture, and `test_wait()` returns what is left of the wait. What painting takes beyond whole milliseconds is carried over to the next wait.
Stock's own drawing also takes time, which is missing because it is silenced: on average 0.7 ms per wait on the Nuvoton chip and 0.5 on the ST chip (`test_draw`, in 0.1 ms, measured in the emulator).

## Memory

The engine keeps its data at 0x20001200 to 0x200017bf. That is inside the 4 KB stack area (0x20000ef8 to 0x20001ef8), of which stock uses at most about 500 bytes from the top.
The checker measures how much is left in every scenario, start-up included, and wants at least 600 bytes.

The emulator runs one interrupt at a time, but the chips can stack them: both programs give theirs three priorities, 0xd0, 0xe0 and 0xf0, so at most three can be nested.
Each one stores 104 bytes of registers (more than 32 only if the interrupted code used floating point) and up to 4 to line up the stack. What the handlers themselves need, added up from
their machine code along the deepest chain of calls:

| Priority | `ui_nu` | `STUI` |
| --- | --- | --- |
| 0xf0 | 0.1 ms timer (interrupt 32): 32 bytes | 0.1 ms timer (30): 16 |
| 0xe0 | serial ports (104, 107 to 109): up to 56 | serial ports (37, 39, 52, 53): up to 56 |
| 0xd0 | interrupt 65: 48 | interrupt 28: 24 |
| all three, with 3 x 108 bytes of registers | 460 | 420 |

So 600 bytes are enough even if the measurement had missed every interrupt, and it includes at least some of them.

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

`kit/r7emu.py` (with `kit/r7emu_st.py` for the ST chip, probably an STM32F446) runs the real program from reset, with stand-ins for the display, timer, settings memory, buttons, voice chip, GPS and radar processor.
`kit/checker.py` feeds stock and the theme the same input in about 70 situations and compares the two runs. What that covers:

- What stock has decided (band, level, direction, frequency, mute, which screen) is looked at every 5 ms. States that last 30 ms or less are left out, because they can fall between two looks
  (a state just above that in one run and just below in the other counts as equal, if all states, short ones included, are the same).
- Each of these changes must come within 40 ms of the same change with stock, counted from the input before it. In real runs 99 % are within 5 ms and the largest difference was 20. A lost radar report would make it about 100.
- Messages to the radar processor: all of them, in order, from the start. For the other serial ports only which different messages were sent, not how often or in which order, and not what is sent while the detector starts.
- The compass follows a moving car and holds still in a parked one. This is one of the few things we show differently on purpose: stock shows the heading from GPS at any speed. The scenario writes finished GPS values, so it does not test stock's own decoding.
- Pop-ups are held on the screen, and one runs out by itself after its 2 seconds.
- While the signal strength changes every 3 ms, the whole panel must be painted again at least every 100 ms.
- Voice prompts are compared in order, but a prompt that repeats may do so slightly more or less often. The settings memory must be the same at the end of each scenario.
- Pictures are compared at the end of each step (three looks, 12 ms apart, of which the best counts), not in between. The display must be switched on or off as with stock, and on for alerts.
- The "slowest main loop" in the summary leaves out gaps of 1 s or more, which stock has too. The limit in each scenario does include them.

It can't tell you how the real display looks, or anything about the updater. Photo radar alerts can't be triggered in it, so those screens are untested.

A theme fails the check when the emulator sees something the chip would not forgive:

- a write to the display that isn't one byte to exactly the command or the data address, or a read from it
- code of ours that uses a chip register, or writes anywhere in memory except the engine's own part, the stack and stock's "redraw everything" flag (0x20000348)
- a read past the end of the program by our code; on the ST chip by any code, and running past the end as well
- any access to memory that doesn't exist. On the ST chip that includes everything below 0x08000000 except the watchdog value 0xAAAA that stock itself writes to address 0 while it starts
- less than 600 bytes of stack left, or more than 200 ms between two services of the watchdog, in the start-up self test too

On the ST chip every byte to the display costs 24 clocks (address 3, data 20, end 1), because `STUI` sets the bus that way at 0x18b9e.
On the Nuvoton chip it is 13: `ui_nu` sets access time 5 and hold time 2 (0x40010004 = 0x50000120), and address and hand-over take about 6 more. 18 is the most we could make of it.
Both are readings of the chips' timing rules, not measurements. The Nuvoton chip runs at 50.2 MHz (22.1184 x 59 / 13 / 2, which `ui_nu`'s own clock routine at 0x548 confirms), the ST chip at 116 MHz,
and an instruction is taken as 1.4 clocks on both. The first versions of this kit assumed 84 MHz for the Nuvoton chip, so their timings were too good. Bytes from the radar processor arrive one by one at 115,200 baud, and its port holds 16 of them. If it ever receives more than that, the check fails.

The Nuvoton watchdog resets after 668 ms. The ST watchdog is modelled with its clock at the fastest the chip allows, 47 kHz: it resets after 477 ms.

## Moving to a new firmware version

Every address in `targets.py` and the pins in `r7emu.py` and `r7emu_st.py` have to be found again and `CODE_SHA` updated. `build.py` stops if a call it wants to replace isn't where it expects it.
Compare the old and new `ui_nu` first: often most code only moved. Don't skip the checker's full run, and try it on a detector whose owner accepts the risk.
