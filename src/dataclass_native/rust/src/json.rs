//! The generated structs as serde has them, by which they are written as JSON and read from it: as JSON_FORMAT.md
//! has it, which Python and C++ write and read. The generated code implements `Form` for each struct, enum and
//! union, and serde's `Serialize` and `Deserialize` by it: so they are also what any other format of serde's is of,
//! which says what kind of value is next, as JSON does.

use crate::{
    date_of, days_of, Array, Bytes, Date, DateTime, Decimal, Indirect, Mutable, MutableArray, NaiveDateTime, Ordered, SharedMutable,
    TimeDelta, TimeOfDay, Uuid,
};
pub use serde;
use serde::de::{self, DeserializeSeed, Deserializer, IgnoredAny, MapAccess, SeqAccess, Unexpected, Visitor};
use serde::ser::{self, SerializeMap, SerializeSeq, SerializeTuple, Serializer};
use serde::{Deserialize, Serialize};
use std::cell::Cell;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt;
use std::io;
use std::marker::PhantomData;
use std::sync::Arc;

/// A type which is written and read as JSON_FORMAT.md has it: which is not always as serde itself would, as with a
/// float which is not finite. Of a field, and of what is within one
pub trait Form: Sized {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error>;

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error>;

    /// As de, of the key of an object: which is always a string, so a number is read from its text
    fn de_key<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Self::de(deserializer)
    }
}

/// A value as JSON
pub fn to_json<T: Form>(value: &T) -> Result<Vec<u8>, serde_json::Error> {
    let mut out = Vec::new();
    value.ser(&mut serde_json::Serializer::with_formatter(&mut out, AsPython))?;
    Ok(out)
}

/// The value which JSON is of
pub fn from_json<T: Form>(data: &[u8]) -> Result<T, serde_json::Error> {
    // All of it, as what is ignored is not otherwise found not to be text
    let text = std::str::from_utf8(data).map_err(|error| serde_json::Error::io(io::Error::other(error)))?;
    let mut deserializer = serde_json::Deserializer::from_str(text);
    let value = T::de(&mut deserializer)?;
    deserializer.end()?;
    Ok(value)
}

/// Writes a float as Python does, which is also in the fewest digits which read back as it: `1e-05`, not `1e-5`
struct AsPython;

impl serde_json::ser::Formatter for AsPython {
    fn write_f64<W: ?Sized + io::Write>(&mut self, writer: &mut W, value: f64) -> io::Result<()> {
        let text = format!("{value:?}");
        match text.split_once('e') {
            Some((digits, exponent)) => {
                let (sign, exponent) = exponent.strip_prefix('-').map_or(('+', exponent), |rest| ('-', rest));
                write!(writer, "{digits}e{sign}{exponent:0>2}")
            }
            None => writer.write_all(text.as_bytes()),
        }
    }
}

/// A value to be written as its Form is
pub struct Ser<'a, T>(pub &'a T);

impl<T: Form> Serialize for Ser<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.ser(serializer)
    }
}

/// A value read as its Form is
pub struct De<T>(pub T);

impl<'de, T: Form> Deserialize<'de> for De<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::de(deserializer).map(De)
    }
}

/// serde's Serialize and Deserialize of types which have a Form, by it
#[macro_export]
macro_rules! serde_by_form {
    ($([$($generics:tt)*] $of:ty),* $(,)?) => {$(
        impl<$($generics)*> $crate::json::serde::Serialize for $of {
            fn serialize<S: $crate::json::serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
                $crate::json::Form::ser(self, serializer)
            }
        }

        impl<'de, $($generics)*> $crate::json::serde::Deserialize<'de> for $of {
            fn deserialize<D: $crate::json::serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                $crate::json::Form::de(deserializer)
            }
        }
    )*};
}

serde_by_form!(
    [] Bytes,
    [] Date,
    [] TimeOfDay,
    [] DateTime,
    [] NaiveDateTime,
    [] TimeDelta,
    [] Uuid,
    [const PLACES: u32] Decimal<PLACES>,
    [T: Form] Indirect<T>,
    [T: Form] Mutable<T>,
    [T: Form] SharedMutable<T>,
    [T: Numbers, const N: usize] Array<T, N>,
    [T: Numbers, const N: usize] MutableArray<T, N>,
);

macro_rules! as_serde {
    ($($of:ty),*) => {$(
        impl Form for $of {
            fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
                self.serialize(serializer)
            }

            fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                Self::deserialize(deserializer)
            }
        }
    )*};
}

