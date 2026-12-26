// R7 theme engine. Stock firmware keeps deciding WHAT to show; this only reads its variables and paints.
// A picture is composed one line at a time (there is no room for a full frame) and split over several
// passes of the main loop, so radar work is never held up. Themes live in themes/<name>/theme.rs.
//
// A theme must define:
//   fn theme_boot(t: i32)    start-up frame t (0 .. BOOT_FRAMES-1)
//   fn theme_home(t: i32)    the idle screen         t counts up once per frame
//   fn theme_alert(t: i32)   a radar alert
//   fn theme_laser(t: i32)   a laser alert
//   fn theme_selftest(t: i32)  title of the start-up self test, t = 0 .. 23; its sample alerts use the two above
//   fn theme_row(y: i32)     paint line y (0 .. 59) of the frame prepared by one of the above
//
// Only divide by constants, and don't index arrays: put tables in theme.py and read them with r8/r16/g.

// ---- memory ------------------------------------------------------------------------------------
// Everything called AT_... comes from kit/targets.py, through kit/build.py: the two display processors keep things in different places.
// Our own memory is a part of the stack area that stock never reaches (it uses about 500 of 4096 bytes).
const ST: u32 = AT_ENGINE_RAM; // byte 0: stock drawing is silenced while this is set (see kit/build.py)
const PREV: u32 = ST + 1;
const TEST: u32 = ST + 2; // 1 while the start-up self test runs
// ST + 3 = 1 while the added code passed its check at the last start (see guard() in kit/build.py)
const NEXT: u32 = ST + 4; // next line to paint; 60 = frame finished
const TIME: u32 = ST + 8;
const LAST: u32 = ST + 12;
const KEY: u32 = ST + 16;
const NITEM: u32 = ST + 20;
const KIND: u32 = ST + 24;
const NBOX: u32 = ST + 28;
const NSPR: u32 = ST + 32;
const VAL: u32 = ST + 36; // self test: number for the left-hand box
const SLOTS: u32 = ST + 0x28; // 16 numbers for the theme
const STR: u32 = ST + 0x70; // 32 bytes for building numbers
const ROW: u32 = ST + 0xA0; // 176 pixels, RGB565
const SPRS: u32 = ST + 0x200;
const BOXES: u32 = ST + 0x248;
const ITEMS: u32 = ST + 0x368;
const DEMO: u32 = ST + 0x5A8; // self test: a sample alert, laid out like CUR (16 bytes)
const OWED: u32 = ST + 0x5B8; // self test: 0.1 ms ticks that painting took and no wait has made up for yet (it may be negative)
const HEAD: u32 = ST + 0x5BC; // byte: 1 + the heading while the car last moved, 0 = it hasn't moved yet
const FRESH: u32 = ST + 0x5BD; // 1 while the first frame after a change of the alert is painted
const MAXSPR: i32 = 6;
const MAXBOX: i32 = 24;
const MAXITEM: i32 = 48; // characters and symbols

const BOOT: i32 = 1;
const HOME: i32 = 2;
const ALERT: i32 = 3;
const LASER: i32 = 4;
const SELFTEST: i32 = 5;

const GPS: u32 = AT_GPS;
const CFG: u32 = AT_SETTINGS;
const CUR: u32 = AT_ALERT; // the alert stock is showing: type, level, frequency, direction

#[inline(always)] fn r8(a: u32) -> i32 { unsafe { *(a as *const u8) as i32 } }
#[inline(always)] fn r16(a: u32) -> i32 { unsafe { *(a as *const u16) as i32 } }
#[inline(always)] fn g(a: u32) -> i32 { unsafe { *(a as *const i32) } }
#[inline(always)] fn s(a: u32, v: i32) { unsafe { *(a as *mut i32) = v } }
#[inline(always)] fn w8(a: u32, v: i32) { unsafe { *(a as *mut u8) = v as u8 } }
#[inline(always)] fn w16(a: u32, v: i32) { unsafe { *(a as *mut u16) = v as u16 } }
#[inline(always)] fn now() -> u32 { unsafe { volatile_load(AT_CLOCK as *const u32) } } // 0.1 ms ticks
#[inline(always)] fn cmd(v: i32) { unsafe { volatile_store(AT_LCD_CMD as *mut u8, v as u8) } }
#[inline(always)] fn dat(v: i32) { unsafe { volatile_store(AT_LCD_DATA as *mut u8, v as u8) } }
#[inline(always)] fn min(a: i32, b: i32) -> i32 { if a < b { a } else { b } }
#[inline(always)] fn max(a: i32, b: i32) -> i32 { if a > b { a } else { b } }
#[inline(always)] fn abs(a: i32) -> i32 { if a < 0 { -a } else { a } }
#[inline(always)] fn signed16(v: i32) -> i32 { (v << 16) >> 16 }

