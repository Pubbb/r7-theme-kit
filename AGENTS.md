# Instructions for AI agents

You are helping the owner of a Uniden R7 radar detector make a theme for its screen. This file is the whole workflow. Read it to the end first,
then `docs/ENGINE.md` before you write a theme. Talk to the owner in plain words; most are not programmers.

## Rules

1. **Looks only.** Never change detection, filters, sound, GPS or settings. In practice: edit only files in `themes/<name>/`.
   Leave `kit/`, `engine/` and `kit.py` alone unless the owner asks for work on the kit itself.
2. **Only the official file.** Build from Uniden's unmodified v1.53. `kit.py setup` checks that. Never use modified or paid firmware.
3. **An alert must stay honest.** Every radar alert shows the band, the full frequency, the direction, the signal strength and the mute state,
   readable at a glance. Never hide, delay, invent or soften one. The checker enforces this. Don't weaken the checker to make a theme pass.
4. **The owner flashes, not you.** Never run Uniden's update tool. Before they flash, tell them the risk (below) in your own words
   and show them the "Use this at your own risk" and "Tested on one detector only" paragraphs from `README.md`, unchanged.
5. **Share nothing of Uniden's.** Never commit, upload or paste firmware, anything in `firmware/`, `build/` or `out/`, or a finished `.bin`.
6. **Ask before you download or install** anything, and say what it is. The owner downloads the firmware from Uniden; don't look for it elsewhere.
7. **Art needs permission.** Draw your own or use pictures the owner may use. If they want a brand logo or a film character, that is for their own
   detector only: say so, and keep that theme out of anything public.

## Workflow

### 1. Ask what they want

Ask only what you can't guess. Useful: the overall look, something to show as the target or mascot (a picture of theirs helps),
colours, and what the start-up should say. Tell them the screen is 176 x 60 pixels, so bold and simple works best.

### 2. Set up

Follow "Set up" in `README.md`, then run `python kit.py setup <the official zip, or the folder it is in>` until it says `Ready.`
On Windows, if you can't activate the environment, call `.venv\Scripts\python.exe kit.py ...` directly.
If the owner hasn't downloaded the firmware: it is "Firmware Update V1.53" on <https://www.uniden.info/download/index.cfm?s=R7>.

### 3. Design

```
python kit.py new <name>
python kit.py preview <name>
```

Then edit `themes/<name>/theme.py` and `theme.rs`. Start from the example and change one screen at a time.
**After every change, run `preview` and open `out/<name>_screens.png` to look at it yourself.** Check for:

- text that touches or covers other text, or runs off the edge (the last rows show the awkward cases: long texts, three signals at once, no GPS)
- text that is hard to read on its background: add an outline, or darken what is behind it
- the target or mascot growing clearly from weak to strong
- a strong target from the side that is cut off or covers something
- the muted alert looking clearly different from a live one

Run `python kit.py check <name> --quick` when the alert screen is roughly done, and again after each larger change.

### 4. Show the owner

Run `python kit.py preview <name> --gif` and show them both files in `out/`. `python kit.py play <name>` opens a live window they can try.
Change it until they say they are happy. Don't go on without that.

### 5. Build the file

First ask for the hardware number (menu, firmware version, press Menu again). 0.x.x takes the normal build. 1.x.x needs `--hw st`, which has never
been on a real detector: say that plainly, and that they would be the first. For any other number, stop and say that you don't know.

```
python kit.py build <name>
```

This runs the full comparison with the original firmware. It takes 5 to 10 minutes, so allow for that in your timeout. Run one check at a time. No file is written unless everything passes.
`note` lines are suggestions; fix them or tell the owner what is missing. The result is `out/R7_v<version>_<name>_nu_<time>.bin` (version 201 or higher; `_st_` with `--hw st`), with a report next to it.

### 6. Hand over

Give the owner `docs/FLASHING.md` and walk them through it. Tell them plainly:

- It has been tested in an emulator, which is not the detector. Real colours and speed can differ a little.
- They flash at their own risk; the authors of this kit are not responsible for a bricked detector, a missed alert, a ticket or anything else.
- This was tested on one R7 only (firmware 153.150.127, Nuvoton display chip). Nobody knows yet how other units behave.
- Flashing modified firmware can leave the detector unusable. On hardware 0.x.x, Recovery Mode usually rescues a failed update, but that isn't guaranteed.
- On hardware 1.x.x, nobody has verified the installation, Recovery Mode or the way back. Don't promise any of them. Read them the warning at the top of the steps in `docs/FLASHING.md` before anything else.
- The radar starts later than on the original firmware, by the length of the start-up animation. `build` prints both times ("Start-up"); tell them the difference.
- How to go back on hardware 0.x.x: flash Uniden's original file the same way.

Then ask what they see: start-up, home screen, menu, and an alert when they next meet one.

## When something goes wrong

| You see | Do this |
| --- | --- |
| `The theme did not compile` | Read the first error. Line numbers refer to `build/<name>/all.rs`, which ends with your `theme.rs`. See "What Rust you can use" in `docs/ENGINE.md` |
| `undefined symbol: core::panicking` | You divided by a variable or indexed an array. Divide by constants; put tables in `theme.py` |
| `Too big by ... bytes` | Fewer full-screen pictures (5.3 KB each), or fewer or smaller sprites. With `--hw st` there is less than half the room |
| `frequency / band / direction not found` | It is missing, covered by something, touching a pixel of the same colour, or too low in contrast |
| `signal bars ...` | `METER_POINTS` in `theme.py` must lie inside your bars, and unlit bars must be exactly `METER_OFF` |
| `main loop held up`, `radar starts ... later` | `theme_row()` does too much per line. Move sums into a table in `theme.py`, or start-up has too many pictures |
| `radar decisions differ`, `a radar decision comes ... later` | `theme_row()` may do too much per line. Or you wrote to memory that isn't yours. Use only the functions in `docs/ENGINE.md`; never call `s()`, `w8()` or `w16()` with your own addresses |
| A screen you didn't theme looks like stock | Correct. Menus, pop-up messages, camera alerts and dark mode stay as Uniden made them |