as_serde!(bool, i8, i16, i32, i64, u8, u16, u32, u64, String);

const NOT_FINITE: [(&str, f64); 3] = [("NaN", f64::NAN), ("Infinity", f64::INFINITY), ("-Infinity", f64::NEG_INFINITY)];

/// Reads a float: from a number of either kind, or the name of one which is not finite. As a key, which is always
/// a string, also from the text of a number
struct Float {
    key: bool,
}

impl Visitor<'_> for Float {
    type Value = f64;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("a number, or \"NaN\", \"Infinity\" or \"-Infinity\"")
    }

    fn visit_f64<E: de::Error>(self, value: f64) -> Result<f64, E> {
        Ok(value)
    }

    fn visit_i64<E: de::Error>(self, value: i64) -> Result<f64, E> {
        Ok(value as f64)
    }

    fn visit_u64<E: de::Error>(self, value: u64) -> Result<f64, E> {
        Ok(value as f64)
    }

    fn visit_str<E: de::Error>(self, text: &str) -> Result<f64, E> {
        let named = NOT_FINITE.iter().find(|(name, _)| *name == text).map(|(_, value)| *value);
        // Not one too great to be a float, which is not what its name is of
        let parsed = || text.parse().ok().filter(|value: &f64| self.key && value.is_finite());
        named.or_else(parsed).ok_or_else(|| E::invalid_value(Unexpected::Str(text), &self))
    }
}

fn float<S: Serializer>(value: f64, serializer: S) -> Result<S::Ok, S::Error> {
    if value.is_finite() {
        serializer.serialize_f64(value)
    } else if value.is_nan() {
        serializer.serialize_str("NaN")
    } else {
        serializer.serialize_str(if value > 0.0 { "Infinity" } else { "-Infinity" })
    }
}

/// A float which is not finite is a string, as it is not JSON
impl Form for f64 {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        float(*self, serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_any(Float { key: false })
    }
}

/// Written as the float of the same value
impl Form for f32 {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        float(f64::from(*self), serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let value = f64::de(deserializer)?;
        if value.is_finite() && (value as f32).is_infinite() {
            return Err(de::Error::custom("a number too great to be a Float32"));
        }
        Ok(value as f32)
    }
}

macro_rules! ordered {
    ($($float:ty),*) => {$(
        impl Form for Ordered<$float> {
            fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
                self.0.ser(serializer)
            }

            fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                Form::de(deserializer).map(Ordered)
            }

            fn de_key<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                Ok(Ordered(deserializer.deserialize_any(Float { key: true })? as $float))
            }
        }
    )*};
}

ordered!(f64, f32);

/// A type which is written as a string, of its own form
pub trait Text: Sized {
    const EXPECTED: &'static str;

    /// Or why it cannot be written
    fn text(&self) -> Result<String, &'static str>;

    fn parse(text: &str) -> Option<Self>;
}

struct Parsed<T>(PhantomData<T>);

impl<T: Text> Visitor<'_> for Parsed<T> {
    type Value = T;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str(T::EXPECTED)
    }

    fn visit_str<E: de::Error>(self, text: &str) -> Result<T, E> {
        T::parse(text).ok_or_else(|| E::invalid_value(Unexpected::Str(text), &self))
    }
}

macro_rules! text {
    ($([$($generics:tt)*] $of:ty),*) => {$(
        impl<$($generics)*> Form for $of {
            fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
                serializer.serialize_str(&self.text().map_err(ser::Error::custom)?)
            }

            fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
                deserializer.deserialize_str(Parsed(PhantomData))
            }
        }
    )*};
}

text!([] Bytes, [] Date, [] TimeOfDay, [] DateTime, [] NaiveDateTime, [] TimeDelta, [] Uuid);
text!([const PLACES: u32] Decimal<PLACES>);

const BASE64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";

fn encoded(bytes: &[u8]) -> String {
    let mut text = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let group = chunk.iter().fold(0u32, |group, byte| group << 8 | u32::from(*byte)) << (8 * (3 - chunk.len()));
        for index in 0..4 {
            let sextet = (group >> (18 - 6 * index)) & 0x3f;
            text.push(if index <= chunk.len() { char::from(BASE64[sextet as usize]) } else { '=' });
        }
    }
    text
}

