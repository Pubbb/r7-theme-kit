# Writing a theme

A theme is a folder in `themes/` with two files.

- **`theme.py`** runs on your computer. It makes the colours, pictures, texts and number tables.
- **`theme.rs`** runs on the detector. It decides what is where in each frame.

The screen is 176 x 60 pixels, (0, 0) is top left. A new frame is made every `FRAME_MS` (60 ms). There is no memory for a whole picture,
so a frame is described first and then painted one line at a time.

## theme.rs

You must write these six functions:

```rust
fn theme_boot(t: i32)     // start-up picture t, from 0 to BOOT_FRAMES - 1
fn theme_home(t: i32)     // the idle screen; t goes up by 1 every frame
fn theme_alert(t: i32)    // a radar alert
fn theme_laser(t: i32)    // a laser alert
fn theme_selftest(t: i32) // title of the start-up self test, t from 0 to about 23
fn theme_row(y: i32)      // paint line y of the frame that one of the others described
```

All but `theme_row` put things on a list: `text()`, `sprite()`, `boxed()` and so on. `theme_row(y)` then paints the background of line y and calls
`sprites_row(y)`, `boxes_row(y)`, `items_row(y)` in the order they should overlap (texts are items). Anything the background needs to know goes through theme variables.

### What the detector knows

| Function | Gives |
| --- | --- |
| `band()`, `band_text(b)`, `band_colour(b)` | 0 X, 1 K, 2 Ka, 3 POP, 5 MRCD, 6 RT3, 7 RT4 (photo radar); its name; its colour from `BAND_COLOURS` |
| `level()` | Signal strength 1 to 8 |
| `direction()`, `direction_text(d)` | 1 ahead, 2 behind, 3 beside; `FRONT`, `REAR`, `SIDE` |
| `has_freq()`, `freq_mhz()` | Photo radar has no frequency. Show the others as `num(freq_mhz(), 3)`, for example `34.712` |
| `other(i)` | Other signals at the same time, i = 0 to 2: `let (b, d) = other(i);` where b is -1 for none |
| `testing()` | True while the self test shows sample alerts. It calls `theme_alert` and `theme_laser` with X, K, Ka and laser at three strengths, and every function here then gives the sample's values. Mark them, for example with `S_SELFTEST` |
| `muted()`, `status_text()` | Must be shown on alerts, laser and home: `MUTED`, `Q-RIDE`, `AUTO MEM` ... (up to 8 letters) |
| `gun_text()` | Name of the laser gun, or empty (`r8(gun_text()) == 0`) |
| `gps_fix()`, `clock_text()`, `heading()`, `heading_text(h)` | Clock text is empty without a fix; heading is 0 to 7 (N, NE ...), or -1 without a fix or before the car has moved. Until the display shows 7 mph (10 km/h) it stays what it was: the heading comes from GPS, and in a parked car that is noise |
| `box_kind()`, `box_text()` | The value the owner picked in the menu (speed, altitude, voltage, compass): `let (value, unit) = box_text();`. Kind 0 none, 1 number, 2 compass |
| `mode()`, `mode_text()` | `HWY`, `CITY`, `ADV` |
| `wants_scan()`, `heartbeat()` | The owner wants to see movement at home; flips between 0 and 1 with every finished radar sweep |

A text is an address (`u32`). Texts from `num()`, `box_text()` and `clock_text()` share one small buffer: draw one before you ask for the next.
Drawing remembers the letters, not the buffer, so that is all you have to mind.

### Things to put in a frame

At most 48 letters and symbols, 24 boxes and 6 sprites per frame. More are left out silently.
Each kind is painted in the order you add it, so a later sprite covers an earlier one (a frame or window around a target, for example). Drawing partly or fully outside the screen is safe.

| Function | Draws |
| --- | --- |
| `text(size, t, x, y, colour, outline)` | The kit's own letters; size 1, 2 or 3 is 7, 14 or 21 lines high and 6, 12 or 18 pixels per letter. Returns the x after it |
| `text_mid(size, t, cx, ...)`, `text_right(size, t, x, ...)`, `text_w(size, t)` | Centred on cx; ending at x; width |
| `tab(t, cx, y, colour, back)` | Small text on a slanted label, 9 lines high |
| `stock_text(font, t, x, y, colour)` | Letters already in the owner's firmware. Font 1: 16 lines, digits. Font 2: 26 lines, digits. Font 9: 24 lines, all letters |
| `stock_band(x, y, colour)`, `photo_label(x, y, colour)` | Band label 32 x 20 and photo radar label 48 x 13, also from the firmware |
| `arrow(d, x, y, colour)`, `small_arrow(d, x, y, colour)` | Direction arrow 17 x 15, or 5 x 3 |
| `sprite(SET, i, cx, base)`, `sprite_lit(SET, i, cx, base, light)` | Picture i of a set, centred on cx, standing on line `base`; light 0 to 32 |
| `sprite_w(SET, i)`, `sprite_h(SET, i)` | Its size |
| `boxed(x, y, w, h, colour, slant, k)` | Filled box; slant 0 is upright, 8 is 45 degrees; k is opacity 0 to 32 |
| `brackets(cx, cy, half_w, half_h, n, colour)` | Four corner marks (uses 8 boxes) |