/// theme variables, i = 0 .. 15. They keep their value from frame to frame.
fn v(i: i32) -> i32 { g(SLOTS + ((i & 15) as u32) * 4) }
fn set(i: i32, x: i32) { s(SLOTS + ((i & 15) as u32) * 4, x) }
/// which screen this frame is: BOOT, HOME, ALERT, LASER or SELFTEST
fn kind() -> i32 { g(KIND) }

// ---- what stock knows (read only) ----------------------------------------------------------------
/// true while the start-up self test shows sample alerts: all functions below then give the sample's values
fn testing() -> bool { r8(TEST) == 1 }
#[inline(always)] fn cur() -> u32 { if testing() { DEMO } else { CUR } }
/// 0 X, 1 K, 2 Ka, 3 POP, 5 MRCD, 6 RT3, 7 RT4 (photo radar)
fn band() -> i32 { r8(cur()) - 5 }
/// signal strength 1 .. 8. Stock also keeps one bar lit while a lost signal fades out.
fn level() -> i32 { max(1, min(r8(cur() + 4), 8)) }
/// 1 ahead, 2 behind, 3 beside
fn direction() -> i32 { r8(cur() + 12) }
fn freq_mhz() -> i32 { min(g(cur() + 8), 99999) }
/// is a status such as "muted" active? Then show status_text().
fn muted() -> bool { r8(AT_STATUS) > 1 }
fn status_text() -> u32 { g(S_STATUS + (min(r8(AT_STATUS), 9) as u32) * 4) as u32 }
/// laser gun name, or empty when unknown or switched off by the owner. In the self test: "SELF TEST"
fn gun_text() -> u32 {
    if testing() { return S_SELFTEST; }
    let id = r8(AT_GUN);
    if r8(CFG + 0xa) != 1 && id < 21 { GUNS + (id as u32) * 12 } else { S_NONE }
}
/// other signals received at the same time, i = 0 .. 2: (band 0-2 or -1 for none, direction 1-3)
fn other(i: i32) -> (i32, i32) {
    if testing() { return (-1, 0); }
    let q = AT_OTHERS + (i as u32) * 8;
    let b = r8(q);
    let t = r8(CUR);
    let same = (b == t - 4 || t >= 8) && abs(r16(q + 4) - g(CUR + 8)) <= 20;
    if b >= 1 && b <= 3 && r8(q + 1) > 0 && !same { (b - 1, r8(q + 2)) } else { (-1, 0) }
}
fn gps_fix() -> bool { r8(GPS) == 1 }
/// 0 .. 7 = N, NE .. NW, or -1: no fix, or the car hasn't moved yet. While it stands still this is the last heading.
fn heading() -> i32 { if gps_fix() { r8(HEAD) - 1 } else { -1 } }
/// The detector has no compass sensor: the heading is the way the GPS position moves, so in a parked car it is noise.
/// Take it when the car moves by stock's own measure (ui_nu 0xf906): more than 6 mph or 9 km/h on the display, which is 1 above the real speed.
fn note_heading() {
    let h = r8(GPS + 3);
    if gps_fix() && h < 8 && r8(GPS + 4) >= (if r8(CFG + 0xc0) == 1 { 7 } else { 10 }) { w8(HEAD, h + 1); }
}
fn heading_text(h: i32) -> u32 { S_COMPASS + (h as u32) * 3 }
/// 0 highway, 1 city, 2 advanced
fn mode() -> i32 { if r8(CFG + 0xc9) == 0 { 2 } else if r8(AT_CITY) == 0 && r8(CFG + 0xc9) == 1 { 1 } else { 0 } }
fn mode_text() -> u32 { S_MODE + (mode() as u32) * 5 }
/// the owner chose "Scan" as main display: show some movement
fn wants_scan() -> bool { r8(CFG + 0xd1) == 1 }
/// flips each time the radar finishes a sweep: a real "I'm working" sign
fn heartbeat() -> i32 { r8(AT_SWEEP) & 1 }
fn band_colour(b: i32) -> i32 { r16(BAND_C + (b as u32) * 2) }
fn band_text(b: i32) -> u32 { S_BANDS + (b as u32) * 5 }
fn direction_text(d: i32) -> u32 { S_DIR + ((d - 1) as u32) * 6 }