/// Of either alphabet, and padded
fn decoded(text: &str) -> Option<Vec<u8>> {
    let text = text.as_bytes();
    if text.len() % 4 != 0 {
        return None;
    }
    let padding = text.iter().rev().take(2).take_while(|byte| **byte == b'=').count();
    let mut bytes = Vec::with_capacity(text.len() / 4 * 3);
    for (index, chunk) in text.chunks(4).enumerate() {
        let last = (index + 1) * 4 == text.len();
        let digits = if last { 4 - padding } else { 4 };
        let mut group = 0u32;
        for (place, byte) in chunk.iter().enumerate() {
            let sextet = match *byte {
                b'=' if place >= digits => 0,
                b'+' | b'-' => 62,
                b'/' | b'_' => 63,
                byte => BASE64.iter().position(|digit| *digit == byte).filter(|_| byte.is_ascii_alphanumeric())? as u32,
            };
            group = group << 6 | sextet;
        }
        bytes.extend(&group.to_be_bytes()[1..digits]);
    }
    Some(bytes)
}

/// As base64, of the alphabet which is safe in a URL
impl Text for Bytes {
    const EXPECTED: &'static str = "bytes, as base64";

    fn text(&self) -> Result<String, &'static str> {
        Ok(encoded(&self.0))
    }

    fn parse(text: &str) -> Option<Self> {
        decoded(text).map(Bytes)
    }
}

const DAY: i64 = 86_400_000_000;

/// So many digits, and no more, as a number
fn digits(text: &str, count: usize) -> Option<i64> {
    (text.len() == count && text.bytes().all(|digit| digit.is_ascii_digit())).then(|| text.parse().ok())?
}

/// A date as `2026-01-02`, of the years 1 to 9999: and the days since 1970-01-01 which that is of
fn date_text(days: i64) -> Result<String, &'static str> {
    let (year, month, day) = date_of(days);
    if !(1..=9999).contains(&year) {
        return Err("A date which is not of the years 1 to 9999 cannot be written");
    }
    Ok(format!("{year:04}-{month:02}-{day:02}"))
}

fn date_parsed(text: &str) -> Option<i64> {
    let (year, month, day) = (digits(text.get(..4)?, 4)?, digits(text.get(5..7)?, 2)?, digits(text.get(8..)?, 2)?);
    let valid = text.as_bytes()[4] == b'-' && text.as_bytes()[7] == b'-' && year >= 1 && (1..=12).contains(&month);
    let days = days_of(year, month, day);
    // Which is the day it says, if there is such a day
    (valid && day >= 1 && date_of(days) == (year, month, day)).then_some(days)
}

/// A time as `03:04:05`, or `03:04:05.000006` if it has microseconds: and the microseconds since midnight
fn time_text(micros: i64) -> String {
    let (seconds, fraction) = (micros / 1_000_000, micros % 1_000_000);
    let text = format!("{:02}:{:02}:{:02}", seconds / 3600, seconds / 60 % 60, seconds % 60);
    if fraction == 0 {
        text
    } else {
        format!("{text}.{fraction:06}")
    }
}

fn time_parsed(text: &str) -> Option<i64> {
    let (whole, fraction) = text.split_once('.').map_or((text, None), |(whole, fraction)| (whole, Some(fraction)));
    let (hour, minute, second) = (digits(whole.get(..2)?, 2)?, digits(whole.get(3..5)?, 2)?, digits(whole.get(6..)?, 2)?);
    let separated = whole.as_bytes()[2] == b':' && whole.as_bytes()[5] == b':';
    if !separated || hour > 23 || minute > 59 || second > 59 {
        return None;
    }
    let fraction = match fraction {
        Some(places) if (1..=6).contains(&places.len()) => digits(places, places.len())? * 10i64.pow(6 - places.len() as u32),
        Some(_) => return None,
        None => 0,
    };
    Some(((hour * 60 + minute) * 60 + second) * 1_000_000 + fraction)
}

/// A date and a time, with `T` between them, as microseconds since 1970-01-01T00:00
fn moment_text(micros: i64) -> Result<String, &'static str> {
    Ok(format!("{}T{}", date_text(micros.div_euclid(DAY))?, time_text(micros.rem_euclid(DAY))))
}

fn moment_parsed(text: &str) -> Option<i64> {
    let (date, time) = (text.get(..10)?, text.get(11..)?);
    (text.as_bytes()[10] == b'T').then_some(())?;
    Some(date_parsed(date)? * DAY + time_parsed(time)?)
}

