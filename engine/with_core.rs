// Used instead of mini.rs when Rust's own library for this chip is installed.
use core::ptr::{read_volatile, write_volatile};
unsafe fn volatile_store<T>(dst: *mut T, val: T) { unsafe { write_volatile(dst, val) } }
unsafe fn volatile_load<T>(src: *const T) -> T { unsafe { read_volatile(src) } }
fn ctlz(x: u32) -> u32 { x.leading_zeros() }
#[panic_handler]
fn panic(_: &core::panic::PanicInfo) -> ! { loop {} }
