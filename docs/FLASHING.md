# Putting a theme on your R7

You do this yourself, with Uniden's own Update Tool on a Windows PC. It takes a few minutes.

## Before you start

**The risk, plainly:** modified firmware can leave the detector unusable. The kit doesn't touch the part that accepts updates, and other owners report that
Recovery Mode nearly always rescues a failed update. But we don't know of a test on an R7 with a badly broken theme. If losing the detector is not acceptable, don't flash.

**Use this at your own risk.** You alone are responsible for what you flash and how you use it. The authors and contributors are not responsible for
bricked or damaged detectors, lost settings, voided warranties, missed or false alerts, speeding tickets, accidents, legal trouble or any other loss.

**Tested on one detector only:** a Uniden R7 with firmware v1.53 (153.150.127) and the Nuvoton display chip. If yours is different, you are the first to try it.

You need:

- the `.bin` that `kit.py build` wrote, and Uniden's **original** v1.53 `.bin` to go back to (it is in `firmware/`)
- the Update Tool for Windows (called "R Series Tool"; v2.27 is known to work) from [Uniden](https://www.uniden.info/download/index.cfm?s=R7)
- a USB cable that carries data, plugged straight into the PC, not through a hub

## Flash

1. Connect the detector and open the tool. It should say **CONNECTED** and **R7**.
2. Save your settings: **User Setting**, **Load from unit**, **Save file**. Recovery Mode can reset them.
3. Open **Download Files**, choose **Open** and pick your theme's `.bin`.
4. Tick **Recovery Mode**. The theme keeps version number 1.53, and without this the tool skips a version that is already installed.
5. Choose **Start Download**. Don't touch the detector, the cable or the PC until it says it has finished.
6. The detector restarts with your start-up screen. If your settings are gone, open the saved file and use **Store to unit**.

Look through the menu and the home screen before you drive, and check that you still hear the voice.

## Go back to the original

Do the same with Uniden's original `.bin`, also with Recovery Mode ticked.

## If it doesn't start

1. Unplug it. Hold **VOL-** and **VOL+** together while you plug in the USB cable.
2. In the tool, open Uniden's **original** `.bin`, tick **Recovery Mode** and choose **Start Download**.
3. If the tool can't see the detector, try another cable, another USB port, or restart the PC, then repeat step 1.

## Later updates

Installing a new firmware version from Uniden removes the theme. The kit only knows v1.53, so check for a newer kit before you update if you want to keep it.