impl Text for Date {
    const EXPECTED: &'static str = "a date, as 2026-01-02";

    fn text(&self) -> Result<String, &'static str> {
        date_text(i64::from(self.0))
    }

    fn parse(text: &str) -> Option<Self> {
        (text.len() == 10).then(|| date_parsed(text))?.map(|days| Date(days as i32))
    }
}

impl Text for TimeOfDay {
    const EXPECTED: &'static str = "a time, as 03:04:05";

    fn text(&self) -> Result<String, &'static str> {
        if !(0..DAY).contains(&self.0) {
            return Err("A time which is not within a day cannot be written");
        }
        Ok(time_text(self.0))
    }

    fn parse(text: &str) -> Option<Self> {
        time_parsed(text).map(TimeOfDay)
    }
}

impl Text for NaiveDateTime {
    const EXPECTED: &'static str = "a datetime with no timezone, as 2026-01-02T03:04:05";

    fn text(&self) -> Result<String, &'static str> {
        moment_text(self.0)
    }

    fn parse(text: &str) -> Option<Self> {
        moment_parsed(text).map(NaiveDateTime)
    }
}

/// In UTC, which it is read as from whatever offset it was written with
impl Text for DateTime {
    const EXPECTED: &'static str = "a datetime with a timezone, as 2026-01-02T03:04:05Z";

    fn text(&self) -> Result<String, &'static str> {
        Ok(moment_text(self.0)? + "Z")
    }

    fn parse(text: &str) -> Option<Self> {
        let (local, offset) = match text.strip_suffix('Z') {
            Some(local) => (local, 0),
            None => {
                let (local, offset) = text.split_at_checked(text.len().checked_sub(6)?)?;
                let (hours, minutes) = (digits(offset.get(1..3)?, 2)?, digits(offset.get(4..)?, 2)?);
                let sign = match offset.as_bytes()[0] {
                    b'+' => 1,
                    b'-' => -1,
                    _ => return None,
                };
                (offset.as_bytes()[3] == b':' && hours <= 23 && minutes <= 59).then_some(())?;
                (local, sign * (hours * 60 + minutes) * 60_000_000)
            }
        };
        let micros = moment_parsed(local)? - offset;
        // Of the years 1 to 9999 in UTC, too
        date_text(micros.div_euclid(DAY)).ok().map(|_| DateTime(micros))
    }
}

/// As an ISO 8601 duration of days, hours, minutes and seconds: read also with years, each of 365 days
impl Text for TimeDelta {
    const EXPECTED: &'static str = "a duration, as P1DT2H3M4.000005S";

    fn text(&self) -> Result<String, &'static str> {
        let whole = self.0.unsigned_abs();
        let (days, rest) = (whole / DAY as u64, whole % DAY as u64);
        let (hours, minutes) = (rest / 3_600_000_000, rest / 60_000_000 % 60);
        let (seconds, micros) = (rest / 1_000_000 % 60, rest % 1_000_000);
        let mut time = String::new();
        for (count, unit) in [(hours, 'H'), (minutes, 'M')] {
            if count != 0 {
                time += &format!("{count}{unit}");
            }
        }
        match (seconds, micros) {
            (0, 0) => {}
            (_, 0) => time += &format!("{seconds}S"),
            _ => time += &format!("{seconds}.{micros:06}S"),
        }
        if days == 0 && time.is_empty() {
            time += "0S";
        }
        let mut text = String::from(if self.0 < 0 { "-P" } else { "P" });
        if days != 0 {
            text += &format!("{days}D");
        }
        if !time.is_empty() {
            text = text + "T" + &time;
        }
        Ok(text)
    }

    fn parse(text: &str) -> Option<Self> {
        let (negative, text) = text.strip_prefix('-').map_or((false, text), |rest| (true, rest));
        let text = text.strip_prefix('P')?;
        let (date, time) = text.split_once('T').map_or((text, None), |(date, time)| (date, Some(time)));
        // Each part in its order, if it is there: a number, then its unit
        fn part<'a>(rest: &mut &'a str, unit: char) -> Option<Option<&'a str>> {
            let end = rest.find(|c: char| !c.is_ascii_digit() && c != '.')?;
            if !rest[end..].starts_with(unit) {
                return Some(None);
            }
            let number = &rest[..end];
            *rest = &rest[end + 1..];
            Some(Some(number))
        }
        let whole = |number: Option<&str>| match number {
            Some(number) => digits(number, number.len()).filter(|_| !number.is_empty()),
            None => Some(0),
        };
        let (mut date, mut any) = (date, false);
        let mut micros: i64 = 0;
        for (unit, each) in [('Y', 365 * DAY), ('D', DAY)] {
            let number = if date.is_empty() { None } else { part(&mut date, unit)? };
            any |= number.is_some();
            micros = micros.checked_add(whole(number)?.checked_mul(each)?)?;
        }
        if let Some(mut time) = time {
            (!time.is_empty()).then_some(())?;
            for (unit, each) in [('H', 3_600_000_000), ('M', 60_000_000)] {
                let number = if time.is_empty() { None } else { part(&mut time, unit)? };
                any |= number.is_some();
                micros = micros.checked_add(whole(number)?.checked_mul(each)?)?;
            }
            if let Some(seconds) = if time.is_empty() { None } else { part(&mut time, 'S')? } {
                any = true;
                let (seconds, fraction) = seconds.split_once('.').map_or((seconds, "0"), |(seconds, fraction)| (seconds, fraction));
                (1..=6).contains(&fraction.len()).then_some(())?;
                let fraction = digits(fraction, fraction.len())? * 10i64.pow(6 - fraction.len() as u32);
                micros = micros.checked_add(whole(Some(seconds))?.checked_mul(1_000_000)?)?.checked_add(fraction)?;
            }
            time.is_empty().then_some(())?;
        }
        (any && date.is_empty()).then(|| TimeDelta(if negative { -micros } else { micros }))
    }
}