/// kind of value the owner chose for the left-hand box: 0 none, 1 number, 2 compass
fn box_kind() -> i32 { let k = r8(AT_LEFT_BOX); if k == 5 || k == 8 { 2 } else if k >= 2 && k <= 7 { 1 } else { 0 } }
/// that value and its unit, as text
fn box_text() -> (u32, u32) {
    let k = r8(AT_LEFT_BOX);
    if testing() {
        if k == 5 { return (heading_text(g(VAL) & 7), S_NONE); }
        return (num(g(VAL), if k == 4 { 1 } else { 0 }), if k == 4 { S_V } else if k == 6 { S_MPH } else { S_FT });
    }
    let fix = gps_fix();
    if k == 4 { return (num(r8(AT_BATTERY), 1), S_V); }
    if k == 6 || k == 7 { return (if fix { num(r8(GPS + 4), 0) } else { S_DASH }, if k == 6 { S_MPH } else { S_KMH }); }
    if k == 2 || k == 3 {
        let mut a = S_DASH;
        if fix {
            a = num(r16(GPS + 6), 0);
            if r8(GPS + 8) == 1 { a -= 1; w8(a, 45); }
        }
        return (a, if k == 2 { S_FT } else { S_M });
    }
    if k == 5 || k == 8 { return (if heading() >= 0 { heading_text(heading()) } else { S_DASH }, S_NONE); }
    (S_NONE, S_NONE)
}
/// "9:41 AM", or empty without a GPS fix
fn clock_text() -> u32 {
    let h = r8(GPS + 1);
    if !gps_fix() || h > 23 { return S_NONE; }
    let m = r8(GPS + 2);
    w8(STR + 31, 0);
    w8(STR + 30, 77);
    w8(STR + 29, if h < 12 { 65 } else { 80 });
    w8(STR + 28, 32);
    w8(STR + 27, 48 + m % 10);
    w8(STR + 26, 48 + m / 10 % 10);
    w8(STR + 25, 58);
    let h = if h % 12 == 0 { 12 } else { h % 12 };
    w8(STR + 24, 48 + h % 10);
    if h > 9 { w8(STR + 23, 49); return STR + 23; }
    STR + 24
}
/// a number as text with `dec` decimals. The text is overwritten by the next num() call.
fn num(x: i32, dec: i32) -> u32 {
    let mut a = STR + 15;
    let mut x = max(x, 0);
    let mut n = 0;
    w8(a, 0);
    while x > 0 || n <= dec {
        if n == dec && dec > 0 { a -= 1; w8(a, 46); }
        a -= 1;
        w8(a, 48 + x % 10);
        x /= 10;
        n += 1;
        if n > 7 { break; }
    }
    a
}

// ---- pixels: for use in theme_row() ----------------------------------------------------------------
/// a*(1-k/32) + b*(k/32); colours are RGB565
#[inline(always)]
fn mix(a: i32, b: i32, k: i32) -> i32 {
    let rb = ((a & 0xF81F) * (32 - k) + (b & 0xF81F) * k) >> 5;
    let gr = ((a & 0x07E0) * (32 - k) + (b & 0x07E0) * k) >> 5;
    (rb & 0xF81F) | (gr & 0x07E0)
}
#[inline(always)] fn px(x: i32, c: i32) { if (x as u32) < 176 { w16(ROW + (x as u32) * 2, c) } }
/// blend colour c over the pixel, k = 0 .. 32
#[inline(always)] fn pxm(x: i32, c: i32, k: i32) { if (x as u32) < 176 { let a = ROW + (x as u32) * 2; w16(a, mix(r16(a), c, k)) } }
fn fill(x0: i32, x1: i32, c: i32) {
    let mut a = ROW + (max(x0, 0) as u32) * 2;
    let e = ROW + (max(0, min(x1, 176)) as u32) * 2;
    while a < e { w16(a, c); a += 2; }
}
fn fillm(x0: i32, x1: i32, c: i32, k: i32) { let mut x = max(x0, 0); while x < min(x1, 176) { pxm(x, c, k); x += 1; } }
/// line y of a picture made with art.image(), in its own colours or with another palette
fn image_row(img: u32, y: i32) { image_row_pal(img, img, y) }
fn image_row_pal(img: u32, pal: u32, y: i32) {
    let mut a = img + 32 + (y * 88) as u32;
    let mut p = ROW;
    while p < ROW + 352 {
        let b = r8(a) as u32;
        w16(p, r16(pal + (b >> 4) * 2));
        w16(p + 2, r16(pal + (b & 15) * 2));
        a += 1;
        p += 4;
    }
}
/// darken from x to the right edge, fading in over 16 pixels; k = 0 .. 32
fn shade_right(x: i32, k: i32) { let mut i = x; while i < 176 { pxm(i, 0, (k * min(i - x, 16)) >> 4); i += 1; } }

