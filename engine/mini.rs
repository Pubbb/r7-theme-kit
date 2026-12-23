// The few language pieces the compiler needs, so that Rust's library for this chip doesn't have to be
// installed. They change between Rust versions: this file is for the version named in kit/build.py.
#[lang = "pointee_sized"]
pub trait PointeeSized {}
#[lang = "meta_sized"]
pub trait MetaSized: PointeeSized {}
#[lang = "sized"]
pub trait Sized: MetaSized {}
#[lang = "copy"]
pub trait Copy {}
#[lang = "legacy_receiver"]
pub trait LegacyReceiver {}
impl<T: PointeeSized> LegacyReceiver for &T {}
impl<T: PointeeSized> LegacyReceiver for &mut T {}
impl<T: PointeeSized> Copy for *mut T {}
impl<T: PointeeSized> Copy for *const T {}
macro_rules! copy { ($($t:ty)*) => { $(impl Copy for $t {})* } }
copy!(i32 u32 u16 u8 bool);
macro_rules! binop {
    ($lang:literal $tr:ident $f:ident $op:tt $($t:ty)*) => {
        #[lang = $lang]
        pub trait $tr<R = Self> { type Output; fn $f(self, r: R) -> Self::Output; }
        $(impl $tr for $t { type Output = $t; #[inline(always)] fn $f(self, r: $t) -> $t { self $op r } })*
    };
}
binop!("add" Add add + i32 u32);
binop!("sub" Sub sub - i32 u32);
binop!("mul" Mul mul * i32 u32);
binop!("div" Div div / i32 u32);
binop!("rem" Rem rem % i32 u32);
binop!("shl" Shl shl << i32 u32);
binop!("shr" Shr shr >> i32 u32);
binop!("bitand" BitAnd bitand & i32 u32 bool);
binop!("bitor" BitOr bitor | i32 u32 bool);
binop!("bitxor" BitXor bitxor ^ i32 u32 bool);
macro_rules! assign {
    ($lang:literal $tr:ident $f:ident $op:tt) => {
        #[lang = $lang]
        pub trait $tr<R = Self> { fn $f(&mut self, r: R); }
        impl $tr for i32 { #[inline(always)] fn $f(&mut self, r: i32) { *self $op r } }
        impl $tr for u32 { #[inline(always)] fn $f(&mut self, r: u32) { *self $op r } }
    };
}
assign!("add_assign" AddAssign add_assign +=);
assign!("mul_assign" MulAssign mul_assign *=);
assign!("rem_assign" RemAssign rem_assign %=);
assign!("shl_assign" ShlAssign shl_assign <<=);
assign!("shr_assign" ShrAssign shr_assign >>=);
assign!("div_assign" DivAssign div_assign /=);
assign!("sub_assign" SubAssign sub_assign -=);
assign!("bitor_assign" BitOrAssign bitor_assign |=);
assign!("bitand_assign" BitAndAssign bitand_assign &=);
assign!("bitxor_assign" BitXorAssign bitxor_assign ^=);
#[lang = "neg"]
pub trait Neg { type Output; fn neg(self) -> Self::Output; }
impl Neg for i32 { type Output = i32; #[inline(always)] fn neg(self) -> i32 { -self } }
#[lang = "not"]
pub trait Not { type Output; fn not(self) -> Self::Output; }
impl Not for bool { type Output = bool; #[inline(always)] fn not(self) -> bool { !self } }
impl Not for i32 { type Output = i32; #[inline(always)] fn not(self) -> i32 { !self } }
impl Not for u32 { type Output = u32; #[inline(always)] fn not(self) -> u32 { !self } }
#[lang = "eq"]
pub trait PartialEq<R: PointeeSized = Self>: PointeeSized { fn eq(&self, o: &R) -> bool; fn ne(&self, o: &R) -> bool; }
#[lang = "partial_ord"]
pub trait PartialOrd<R: PointeeSized = Self>: PartialEq<R> + PointeeSized {
    fn lt(&self, o: &R) -> bool; fn le(&self, o: &R) -> bool; fn gt(&self, o: &R) -> bool; fn ge(&self, o: &R) -> bool;
}
macro_rules! cmp { ($($t:ty)*) => { $(
    impl PartialEq for $t { #[inline(always)] fn eq(&self, o: &$t) -> bool { *self == *o } #[inline(always)] fn ne(&self, o: &$t) -> bool { *self != *o } }
    impl PartialOrd for $t {
        #[inline(always)] fn lt(&self, o: &$t) -> bool { *self < *o } #[inline(always)] fn le(&self, o: &$t) -> bool { *self <= *o }
        #[inline(always)] fn gt(&self, o: &$t) -> bool { *self > *o } #[inline(always)] fn ge(&self, o: &$t) -> bool { *self >= *o }
    } )* } }
cmp!(i32 u32);
impl PartialEq for bool { #[inline(always)] fn eq(&self, o: &bool) -> bool { *self == *o } #[inline(always)] fn ne(&self, o: &bool) -> bool { *self != *o } }
#[rustc_intrinsic]
pub unsafe fn volatile_store<T>(dst: *mut T, val: T);
#[rustc_intrinsic]
pub unsafe fn volatile_load<T>(src: *const T) -> T;
#[rustc_intrinsic]
pub const fn ctlz<T: Copy>(x: T) -> u32;