/// As `12345678-1234-5678-1234-567812345678`
impl Text for Uuid {
    const EXPECTED: &'static str = "a UUID, as 12345678-1234-5678-1234-567812345678";

    fn text(&self) -> Result<String, &'static str> {
        let hex: String = self.0.iter().map(|byte| format!("{byte:02x}")).collect();
        Ok(format!("{}-{}-{}-{}-{}", &hex[..8], &hex[8..12], &hex[12..16], &hex[16..20], &hex[20..]))
    }

    fn parse(text: &str) -> Option<Self> {
        let bytes = text.as_bytes();
        if bytes.len() != 36 || [8, 13, 18, 23].iter().any(|at| bytes[*at] != b'-') {
            return None;
        }
        let hex: Vec<u8> = bytes.iter().filter(|byte| **byte != b'-').copied().collect();
        let mut uuid = [0; 16];
        for (byte, pair) in uuid.iter_mut().zip(hex.chunks(2)) {
            *byte = u8::from_str_radix(std::str::from_utf8(pair).ok()?, 16).ok().filter(|_| pair.len() == 2 && pair[0] != b'+')?;
        }
        (hex.len() == 32).then_some(Uuid(uuid))
    }
}

/// As its digits, with a point before its decimal places
impl<const PLACES: u32> Text for Decimal<PLACES> {
    const EXPECTED: &'static str = "a Decimal, as its digits";

    fn text(&self) -> Result<String, &'static str> {
        if !self.fits() {
            return Err("A Decimal of more than 18 digits cannot be written");
        }
        Ok(self.to_string())
    }

    fn parse(text: &str) -> Option<Self> {
        Decimal::parse(text)
    }
}

struct Maybe<T>(PhantomData<T>);

impl<'de, T: Form> Visitor<'de> for Maybe<T> {
    type Value = Option<T>;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("a value, or null")
    }

    fn visit_none<E: de::Error>(self) -> Result<Option<T>, E> {
        Ok(None)
    }

    fn visit_unit<E: de::Error>(self) -> Result<Option<T>, E> {
        Ok(None)
    }

    fn visit_some<D: Deserializer<'de>>(self, deserializer: D) -> Result<Option<T>, D::Error> {
        T::de(deserializer).map(Some)
    }
}

/// null, or its T
impl<T: Form> Form for Option<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        match self {
            Some(value) => value.ser(serializer),
            None => serializer.serialize_none(),
        }
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_option(Maybe(PhantomData))
    }
}

fn sequence<'a, T: Form + 'a, S: Serializer>(
    items: impl ExactSizeIterator<Item = &'a T>,
    serializer: S,
) -> Result<S::Ok, S::Error> {
    let mut sequence = serializer.serialize_seq(Some(items.len()))?;
    for item in items {
        sequence.serialize_element(&Ser(item))?;
    }
    sequence.end()
}