// ---- things a frame is made of: call these from theme_boot/home/alert/laser ---------------------------
/// sprite `i` of a set, centred on cx, standing on line `base`
fn sprite(set: u32, i: i32, cx: i32, base: i32) { sprite_lit(set, i, cx, base, 32) }
/// the same, with brightness 0 .. 32
fn sprite_lit(set: u32, i: i32, cx: i32, base: i32, light: i32) {
    let n = g(NSPR);
    if n >= MAXSPR { return; }
    let e = set + (i as u32) * 12;
    let q = SPRS + (n as u32) * 12;
    s(q, e as i32);
    w16(q + 4, cx - r8(e + 8) / 2);
    w16(q + 6, base - r8(e + 9));
    s(q + 8, light);
    s(NSPR, n + 1);
}
fn sprite_w(set: u32, i: i32) -> i32 { r8(set + (i as u32) * 12 + 8) }
fn sprite_h(set: u32, i: i32) -> i32 { r8(set + (i as u32) * 12 + 9) }

/// filled box; slant leans it to the right (0 = upright, 8 = 45 degrees), k = opacity 0 .. 32
fn boxed(x: i32, y: i32, w: i32, h: i32, c: i32, slant: i32, k: i32) {
    let n = g(NBOX);
    if n >= MAXBOX || w <= 0 || h <= 0 { return; }
    let q = BOXES + (n as u32) * 12;
    w16(q, x);
    w16(q + 2, y);
    w8(q + 4, w);
    w8(q + 5, h);
    w8(q + 6, slant);
    w8(q + 7, k);
    s(q + 8, c);
    s(NBOX, n + 1);
}
/// four corner marks around a point (8 boxes)
fn brackets(cx: i32, cy: i32, hw: i32, hh: i32, n: i32, c: i32) {
    boxed(cx - hw, cy - hh, n, 1, c, 0, 32);
    boxed(cx + hw - n + 1, cy - hh, n, 1, c, 0, 32);
    boxed(cx - hw, cy + hh, n, 1, c, 0, 32);
    boxed(cx + hw - n + 1, cy + hh, n, 1, c, 0, 32);
    boxed(cx - hw, cy - hh, 1, n, c, 0, 32);
    boxed(cx + hw, cy - hh, 1, n, c, 0, 32);
    boxed(cx - hw, cy + hh - n + 1, 1, n, c, 0, 32);
    boxed(cx + hw, cy + hh - n + 1, 1, n, c, 0, 32);
}
/// text in a filled label, centred on cx, 9 lines high
fn tab(a: u32, cx: i32, y: i32, c: i32, back: i32) {
    let w = text_w(1, a);
    boxed(cx - (w + 7) / 2, y, w + 6, 9, back, 3, 32);
    text(1, a, cx - (w + 7) / 2 + 4, y + 1, c, false);
}