### In `theme_row(y)`

| Function | Does |
| --- | --- |
| `image_row(IMG, y)`, `image_row_pal(IMG, PALETTE, y)` | Line y of a picture, in its own or other colours |
| `fill(x0, x1, c)`, `fillm(x0, x1, c, k)` | Colour a stretch; blended with opacity k (0 to 32) |
| `px(x, c)`, `pxm(x, c, k)`, `mix(a, b, k)` | One pixel; blended; mix two colours |
| `shade_right(x, k)` | Darken everything right of x, for readable text |

`theme_row` runs 1,000 times a second. One pass over the line with simple sums is fine; several nested loops are not. The checker measures it.

### Theme variables

`v(i)` and `set(i, value)`, i = 0 to 15. They keep their value between frames. `kind()` tells you which screen is being painted: `BOOT`, `HOME`, `ALERT`, `LASER`, `SELFTEST`.
Don't count on them at the first frame of a new alert: an alert must be complete from its first frame.

### What Rust you can use

By default the theme is compiled without Rust's library, so that nobody has to install one. That leaves a small, simple language:

- numbers are `i32` (addresses are `u32`), plus `bool` and tuples; write constants as `const NAME: i32 = 5;`
- `if`, `while`, `loop`, `break`, `return`, your own functions, `let mut`
- **not available:** `for`, arrays, `match` on ranges, `static`, strings, `Option`, closures, methods such as `.abs()` (use `abs(x)`, `min`, `max`)
- divide and use `%` only with constants (`x / 3`, not `x / n`)
- number tables go into `theme.py`; read them with `r8(TABLE + i as u32)` or `r16(TABLE + (i as u32) * 2)`

## theme.py

```python
from art import Pen, shrink

BOOT_FRAMES, BOOT_MS = 24, 60       # BOOT_FRAMES x (BOOT_MS + 15) must stay under 2600; the radar starts that much later
FRAME_MS = 60                       # 40 to 200
BAND_COLOURS = {'K': (255, 190, 60)}                    # any of X K KA POP MRCD RT3 RT4
METER_POINTS = [(78 + 12 * i, 52) for i in range(8)]    # a point inside each signal bar, weakest first
METER_OFF = (34, 30, 60)                                # exact colour of an unlit bar at that point

def art(a):
    a.colour('ACCENT', (255, 80, 40))
    ...
```

Every name becomes a constant in `theme.rs`.

| Call | Makes |
| --- | --- |
| `a.colour(name, rgb)`, `a.number(name, n)` | A colour or number |
| `a.text(name, 'HELLO')` | A text: A-Z, 0-9 and `. : - / + % !` |
| `a.image(name, picture)` | Background, 176 wide and up to 60 lines, reduced to 16 colours. A PIL picture or a file name in the theme folder. 88 bytes per line |
| `a.palette(name, colours)` | 16 other colours for a picture. `a.image()` returns the colours it chose, in order, so you can shift them for a red or dimmed version |
| `a.sprites(name, [pictures])` | A set of pictures with transparency that share 15 colours. Each takes width x height / 2 bytes |
| `a.table8(name, numbers)`, `a.table16(name, numbers)` | Number tables: 0 to 255, or 0 to 65535 (also colours, with `art.c565(rgb)`) |

`Pen` draws large shapes on a transparent canvas, for shrinking later. Units are your own: x runs from the centre line (left is negative), y goes up from the bottom edge.

```python
p = Pen(60, 40)                                         # width and height in your units; p.im is the finished picture
p.poly([(-10, 0), (10, 0), (0, 25)], (200, 60, 60))     # a filled shape
p.both([(4, 5), (20, 5), (12, 15)], (90, 90, 90))       # the right half; the left half is mirrored
p.disc(0, 20, 6, (255, 255, 255))                       # a circle: centre and radius
a.sprites('TARGET', [shrink(p.im, w) for w in (8, 12, 17, 23, 30, 38, 47, 56)])
```

`shrink(picture, width)` turns a large drawing or a cut-out photo into a crisp small sprite.
Draw or cut out the target once and shrink it to eight sizes, one for each signal level.

Names already used by the engine can't be used again, for example `HOME`, `ALERT`, `LASER`, `BOOT`, `ROW`, `ARROWS`, `GUNS`, `S_LASER`, `S_SELFTEST`, `S_MPH`, `S_GHZ`, `S_NONE`. You can draw with the `S_` ones.

There is room for about 62 KB of art and code (about 26 KB with `--hw st`). The engine and a typical theme.rs take 13 KB of that.