/// What an array is read into: which says whether it took each of what the array holds
trait Gathered<T>: Default {
    fn add(&mut self, item: T) -> bool;
}

impl<T> Gathered<T> for Vec<T> {
    fn add(&mut self, item: T) -> bool {
        self.push(item);
        true
    }
}

/// Not what it has already
impl<T: Ord> Gathered<T> for BTreeSet<T> {
    fn add(&mut self, item: T) -> bool {
        self.insert(item)
    }
}

struct Each<T, C>(PhantomData<(T, C)>);

impl<'de, T: Form, C: Gathered<T>> Visitor<'de> for Each<T, C> {
    type Value = C;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("an array")
    }

    fn visit_seq<A: SeqAccess<'de>>(self, mut sequence: A) -> Result<C, A::Error> {
        let mut read = C::default();
        while let Some(De(item)) = sequence.next_element()? {
            if !read.add(item) {
                return Err(de::Error::custom("an array of a frozenset has an element twice"));
            }
        }
        Ok(read)
    }
}

impl<T: Form> Form for Vec<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        sequence(self.iter(), serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_seq(Each(PhantomData))
    }
}

/// An array, in ascending order: read whatever its order
impl<T: Form + Ord> Form for BTreeSet<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        sequence(self.iter(), serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_seq(Each(PhantomData))
    }
}

struct Key<K>(PhantomData<K>);

impl<'de, K: Form> DeserializeSeed<'de> for Key<K> {
    type Value = K;

    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<K, D::Error> {
        K::de_key(deserializer)
    }
}

struct Keyed<K, V>(PhantomData<(K, V)>);

impl<'de, K: Form + Ord, V: Form> Visitor<'de> for Keyed<K, V> {
    type Value = BTreeMap<K, V>;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("an object")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<Self::Value, A::Error> {
        let mut read = BTreeMap::new();
        while let Some(key) = map.next_key_seed(Key(PhantomData))? {
            let De(value) = map.next_value()?;
            if read.insert(key, value).is_some() {
                return Err(de::Error::custom("an object has a key twice"));
            }
        }
        Ok(read)
    }
}

/// An object, in ascending order of key: whose keys are the strings they are written as, or of their text
impl<K: Form + Ord, V: Form> Form for BTreeMap<K, V> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        let mut map = serializer.serialize_map(Some(self.len()))?;
        for (key, value) in self {
            map.serialize_entry(&Ser(key), &Ser(value))?;
        }
        map.end()
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        deserializer.deserialize_map(Keyed(PhantomData))
    }
}

macro_rules! tuple {
    ($count:literal: $($name:ident $index:tt),+) => {
        impl<$($name: Form),+> Form for ($($name,)+) {
            fn ser<__S: Serializer>(&self, serializer: __S) -> Result<__S::Ok, __S::Error> {
                let mut tuple = serializer.serialize_tuple($count)?;
                $(tuple.serialize_element(&Ser(&self.$index))?;)+
                tuple.end()
            }

            fn de<'de, __D: Deserializer<'de>>(deserializer: __D) -> Result<Self, __D::Error> {
                struct Fixed<$($name),+>(PhantomData<($($name,)+)>);

                impl<'de, $($name: Form),+> Visitor<'de> for Fixed<$($name),+> {
                    type Value = ($($name,)+);

                    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
                        write!(formatter, "an array of {}", $count)
                    }

                    fn visit_seq<__S: SeqAccess<'de>>(self, mut sequence: __S) -> Result<Self::Value, __S::Error> {
                        let read = ($(
                            sequence.next_element::<De<$name>>()?.ok_or_else(|| de::Error::invalid_length($index, &self))?.0,
                        )+);
                        match sequence.next_element::<IgnoredAny>()? {
                            Some(_) => Err(de::Error::invalid_length($count + 1, &self)),
                            None => Ok(read),
                        }
                    }
                }

                deserializer.deserialize_tuple($count, Fixed(PhantomData))
            }
        }
    };
}

tuple!(1: A 0);
tuple!(2: A 0, B 1);
tuple!(3: A 0, B 1, C 2);
tuple!(4: A 0, B 1, C 2, D 3);
tuple!(5: A 0, B 1, C 2, D 3, E 4);
tuple!(6: A 0, B 1, C 2, D 3, E 4, F 5);
tuple!(7: A 0, B 1, C 2, D 3, E 4, F 5, G 6);
tuple!(8: A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7);