// characters: 0 small 5x7, 1 stock 16x16 digits, 2 stock 8x13 doubled, 3 stock 32x20 band label, 4 arrow,
//             5 small triangle, 6/7 stock 48x13 label (left/right part), 8 small x3, 9 stock 16x24 bold, 10 small x2
#[inline(always)] fn rows(f: i32) -> i32 { r8(FMT_ROWS + f as u32) }
fn spread(b: i32, k: i32) -> u32 { let mut o = 0u32; let mut i = 0; while i < 5 { if b & (16 >> i) != 0 { o |= (if k == 3 { 0xE0000000u32 } else { 0xC0000000u32 }) >> ((i * k) as u32); } i += 1; } o }
fn bits(f: i32, a: u32, r: i32) -> u32 {
    if r < 0 || r >= rows(f) { return 0; }
    let u = r as u32;
    if f == 0 { return (r8(a + u) as u32) << 27; }
    if f == 8 { return spread(r8(a + u / 3), 3); }
    if f == 10 { return spread(r8(a + u / 2), 2); }
    if f == 1 { return ((r8(a + u * 2) << 24) | (r8(a + u * 2 + 1) << 16)) as u32; }
    if f == 2 {
        let mut b = r8(a + u / 2) as u32;
        b = (b | b << 4) & 0x0F0F;
        b = (b | b << 2) & 0x3333;
        b = (b | b << 1) & 0x5555;
        return (b | b << 1) << 16;
    }
    if f == 3 || f == 6 {
        let q = a + u * (if f == 3 { 4 } else { 6 });
        return ((r8(q) << 24) | (r8(q + 1) << 16) | (r8(q + 2) << 8) | r8(q + 3)) as u32;
    }
    if f == 4 { return g(a + u * 4) as u32; }
    if f == 5 { return (r8(a + u) as u32) << 24; }
    if f == 7 { return ((r8(a + u * 6 + 4) << 24) | (r8(a + u * 6 + 5) << 16)) as u32; }
    let b = ((r8(a + u * 2) << 24) | (r8(a + u * 2 + 1) << 16)) as u32;
    b | b >> 1
}
fn item(f: i32, a: u32, x: i32, y: i32, c: i32, outline: bool) {
    let n = g(NITEM);
    if n >= MAXITEM { return; }
    let q = ITEMS + (n as u32) * 12;
    s(q, a as i32);
    w16(q + 4, x);
    w8(q + 6, y);
    w8(q + 7, f | if outline { 128 } else { 0 });
    s(q + 8, c);
    s(NITEM, n + 1);
}
/// the kit's own letters (A-Z, 0-9 and . : - / + % !) at size 1, 2 or 3 (7, 14 or 21 lines). Returns the x after the text.
fn text(size: i32, a: u32, x: i32, y: i32, c: i32, outline: bool) -> i32 {
    let mut a = a;
    let mut x = x;
    let f = if size == 1 { 0 } else if size == 2 { 10 } else { 8 };
    loop {
        let ch = r8(a);
        if ch == 0 { return x; }
        if ch != 32 { item(f, FONT5 + ((ch - 32) as u32) * 7, x, y, c, outline); }
        x += adv(ch) * size;
        a += 1;
    }
}
fn adv(ch: i32) -> i32 { if ch == 32 || ch == 46 || ch == 58 { 4 } else { 6 } }
fn text_w(size: i32, a: u32) -> i32 { let mut a = a; let mut w = 0; while r8(a) != 0 { w += adv(r8(a)); a += 1; } w * size - size }
fn text_mid(size: i32, a: u32, cx: i32, y: i32, c: i32, outline: bool) { text(size, a, cx - text_w(size, a) / 2, y, c, outline); }
fn text_right(size: i32, a: u32, x: i32, y: i32, c: i32, outline: bool) { text(size, a, x - text_w(size, a), y, c, outline); }
/// letters already in the owner's firmware. font: 1 = 16-line digits (0-9 . -), 2 = 26-line (digits), 9 = 24-line (all letters)
fn stock_text(font: i32, a: u32, x: i32, y: i32, c: i32) -> i32 {
    let mut a = a;
    let mut x = x;
    loop {
        let ch = r8(a);
        if ch == 0 { return x; }
        let k = if font == 2 { 2 } else { 1 };
        let q = if font == 1 { AT_FONT1 + ((ch - 0x2d) as u32) * 33 } else if font == 2 { AT_FONT2 + ((ch - 0x28) as u32) * 14 } else { AT_FONT9 + ((ch - 0x20) as u32) * 49 };
        item(font, q + 1, x, y, c, true);
        x += if ch == 46 { 6 * k } else { (r8(q) + 1) * k + (if font == 9 { 1 } else { 0 }) };
        a += 1;
    }
}
/// stock's own band label, 32x20
fn stock_band(x: i32, y: i32, c: i32) { item(3, g(LABELS + (band() as u32) * 4) as u32, x, y, c, true); }
/// photo radar has no frequency; stock shows this 48x13 label instead
fn photo_label(x: i32, y: i32, c: i32) { item(6, AT_PHOTO_LABEL, x, y, c, true); item(7, AT_PHOTO_LABEL, x + 32, y, c, true); }
fn has_freq() -> bool { r8(cur()) < 11 }
/// 17x15 arrow, d = 1 ahead (up), 2 behind (down), 3 beside
fn arrow(d: i32, x: i32, y: i32, c: i32) { if d >= 1 && d <= 3 { item(4, ARROWS + ((d - 1) as u32) * 60, x, y, c, true); } }
/// the same in 5x3
fn small_arrow(d: i32, x: i32, y: i32, c: i32) { if d >= 1 && d <= 3 { item(5, TRIS + ((d - 1) as u32) * 3, x, y, c, false); } }

