# R7 theme kit

Make your own animated theme for the **Uniden R7** radar detector: start-up, self test, home screen, radar alerts and laser alerts.
It is written so that you can hand it to an AI coding agent and describe what you want.

![The example theme](docs/example.png)

That is the example theme, `night_grid`. All of its art is made by code in this repository.

**What it changes:** only what is drawn on the screen. Detection, filters, GPS, voice and settings stay Uniden's.
**What it doesn't include:** any Uniden firmware, code or pictures. You download the official update yourself, and the kit changes a copy of it on your computer.

> **Read this before you flash anything**
>
> **Use this at your own risk.** You alone are responsible for what you flash and how you use it. The authors and contributors are not
> responsible for bricked or damaged detectors, lost settings, voided warranties, missed or false alerts, speeding tickets, accidents,
> legal trouble or any other loss.
>
> **Tested on one detector only:** a Uniden R7 with firmware v1.53 (153.150.127) and the Nuvoton display chip. A theme built with this method
> shows correctly on it; it hasn't been tested on the road. The example theme and this version of the kit have only run in an emulator.
> No other R7, model or firmware version has been tested.
>
> - This is unofficial. It isn't made, approved or supported by Uniden, and it may void your warranty.
> - Flashing modified firmware can leave the detector unusable. Uniden's tool has a Recovery Mode that usually rescues a failed
>   update, but we don't know of a test on an R7 with a badly broken theme, and nobody has verified it on hardware 1.x.x.
>   If you can't accept losing the detector, stop at the preview.
> - Radar detectors are illegal in some places, and so is changing firmware. Check the rules where you live.
> - Don't look at the animation while you drive. The sounds still tell you everything.

## Use it with an AI agent

1. Download or clone this repository and open the folder in your agent (Claude Code, Codex, Cursor or similar).
2. Download two files from [Uniden's R7 download page](https://www.uniden.info/download/index.cfm?s=R7):
   **Firmware Update V1.53** and the **Update Tool** for Windows.
3. Tell your agent something like this:

> Read AGENTS.md and follow it. I want a theme for my R7 that looks like ______.
> The official firmware is in my Downloads folder. Show me the preview before you build the final file.

The agent sets everything up, draws the theme, shows you pictures and tests it in an emulator against the original firmware.
You do the flashing, with Uniden's own tool: [docs/FLASHING.md](docs/FLASHING.md).

## Use it by hand

### Set up

You need Python 3.10 or newer and [Rust](https://rustup.rs). Rust 1.100.1 is the tested version, and the kit picks it by itself once it is installed:

```
rustup toolchain install 1.100.1 --profile minimal
```

Windows:

```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python kit.py setup "C:\path\to\the\firmware.zip"
```

macOS or Linux (flashing is best done on Windows):

```
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python kit.py setup /path/to/the/firmware.zip
```

With another Rust version, add its library for this chip: `rustup target add thumbv7em-none-eabi`. That route is not tested on a detector.

### Make a theme

| Command | What it does |
| --- | --- |
| `python kit.py new my_theme` | Copies the example to `themes/my_theme` |
| `python kit.py preview my_theme` | Pictures of every screen in `out/`. Add `--gif` for a one-minute drive |
| `python kit.py play my_theme` | Live window with buttons and fake radar signals |
| `python kit.py check my_theme --quick` | Compares it with the original firmware in about a minute |
| `python kit.py build my_theme` | Full comparison, then writes the file to flash in `out/` |

`preview`, `check` and `build` use about 60 % of the processors, so you can go on working. `--jobs 2` uses two, for example. The result is the same.

A theme is two files: `theme.py` (colours, pictures, texts) and `theme.rs` (what goes where, and what moves).
[docs/ENGINE.md](docs/ENGINE.md) lists everything they can use.

## Only this model, only this version

The kit works with the **R7** and firmware **v1.53**, and refuses anything else, because it depends on exact locations inside that version.
If Uniden releases a new version, those have to be found again ([docs/HOW_IT_WORKS.md](docs/HOW_IT_WORKS.md)).
We tested it on one R7 with firmware 153.150.127 (the Update Tool shows this number) and the Nuvoton display chip.

### Two display chips

Uniden's update holds a display program for each of two chips, and a normal build changes only the first one. On the detector, open the menu, go to the firmware version
and press Menu again: owners report hardware numbers `0.0.0`, `0.1.0` and `1.1.1`. We believe the first digit is the display chip, but that is a conclusion, not something Uniden states.

| Hardware | Display chip | Build with | State |
| --- | --- | --- | --- |
| 0.x.x | Nuvoton | `python kit.py build my_theme` | shown to work on our detector; reported to work on two others, hardware `0.0.0` and `0.1.0`, with an earlier version of this kit |
| 1.x.x | ST | `python kit.py build my_theme --hw st` | **experimental: only run in the emulator, never on a detector** |

`preview`, `play` and `check` take `--hw st` too. The ST chip has room for about 26 KB of art and code instead of 62 KB.
With the build for the other chip, a theme should simply not show up; nobody has tried that.

## Sharing

- **Share your theme folder** (`themes/my_theme`), never the finished `.bin`. That file contains Uniden's firmware.
- Share only art that you made or may use. Car, film and game logos are fine to look at on your own detector, but not yours to publish.
- Never add modified or paid firmware from other people.

## Licence and credits

The code, documents and example theme are under the [MIT licence](LICENSE). It doesn't cover Uniden's firmware.
"Uniden" and "R7" are used only to say which device this is for, and belong to their owners.

The file format was worked out from Uniden's public updates and cross-checked against two earlier projects:
[Uniden-Firmware-Decompilation-Tool](https://github.com/Ashwin-Iyer1/Uniden-Firmware-Decompilation-Tool) and
[uniden-firmware-tool](https://github.com/AngeloD2022/uniden-firmware-tool). None of their code is used here.