/// As its T
impl<T: Form> Form for Indirect<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        match self.get() {
            Some(value) => value.ser(serializer),
            None => Err(ser::Error::custom("An empty Indirect cannot be written")),
        }
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::de(deserializer).map(Indirect::new)
    }
}

/// As its T, wherever it is held: so that it is shared is lost
impl<T: Form> Form for Arc<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        T::ser(self, serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::de(deserializer).map(Arc::new)
    }
}

thread_local! {
    /// How many objects which are not frozen the one being written is within
    static DEPTH: Cell<usize> = const { Cell::new(0) };
}

/// As its T: which may hold itself, so is not written if it is within more than 256 others
impl<T: Form> Form for Mutable<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        if DEPTH.get() == 256 {
            return Err(ser::Error::custom("An object which holds itself, or is too deeply nested, cannot be written"));
        }
        DEPTH.set(DEPTH.get() + 1);
        let written = self.read().ser(serializer);
        DEPTH.set(DEPTH.get() - 1);
        written
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::de(deserializer).map(Mutable::new)
    }
}

/// As a Mutable, wherever it is held
impl<T: Form> Form for SharedMutable<T> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        Mutable::ser(self, serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        Mutable::de(deserializer).map(SharedMutable::from)
    }
}

/// What an array may be of: its numbers are written as a tuple of them is, which is base64 if they are bytes
pub trait Numbers: Form + Copy {
    fn ser_all<S: Serializer>(numbers: &[Self], serializer: S) -> Result<S::Ok, S::Error> {
        sequence(numbers.iter(), serializer)
    }

    fn de_all<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Vec<Self>, D::Error> {
        Form::de(deserializer)
    }
}

impl Numbers for u8 {
    fn ser_all<S: Serializer>(numbers: &[Self], serializer: S) -> Result<S::Ok, S::Error> {
        serializer.serialize_str(&encoded(numbers))
    }

    fn de_all<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Vec<Self>, D::Error> {
        Bytes::de(deserializer).map(|bytes| bytes.0)
    }
}

macro_rules! numbers {
    ($($number:ty),*) => {$(impl Numbers for $number {})*};
}

numbers!(i8, i16, i32, i64, u16, u32, u64, f32, f64);

struct All<'a, T>(&'a [T]);

impl<T: Numbers> Serialize for All<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        T::ser_all(self.0, serializer)
    }
}

struct AllOf<T>(Vec<T>);

impl<'de, T: Numbers> Deserialize<'de> for AllOf<T> {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        T::de_all(deserializer).map(AllOf)
    }
}

/// The numbers of an array, after its shape if it is of more than one dimension
fn ser_array<T: Numbers, const N: usize, S: Serializer>(
    shape: &[usize; N],
    numbers: &[T],
    serializer: S,
) -> Result<S::Ok, S::Error> {
    if N == 1 {
        return T::ser_all(numbers, serializer);
    }
    let mut both = serializer.serialize_tuple(2)?;
    both.serialize_element(&shape[..])?;
    both.serialize_element(&All(numbers))?;
    both.end()
}

fn de_array<'de, T: Numbers, const N: usize, D: Deserializer<'de>>(
    deserializer: D,
) -> Result<([usize; N], Vec<T>), D::Error> {
    if N == 1 {
        let numbers = T::de_all(deserializer)?;
        return Ok(([numbers.len(); N], numbers));
    }
    let (shape, AllOf(numbers)): (Vec<usize>, AllOf<T>) = Deserialize::deserialize(deserializer)?;
    let shape = <[usize; N]>::try_from(shape).map_err(|_| de::Error::custom("an array of other dimensions"))?;
    Ok((shape, numbers))
}

impl<T: Numbers, const N: usize> Form for Array<T, N> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        ser_array(self.shape(), self.as_slice(), serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (shape, numbers) = de_array(deserializer)?;
        Array::new(numbers, shape).ok_or_else(|| de::Error::custom("an array whose shape is not of its numbers"))
    }
}

impl<T: Numbers, const N: usize> Form for MutableArray<T, N> {
    fn ser<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        ser_array(self.shape(), &self.read(), serializer)
    }

    fn de<'de, D: Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {
        let (shape, numbers) = de_array(deserializer)?;
        MutableArray::new(numbers, shape).ok_or_else(|| de::Error::custom("an array whose shape is not of its numbers"))
    }
}