// ---- painting those things: call from theme_row(), in the order they should stack ------------------------
fn sprites_row(y: i32) {
    let mut q = SPRS;
    let end = SPRS + (g(NSPR) as u32) * 12;
    while q < end {
        let e = g(q) as u32;
        let r = y - signed16(r16(q + 6));
        let w = r8(e + 8);
        if r >= 0 && r < r8(e + 9) {
            let mut a = g(e) as u32 + (r * ((w + 1) >> 1)) as u32;
            let pal = g(e + 4) as u32;
            let x0 = signed16(r16(q + 4));
            let k = g(q + 8);
            let mut i = 0;
            while i < w {
                let b = r8(a);
                let n = if i & 1 == 0 { b >> 4 } else { a += 1; b & 15 };
                if n != 0 { let c = r16(pal + (n as u32) * 2); px(x0 + i, if k < 32 { mix(0, c, k) } else { c }); }
                i += 1;
            }
        }
        q += 12;
    }
}
fn boxes_row(y: i32) {
    let mut q = BOXES;
    let end = BOXES + (g(NBOX) as u32) * 12;
    while q < end {
        let h = r8(q + 5);
        let j = y - signed16(r16(q + 2));
        if j >= 0 && j < h {
            let x = signed16(r16(q)) + (((h - 1 - j) * r8(q + 6)) >> 3);
            if r8(q + 7) >= 32 { fill(x, x + r8(q + 4), g(q + 8)); } else { fillm(x, x + r8(q + 4), g(q + 8), r8(q + 7)); }
        }
        q += 12;
    }
}
fn stamp(mut m: u32, x: i32, c: i32) {
    while m != 0 {
        let i = ctlz(m);
        px(x + i as i32, c);
        m &= !(0x80000000u32 >> i);
    }
}
fn items_row(y: i32) {
    let mut q = ITEMS;
    let end = ITEMS + (g(NITEM) as u32) * 12;
    while q < end {
        let f = r8(q + 7) & 127;
        let r = y - r8(q + 6);
        if r >= -1 && r <= rows(f) {
            let a = g(q) as u32;
            let x = signed16(r16(q + 4));
            let m = bits(f, a, r);
            if r8(q + 7) > 127 {
                stamp(((m >> 1) << 1 | m >> 2 | (bits(f, a, r - 1) | bits(f, a, r + 1)) >> 1) & !(m >> 1) | m, x - 1, 0);
            }
            stamp(m, x, g(q + 8));
        }
        q += 12;
    }
}

