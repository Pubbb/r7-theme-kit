# Putting a theme on your R7

You do this yourself, with Uniden's own Update Tool on a Windows PC. It takes a few minutes.

## Before you start

**The risk, plainly:** modified firmware can leave the detector unusable. The kit doesn't touch the part that accepts updates, and other owners report that
Recovery Mode nearly always rescues a failed update. But we don't know of a test on an R7 with a badly broken theme. If losing the detector is not acceptable, don't flash.

**Use this at your own risk.** You alone are responsible for what you flash and how you use it. The authors and contributors are not responsible for
bricked or damaged detectors, lost settings, voided warranties, missed or false alerts, speeding tickets, accidents, legal trouble or any other loss.

**Tested on one detector only:** a Uniden R7 with firmware v1.53 (153.150.127) and the Nuvoton display chip. If yours is different, you are the first to try it.

**Check the file name.** Right before the date it says which display chip the file is for: `_nu_` for hardware 0.x.x, `_st_` for hardware 1.x.x.

**Files made with `--hw st`** (`_st_`) have never been on a detector. The program that receives updates on that chip is not in
Uniden's file, so nobody could check how it handles a display program that is longer than the original. A developer of modified R7 firmware has also advised against Recovery Mode on this newer
hardware, some years ago; we don't know if that still holds.

> **Stop here if your file has `_st_` in its name.** The steps below, for installing, for going back and for rescue, are for the Nuvoton chip (hardware 0.x.x) only.
> On hardware 1.x.x nobody has verified any of them: not that the tool accepts the file, not that the theme starts, and not that Uniden's original file or Recovery Mode brings the detector back.
> Decide now whether you accept that it may never work again. If not, don't flash. There is no tested way out that we could give you.

You need:

- the `.bin` that `kit.py build` wrote, and Uniden's **original** v1.53 `.bin` to go back to (it is in `firmware/`)
- the Update Tool for Windows (called "R Series Tool"; v2.27 is known to work) from [Uniden](https://www.uniden.info/download/index.cfm?s=R7)
- a USB cable that carries data, plugged straight into the PC, not through a hub

## Flash (Nuvoton chip, hardware 0.x.x)

1. Connect the detector and open the tool. It should say **CONNECTED** and **R7**.
2. Save your settings: **User Setting**, **Load from unit**, **Save file**, in case they get reset.
3. Open **Download Files**, choose **Open** and pick your theme's `.bin`.
4. Leave **Recovery Mode** off. The display part of your theme has its own version number, 2.01 or higher, so the tool sees that it differs and sends only that part.
   This worked on our detector with a theme built by the same method. Owners of other R7s report the same, one of them with hardware 0.1.0 and Uniden's Mac tool.
   If the tool says there is nothing to update, tick **Recovery Mode**. Some owners advise against that on R7s with newer parts, because it also reinstalls the program of the radar processor.
5. Choose **Start Download**. Don't touch the detector, the cable or the PC until it says it has finished.
6. The detector restarts with your start-up screen. If your settings are gone, open the saved file and use **Store to unit**.

Look through the menu and the home screen before you drive, and check that you still hear the voice.

## Go back to the original (Nuvoton chip, hardware 0.x.x)

Do the same with Uniden's original `.bin`. The tool sends it because the number differs, even though it is lower. If it doesn't, tick **Recovery Mode**.

## If you see Uniden's own screens after flashing a theme (Nuvoton chip, hardware 0.x.x)

At every start the detector checks the theme. If the check finds damage, it uses the original screens. Flash the theme again
(tick **Recovery Mode**, because the number is now the same). This has only been tested in the emulator, and it can't help if the original part of the program, or the check itself, is missing or damaged.

## If it doesn't start (Nuvoton chip, hardware 0.x.x)

1. Unplug it. Hold **VOL-** and **VOL+** together while you plug in the USB cable.
2. In the tool, open Uniden's **original** `.bin`, tick **Recovery Mode** and choose **Start Download**.
3. If the tool can't see the detector, try another cable, another USB port, or restart the PC, then repeat step 1.

## Later updates

Installing a new firmware version from Uniden removes the theme. The kit only knows v1.53, so check for a newer kit before you update if you want to keep it.