/// Reads the key of an entry of an object, as which of some names it is: or None, if it is none of them
pub struct Named<'a>(pub &'a [&'static str]);

impl<'de> DeserializeSeed<'de> for Named<'_> {
    type Value = Option<usize>;

    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<Self::Value, D::Error> {
        deserializer.deserialize_identifier(self)
    }
}

impl Visitor<'_> for Named<'_> {
    type Value = Option<usize>;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("a key")
    }

    fn visit_str<E: de::Error>(self, key: &str) -> Result<Self::Value, E> {
        Ok(self.0.iter().position(|name| *name == key))
    }
}

/// Reads a field of a struct, which must not have been read
pub fn field<'de, A: MapAccess<'de>, T: Form>(
    map: &mut A,
    name: &'static str,
    held: &mut Option<T>,
) -> Result<(), A::Error> {
    if held.is_some() {
        return Err(de::Error::duplicate_field(name));
    }
    *held = Some(map.next_value::<De<T>>()?.0);
    Ok(())
}

/// Reads past an entry which is not of a field
pub fn ignored<'de, A: MapAccess<'de>>(map: &mut A) -> Result<(), A::Error> {
    map.next_value::<IgnoredAny>().map(drop)
}

/// A field which was read: or if not, which has no default, so must be
pub fn required<T, E: de::Error>(name: &'static str, held: Option<T>) -> Result<T, E> {
    held.ok_or_else(|| E::missing_field(name))
}

/// A discriminated union, which is written as `{"t": tag, "v": value}`: the generated code says what its tags are
pub trait Tagged: Sized {
    fn tag(&self) -> &'static str;

    /// Its member, as that is written
    fn value<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error>;

    /// Reads the member which a tag is of
    fn member<'de, D: Deserializer<'de>>(tag: &str, deserializer: D) -> Result<Self, D::Error>;
}

struct Value<'a, T>(&'a T);

impl<T: Tagged> Serialize for Value<'_, T> {
    fn serialize<S: Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {
        self.0.value(serializer)
    }
}

pub fn ser_tagged<T: Tagged, S: Serializer>(value: &T, serializer: S) -> Result<S::Ok, S::Error> {
    let mut map = serializer.serialize_map(Some(2))?;
    map.serialize_entry("t", value.tag())?;
    map.serialize_entry("v", &Value(value))?;
    map.end()
}

struct Member<'a, T>(&'a str, PhantomData<T>);

impl<'de, T: Tagged> DeserializeSeed<'de> for Member<'_, T> {
    type Value = T;

    fn deserialize<D: Deserializer<'de>>(self, deserializer: D) -> Result<T, D::Error> {
        T::member(self.0, deserializer)
    }
}

struct TaggedVisitor<T>(PhantomData<T>);

impl<'de, T: Tagged> Visitor<'de> for TaggedVisitor<T> {
    type Value = T;

    fn expecting(&self, formatter: &mut fmt::Formatter<'_>) -> fmt::Result {
        formatter.write_str("an object of \"t\", a tag, and \"v\", its value")
    }

    fn visit_map<A: MapAccess<'de>>(self, mut map: A) -> Result<T, A::Error> {
        let (mut tag, mut value, mut early) = (None::<String>, None, None::<serde_json::Value>);
        while let Some(key) = map.next_key_seed(Named(&["t", "v"]))? {
            match key {
                Some(0) if tag.is_none() => tag = Some(map.next_value()?),
                Some(1) if value.is_none() && early.is_none() => match &tag {
                    Some(tag) => value = Some(map.next_value_seed(Member(tag, PhantomData))?),
                    // Its tag is to follow: so it is kept until it is known what it is
                    None => early = Some(map.next_value()?),
                },
                _ => return Err(de::Error::custom("an object of other than \"t\" and \"v\", once each")),
            }
        }
        match (value, tag, early) {
            (Some(value), ..) => Ok(value),
            (None, Some(tag), Some(early)) => T::member(&tag, early).map_err(de::Error::custom),
            _ => Err(de::Error::custom("an object without both \"t\" and \"v\"")),
        }
    }
}

pub fn de_tagged<'de, T: Tagged, D: Deserializer<'de>>(deserializer: D) -> Result<T, D::Error> {
    deserializer.deserialize_map(TaggedVisitor(PhantomData))
}