// ---- called by the hooks (kit/build.py). Themes don't need to touch anything below. -----------------------
fn begin(k: i32) { s(KIND, k); s(NITEM, 0); s(NBOX, 0); s(NSPR, 0); }
fn paint(y0: i32, y1: i32) {
    let mut y = y0;
    while y < y1 {
        theme_row(y);
        cmd(0x15); dat(0); dat(0xAF);
        cmd(0x75); dat(y); dat(0x3B);
        cmd(0x5C);
        let mut a = ROW;
        while a < ROW + 352 { let c = r16(a); dat(c >> 8); dat(c); a += 2; }
        y += 1;
    }
}
/// At every start, right after the check of the added code: memory holds anything after power-on, and old values after a restart
#[no_mangle]
pub extern "C" fn start_up() {
    w8(PREV, 0);
    w8(TEST, 0);
    let mut a = NEXT;
    while a < ST + 0x5C0 { s(a, 0); a += 4; }
    s(NEXT, 60);
}
#[no_mangle]
pub extern "C" fn boot_frame(t: i32) {
    if t == 0 { w8(TEST, 0); w8(FRESH, 0); w8(HEAD, 0); s(NEXT, 60); s(KEY, 0); let mut i = 0; while i < 16 { set(i, 0); i += 1; } }
    s(TIME, t);
    begin(BOOT);
    theme_boot(t);
    paint(0, 60);
}
/// Around stock's self test: silence its drawing (1), or give the panel back (0)
#[no_mangle]
pub extern "C" fn test_switch(on: i32) {
    w8(TEST, on);
    w8(ST, on);
    s(OWED, 0);
    s(TIME, 0);
}
/// In place of each wait inside the self test: paint a picture, return how much of the wait is left (ms).
/// step 0 = title, 1-4 = X, K, Ka, laser; sub 0-2 = the three strengths; val = number for the left-hand box
#[no_mangle]
pub extern "C" fn test_wait(ms: i32, step: i32, sub: i32, val: i32) -> i32 {
    let t0 = now();
    let t = g(TIME);
    s(VAL, val);
    w8(DEMO, if step == 4 { 4 } else { 4 + step });
    w8(DEMO + 4, if sub == 0 { 1 } else if sub == 1 { 3 } else { 8 });
    s(DEMO + 8, if step == 1 { 10520 } else if step == 2 { 24150 } else { 34700 });
    w8(DEMO + 12, step);
    if step == 0 { begin(SELFTEST); theme_selftest(t); }
    else if step == 4 { begin(LASER); theme_laser(t); }
    else { begin(ALERT); theme_alert(t); }
    paint(0, 60);
    s(TIME, t + 1);
    let owed = g(OWED) + (now() - t0) as i32 - TEST_DRAW;
    let left = max(1, ms - owed / 10);
    s(OWED, owed - (ms - left) * 10);
    left
}
/// Before stock's display update: 0 = let stock draw (popups, camera alerts, dark mode), 1 = alert, 2 = home
#[no_mangle]
pub extern "C" fn classify() -> i32 {
    let mut m = 2;
    if r8(AT_POPUP1) != 0 || r8(AT_POPUP2) != 0 { m = 0; }
    else if r16(AT_BANDS) != 0 { m = 1; }
    else if r8(GPS + 9) != 0x7F { m = 0; }
    else {
        let d = r8(AT_DARK);
        if d == 1 || (d == 5 && r8(AT_DARK2) == 1) { m = 0; }
    }
    if m == 0 && r8(PREV) != 0 { w8(AT_REDRAW, 1); } // our picture is on the panel: make stock repaint everything
    w8(PREV, m);
    if m == 0 { s(NEXT, 60); s(KEY, 0); }
    m
}
/// After stock's display update (which was silenced): paint the next part of our picture
#[no_mangle]
pub extern "C" fn render(m: i32) {
    note_heading();
    if m == 0 { return; }
    let mut key = m << 28;
    if m == 1 {
        let typ = r8(CUR);
        if r8(AT_SCREEN) != 2 || typ < 4 || typ > 12 || typ == 9 { return; } // stock hasn't started on this alert yet
        key ^= typ << 24 ^ r8(CUR + 4) << 20 ^ r8(CUR + 12) << 18 ^ g(CUR + 8) ^ r8(AT_STATUS) << 13;
    }
    let now = now();
    let busy = g(NEXT) < 60;
    // A change starts a new frame at once, except while the frame for the change before it is painted: that one is finished first,
    // or changes in quick succession would only ever repaint the top. So old and new are never mixed for longer than one short frame.
    if (key != g(KEY) && !(busy && r8(FRESH) == 1)) || (!busy && now - g(LAST) as u32 >= FRAME_TICKS) {
        w8(FRESH, (m == 1 && key != g(KEY)) as i32);
        s(KEY, key);
        s(LAST, now as i32);
        let t = (g(TIME) + 1) & 0xFFFF;
        s(TIME, t);
        s(NEXT, 0);
        if m == 2 { begin(HOME); theme_home(t); }
        else if r8(CUR) == 4 { begin(LASER); theme_laser(t); }
        else { begin(ALERT); theme_alert(t); }
    }
    let y = g(NEXT);
    let n = if r8(FRESH) == 1 { FIRST_SLICE } else { SLICE };
    if y < 60 { let e = min(60, y + n); paint(y, e); s(NEXT, e); }
}
