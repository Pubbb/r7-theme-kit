// NIGHT GRID, the example theme. Functions such as text() and level() are in engine/engine.rs.

// theme variables (they survive between frames)
const VX: i32 = 0; // where the road vanishes
const HOT: i32 = 1; // 1 = red sky
const MOVE: i32 = 2; // how far the grid has rolled
const PANEL: i32 = 3; // darken from this x to the right (176 = nowhere)

fn scene(vanish: i32, hot: bool, speed: i32, panel: i32) {
    set(VX, vanish);
    set(HOT, if hot { 1 } else { 0 });
    set(MOVE, v(MOVE) + speed);
    set(PANEL, panel);
}

fn theme_boot(t: i32) {
    scene(88, false, 6, 176);
    // the target flies in, then the title appears
    if t < 16 {
        sprite(TARGET, min(t / 2, 7), 88, 26 + t);
    } else {
        text_mid(2, S_TITLE, 88, 14, WHITE, true);
        boxed(88 - (t - 15) * 7, 32, (t - 15) * 14, 2, CYAN, 0, 32);
        if t > 19 { text_mid(1, S_READY, 88, 40, AMBER, true); }
    }
}

fn theme_selftest(t: i32) {
    // the title of the start-up self test; t runs from 0 to 23
    scene(88, false, 6, 176);
    text_mid(2, S_SELFTEST, 88, 12, WHITE, true);
    boxed(38, 40, 100, 5, OFF, 0, 32);
    boxed(38, 40, min(100, t * 5), 5, CYAN, 0, 32);
}

fn theme_home(t: i32) {
    scene(88, false, if wants_scan() { 5 } else { 1 }, 176);
    // top line: clock, compass, driving mode
    text(1, clock_text(), 3, 2, WHITE, true);
    if gps_fix() && heading() >= 0 { text_mid(1, heading_text(heading()), 88, 2, WHITE, true); }
    text_right(1, mode_text(), 173, 2, CYAN, true);
    // the value the owner chose (speed, altitude, voltage or compass)
    if box_kind() > 0 {
        let (value, unit) = box_text();
        text_mid(3, value, 88, 21, WHITE, true);
        text_mid(1, unit, 88, 46, AMBER, true);
    }
    if muted() { tab(status_text(), 146, 13, BLACK, MUTE); }
    // blinks with every finished radar sweep, so you can see the radar is alive
    boxed(3, 54, 4, 4, if heartbeat() == 1 { CYAN } else { GRID }, 0, 32);
    if wants_scan() {
        let p = t * 3 % 200;
        boxed(12 + p, 55, 14, 2, CYAN, 0, 20);
    }
}

fn theme_alert(t: i32) {
    let n = level();
    let quiet = muted();
    scene(36, n >= 6 && !quiet, 3 + n, 66);
    let c = if quiet { MUTE } else { band_colour(band()) };
    // the target: closer = stronger
    let base = 34 + n * 2;
    sprite(TARGET, n - 1, 36, base);
    let hh = sprite_h(TARGET, n - 1) / 2;
    if n < 6 || t % 4 < 3 { brackets(36, base - hh, min(sprite_w(TARGET, n - 1) / 2 + 4, 33), min(hh + 4, 24), if n < 4 { 4 } else { 7 }, if quiet { MUTE } else { WHITE }); }
    // band, direction
    text(2, band_text(band()), 74, 3, c, true);
    arrow(direction(), 124, 2, c);
    text_right(1, direction_text(direction()), 174, 3, WHITE, true);
    // frequency (photo radar has none)
    if has_freq() {
        let x = text(2, num(freq_mhz(), 3), 74, 25, WHITE, true);
        text(1, S_GHZ, x + 2, 32, DIM, false);
    } else {
        text(2, S_PHOTO, 74, 25, WHITE, true);
    }
    if muted() { tab(status_text(), 36, 1, BLACK, MUTE); }
    if testing() { tab(S_SELFTEST, 36, 1, BLACK, AMBER); } // sample alerts of the self test
    // up to three other signals: band letter and arrow
    let mut i = 0;
    let mut x = 145;
    while i < 3 {
        let (b, d) = other(i);
        if b >= 0 {
            let e = text(1, band_text(b), x, 14, band_colour(b), false);
            small_arrow(d, x, 22, WHITE);
            x = e + 2;
        }
        i += 1;
    }
    // signal strength
    i = 0;
    while i < 8 {
        boxed(74 + i * 12, 48, 9, 9, if i < n { if quiet { MUTE } else { r16(METER_C + (i as u32) * 2) } } else { OFF }, 0, 32);
        i += 1;
    }
}

fn theme_laser(t: i32) {
    let quiet = muted();                         // no flashing and no red once it is muted
    let on = t % 4 < 2 && !quiet;
    scene(88, !quiet, 14, 176);
    boxed(0, 0, 176, 60, if on { RED } else { BLACK }, 0, 12);
    boxed(20, 14, 136, 32, BLACK, 0, 24);
    text_mid(3, S_LASER, 88, 17, if quiet { MUTE } else if on { WHITE } else { AMBER }, true);
    let gun = gun_text();
    text_mid(1, if r8(gun) != 0 { gun } else { S_WARN }, 88, 49, WHITE, true);
    if quiet { tab(status_text(), 88, 2, BLACK, MUTE); }
}

fn theme_row(y: i32) {
    let hot = v(HOT) == 1;
    // background
    let d = y - HORIZON;
    if d < 0 {
        image_row(if hot { SKY_HOT } else { SKY }, y);
    } else {
        // the grid: lines towards the vanishing point, and cross lines that roll towards you
        let c = if hot { GRID_HOT } else { GRID };
        fill(0, 176, GROUND);
        let z = r8(DEPTH + d as u32);
        let cross = (z + v(MOVE)) % 40 < 3 + z / 24;
        if d == 0 || cross { fillm(0, 176, c, 10 + d / 2); }
        let mut i = -9;
        while i <= 9 {
            pxm(v(VX) + ((i * (d + 3) * 9) >> 3), c, 26);
            i += 1;
        }
    }
    if v(PANEL) < 176 { shade_right(v(PANEL), 24); }
    // then everything the frame is made of
    sprites_row(y);
    boxes_row(y);
    items_row(y);
}
