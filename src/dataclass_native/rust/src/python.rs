//! Between the types of this crate and what a Python extension gives of them to Python: as nanobind does of those
//! of C++. The generated bindings use it for each field of a struct.

use crate::{date_of, days_of, json, msgpack};
use crate::{
    Array, Bytes, Date, DateTime, Decimal, Indirect, Mutable, MutableArray, NaiveDateTime, Ordered, SharedMutable, TimeDelta,
    TimeOfDay, Uuid,
};
pub use crate::fields::{maker, Field, Fields, Told};
use pyo3::buffer::{Element, PyBuffer};
use pyo3::exceptions::{PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::sync::PyOnceLock;
use pyo3::types::{
    PyBool, PyBytes, PyCFunction, PyDate, PyDateAccess, PyDateTime, PyDelta, PyDeltaAccess, PyDict, PyFloat,
    PyFrozenSet, PyInt, PyList, PyModule, PySet, PyString, PyTime, PyTimeAccess, PyTuple, PyTzInfo, PyTzInfoAccess,
};
use pyo3::ffi;
use std::any::Any;
use std::collections::{BTreeMap, BTreeSet};
use std::ffi::{c_int, c_void, CStr, CString};
use std::sync::Arc;

/// A type which a field may be of: what the extension gives Python of it, and takes from Python for it
pub trait Native: Sized {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>>;

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self>;

    /// As to_native, of what is not kept: so not of a copy of it, where that would be of one
    fn into_native<'py>(self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        self.to_native(py)
    }

    /// As Python itself is to have it, not as to_native gives it for Python to convert: where it differs, and
    /// can be made with what a field is told. Else None, and Python converts
    fn to_python<'py>(&self, _py: Python<'py>, _told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        Ok(None)
    }

    /// From what Python itself has, likewise: or None, of what Python is to convert, or to say is wrong
    fn from_python<'py>(_value: &Bound<'py, PyAny>, _told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        Ok(None)
    }

    /// Whether a value is of its kind, where that is quicker to tell than to read it: by which a union tells which
    /// of its members not to try
    fn is_native(_value: &Bound<'_, PyAny>) -> bool {
        true
    }
}

/// A struct of a frozen class, which the extension's class for it holds. Implemented by the generated bindings
pub trait Frozen: Clone + Send + Sync + 'static {
    fn wrap(py: Python<'_>, held: Held<Self>) -> PyResult<Bound<'_, PyAny>>;

    fn unwrap(value: &Bound<'_, PyAny>) -> PyResult<Held<Self>>;

    /// Writes to the struct which an object of the class holds: its own, which is first copied if it is held
    /// elsewhere
    fn write<R>(value: &Bound<'_, PyAny>, write: impl FnOnce(&mut Self) -> R) -> PyResult<R>;
}

/// Held by value: so a copy of it
impl<T: Frozen> Native for T {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, Held::new(self.clone()))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok((*T::unwrap(value)?).clone())
    }

    fn into_native<'py>(self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, Held::new(self))
    }

    fn to_python<'py>(&self, py: Python<'py>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if told.wraps.is_none() {
            return Ok(None);
        }
        told.wrapped(self.to_native(py)?)
    }

    fn from_python<'py>(value: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        told.unwrapped(value).map(|handle| Self::from_native(&handle)).transpose()
    }
}

/// What the class of a frozen struct holds: a struct of its own, shared so that nothing is copied to share it, or
/// one which is a field of another's, which it keeps. So a field which is a struct is read without copying it:
/// and as nothing of a frozen class is set once it is made, the two cannot be told apart.
pub enum Held<T> {
    Own(Arc<T>),
    Within(Arc<dyn View<T>>),
}

/// What reaches a struct which is within another
pub trait View<T>: Send + Sync {
    fn get(&self) -> &T;
}

struct Member<P, T> {
    owner: Held<P>,
    project: fn(&P) -> &T,
}

impl<P: Send + Sync, T> View<T> for Member<P, T> {
    fn get(&self) -> &T {
        (self.project)(&self.owner)
    }
}

impl<T> Held<T> {
    pub fn new(value: T) -> Self {
        Self::Own(Arc::new(value))
    }

    /// Where the struct is: which no other of its type is, while this is held
    pub fn address(&self) -> usize {
        &**self as *const T as usize
    }
}

impl<T: Send + Sync + 'static> Held<T> {
    /// A field of the struct, which is itself a struct: by what gives the field of one
    pub fn member<U: 'static>(&self, project: fn(&T) -> &U) -> Held<U> {
        Held::Within(Arc::new(Member { owner: self.clone(), project }))
    }
}

impl<T: Clone> Held<T> {
    /// To set its fields, as is done to make it: of its own struct, which is first copied if it is held elsewhere
    pub fn make_mut(&mut self) -> &mut T {
        if let Self::Within(view) = self {
            *self = Self::new(view.get().clone());
        }
        match self {
            Self::Own(own) => Arc::make_mut(own),
            Self::Within(_) => unreachable!(),
        }
    }

    /// For a Shared field: its own struct, or a copy of one which is another's
    pub fn shared(&self) -> Arc<T> {
        match self {
            Self::Own(own) => Arc::clone(own),
            Self::Within(view) => Arc::new(view.get().clone()),
        }
    }
}

impl<T> Clone for Held<T> {
    fn clone(&self) -> Self {
        match self {
            Self::Own(own) => Self::Own(Arc::clone(own)),
            Self::Within(view) => Self::Within(Arc::clone(view)),
        }
    }
}

impl<T> std::ops::Deref for Held<T> {
    type Target = T;

    fn deref(&self) -> &T {
        match self {
            Self::Own(own) => own,
            Self::Within(view) => view.get(),
        }
    }
}

/// A struct of a class which is not frozen, which the extension's class for it holds by reference
pub trait Changing: Sized {
    fn wrap(py: Python<'_>, held: Mutable<Self>) -> PyResult<Bound<'_, PyAny>>;

    fn unwrap(value: &Bound<'_, PyAny>) -> PyResult<Mutable<Self>>;
}

/// A value as the member of a union which a type is, if it is one of it
pub fn member<T: Native>(value: &Bound<'_, PyAny>) -> Option<T> {
    if T::is_native(value) {
        T::from_native(value).ok()
    } else {
        None
    }
}

fn not_a(value: &Bound<'_, PyAny>, what: &str) -> PyErr {
    PyTypeError::new_err(format!("{} is not {what}", value.repr().map(|r| r.to_string()).unwrap_or_default()))
}

impl Native for bool {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyBool::new(py, *self).to_owned().into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        match value.cast_exact::<PyBool>() {
            Ok(held) => Ok(held.is_true()),
            Err(_) => Err(not_a(value, "a bool")),
        }
    }
}

macro_rules! integer {
    ($($int:ty),*) => {$(
        impl Native for $int {
            fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                Ok(self.into_pyobject(py)?.into_any())
            }

            fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
                value.extract()
            }

            /// Not a bool, which is an int to Python
            fn is_native(value: &Bound<'_, PyAny>) -> bool {
                value.is_exact_instance_of::<PyInt>()
            }
        }
    )*};
}

integer!(i8, i16, i32, i64, u8, u16, u32, u64);

macro_rules! float {
    ($($float:ty),*) => {$(
        impl Native for $float {
            fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                Ok(PyFloat::new(py, f64::from(*self)).into_any())
            }

            /// From whatever Python makes a float of, as C++ takes: an int, a bool, a Decimal, a number of numpy
            fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
                Ok(value.extract::<f64>()? as $float)
            }

            /// In a union, only a float or an int: which is one to Python
            fn is_native(value: &Bound<'_, PyAny>) -> bool {
                value.is_exact_instance_of::<PyFloat>() || value.is_exact_instance_of::<PyInt>()
            }
        }
    )*};
}

float!(f64, f32);

impl Native for String {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyString::new(py, self).into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        match value.cast_exact::<PyString>() {
            Ok(held) => held.extract(),
            Err(_) => Err(not_a(value, "a str")),
        }
    }
}

impl Native for Bytes {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(PyBytes::new(py, &self.0).into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        match value.cast_exact::<PyBytes>() {
            Ok(held) => Ok(Bytes(held.as_bytes().to_vec())),
            Err(_) => Err(not_a(value, "bytes")),
        }
    }
}

const DAY: i64 = 86_400_000_000;

/// A date and a time of day, as microseconds since 1970-01-01T00:00: and Python's datetime of that, in a timezone
/// or none
fn datetime<'py>(
    py: Python<'py>,
    micros: i64,
    tzinfo: Option<&Bound<'py, PyTzInfo>>,
) -> PyResult<Bound<'py, PyAny>> {
    let (year, month, day) = date_of(micros.div_euclid(DAY));
    let of_day = micros.rem_euclid(DAY);
    let year = i32::try_from(year).map_err(|_| PyValueError::new_err("year is out of range"))?;
    Ok(PyDateTime::new(
        py,
        year,
        month as u8,
        day as u8,
        (of_day / 3_600_000_000) as u8,
        (of_day / 60_000_000 % 60) as u8,
        (of_day / 1_000_000 % 60) as u8,
        (of_day % 1_000_000) as u32,
        tzinfo,
    )?
    .into_any())
}

fn date_and_time(value: &Bound<'_, PyDateTime>) -> i64 {
    let days = days_of(i64::from(value.get_year()), i64::from(value.get_month()), i64::from(value.get_day()));
    let seconds =
        (i64::from(value.get_hour()) * 60 + i64::from(value.get_minute())) * 60 + i64::from(value.get_second());
    days * DAY + seconds * 1_000_000 + i64::from(value.get_microsecond())
}

fn micros_of(delta: &Bound<'_, PyDelta>) -> Option<i64> {
    i64::from(delta.get_days())
        .checked_mul(DAY)?
        .checked_add(i64::from(delta.get_seconds()) * 1_000_000 + i64::from(delta.get_microseconds()))
}

impl Native for Date {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let (year, month, day) = date_of(i64::from(self.0));
        let year = i32::try_from(year).map_err(|_| PyValueError::new_err("year is out of range"))?;
        Ok(PyDate::new(py, year, month as u8, day as u8)?.into_any())
    }

    /// Exactly, as a datetime is a date
    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyDate>().map_err(|_| not_a(value, "a date"))?;
        let days = days_of(i64::from(held.get_year()), i64::from(held.get_month()), i64::from(held.get_day()));
        Ok(Date(days as i32))
    }
}

impl Native for TimeOfDay {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        if !(0..DAY).contains(&self.0) {
            return Err(PyValueError::new_err("a time is not within a day"));
        }
        let (hour, minute) = ((self.0 / 3_600_000_000) as u8, (self.0 / 60_000_000 % 60) as u8);
        let (second, micros) = ((self.0 / 1_000_000 % 60) as u8, (self.0 % 1_000_000) as u32);
        Ok(PyTime::new(py, hour, minute, second, micros, None)?.into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyTime>().map_err(|_| not_a(value, "a time"))?;
        if held.get_tzinfo().is_some() {
            return Err(not_a(value, "a time with no timezone"));
        }
        let seconds =
            (i64::from(held.get_hour()) * 60 + i64::from(held.get_minute())) * 60 + i64::from(held.get_second());
        Ok(TimeOfDay(seconds * 1_000_000 + i64::from(held.get_microsecond())))
    }
}

impl Native for NaiveDateTime {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        datetime(py, self.0, None)
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyDateTime>().map_err(|_| not_a(value, "a datetime"))?;
        if held.get_tzinfo().is_some() {
            return Err(not_a(value, "a datetime with no timezone"));
        }
        Ok(NaiveDateTime(date_and_time(held)))
    }
}

/// An aware datetime, of any timezone: read back as UTC
impl Native for DateTime {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        datetime(py, self.0, Some(&PyTzInfo::utc(py)?.to_owned()))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyDateTime>().map_err(|_| not_a(value, "a datetime"))?;
        let offset = value.call_method0("utcoffset")?;
        let offset = offset.cast_exact::<PyDelta>().map_err(|_| not_a(value, "a datetime with a timezone"))?;
        let offset = micros_of(offset).ok_or_else(|| not_a(value, "a datetime"))?;
        Ok(DateTime(date_and_time(held) - offset))
    }
}

impl Native for TimeDelta {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let (days, of_day) = (self.0.div_euclid(DAY), self.0.rem_euclid(DAY));
        let days = i32::try_from(days).map_err(|_| PyValueError::new_err("days are out of range"))?;
        Ok(PyDelta::new(py, days, (of_day / 1_000_000) as i32, (of_day % 1_000_000) as i32, false)?.into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyDelta>().map_err(|_| not_a(value, "a timedelta"))?;
        // More than 64 bits of microseconds, which Python's may be, is not one
        micros_of(held).map(TimeDelta).ok_or_else(|| not_a(value, "a timedelta of 64 bits of microseconds"))
    }
}

impl Native for Uuid {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let arguments = PyDict::new(py);
        arguments.set_item("bytes", PyBytes::new(py, &self.0))?;
        py.import("uuid")?.getattr("UUID")?.call((), Some(&arguments))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let class = value.py().import("uuid")?.getattr("UUID")?;
        if !value.get_type().is(&class) {
            return Err(not_a(value, "a UUID"));
        }
        let bytes = value.getattr("bytes")?;
        let bytes = bytes.cast_exact::<PyBytes>().map_err(|_| not_a(value, "a UUID"))?;
        <[u8; 16]>::try_from(bytes.as_bytes()).map(Uuid).map_err(|_| not_a(value, "a UUID"))
    }
}

/// decimal.Decimal, exactly: one of no more places than it holds, which it is read back with
impl<const PLACES: u32> Native for Decimal<PLACES> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        // From its digits, which is exact whatever Python's context
        py.import("decimal")?.getattr("Decimal")?.call1((self.to_string(),))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let class = value.py().import("decimal")?.getattr("Decimal")?;
        let wrong = || not_a(value, "a Decimal of its places, in 18 digits");
        if !value.get_type().is(&class) {
            return Err(wrong());
        }
        // Its sign, digits and exponent: which is not an integer, if it is not a number
        let (sign, digits, exponent): (i64, Vec<i64>, Bound<'_, PyAny>) =
            value.call_method0("as_tuple")?.extract()?;
        let negative = sign != 0;
        let exponent = if exponent.is_exact_instance_of::<PyInt>() {
            exponent.extract::<i64>().unwrap_or(i64::MAX).clamp(-1_000_000_000_000, 1_000_000_000_000)
        } else {
            return Err(wrong());
        };
        // As many of its digits as are of the integer, the rest of which must be zeros: then zeros, if too few
        let kept = digits.len() as i64 + exponent + i64::from(PLACES);
        let mut magnitude: i64 = 0;
        for (index, digit) in digits.iter().enumerate() {
            if (index as i64) < kept {
                if magnitude >= Self::LIMIT / 10 {
                    return Err(wrong());
                }
                magnitude = magnitude * 10 + digit;
            } else if *digit != 0 {
                return Err(wrong());
            }
        }
        for _ in digits.len() as i64..kept {
            if magnitude == 0 {
                break;
            }
            if magnitude >= Self::LIMIT / 10 {
                return Err(wrong());
            }
            magnitude *= 10;
        }
        Ok(Decimal(if negative { -magnitude } else { magnitude }))
    }
}

impl<T: Native> Native for Option<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Some(value) => value.to_native(py),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if value.is_none() {
            Ok(None)
        } else {
            T::from_native(value).map(Some)
        }
    }

    fn into_native<'py>(self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self {
            Some(value) => value.into_native(py),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn to_python<'py>(&self, py: Python<'py>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        match self {
            Some(value) => value.to_python(py, told),
            None => Ok(Some(py.None().into_bound(py))),
        }
    }

    fn from_python<'py>(value: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        if value.is_none() {
            Ok(Some(None))
        } else {
            Ok(T::from_python(value, told)?.map(Some))
        }
    }
}

/// A list, which Python makes a tuple of: from a list or a tuple
impl<T: Native> Native for Vec<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let items = self.iter().map(|item| item.to_native(py)).collect::<PyResult<Vec<_>>>()?;
        Ok(PyList::new(py, items)?.into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if let Ok(list) = value.cast_exact::<PyList>() {
            list.iter().map(|item| T::from_native(&item)).collect()
        } else if let Ok(tuple) = value.cast_exact::<PyTuple>() {
            tuple.iter().map(|item| T::from_native(&item)).collect()
        } else {
            Err(not_a(value, "a tuple"))
        }
    }

    fn into_native<'py>(self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let items = self.into_iter().map(|item| item.into_native(py)).collect::<PyResult<Vec<_>>>()?;
        Ok(PyList::new(py, items)?.into_any())
    }

    /// A tuple, of what each is: if that is as to_native gives it, or can be made with what was told
    fn to_python<'py>(&self, py: Python<'py>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        let items = self.iter().map(|item| each_to(item, py, told)).collect::<PyResult<Option<Vec<_>>>>()?;
        items.map(|items| Ok(PyTuple::new(py, items)?.into_any())).transpose()
    }

    /// From a tuple alone
    fn from_python<'py>(value: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        let Ok(tuple) = value.cast_exact::<PyTuple>() else { return Ok(None) };
        tuple.iter().map(|item| each_from(&item, told)).collect()
    }

    fn is_native(value: &Bound<'_, PyAny>) -> bool {
        value.is_exact_instance_of::<PyList>() || value.is_exact_instance_of::<PyTuple>()
    }
}

/// What a container holds, as Python is to have it
fn each_to<'py, T: Native>(item: &T, py: Python<'py>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
    match item.to_python(py, told)? {
        None if told.direct => item.to_native(py).map(Some),
        made => Ok(made),
    }
}

fn each_from<'py, T: Native>(item: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<T>> {
    match T::from_python(item, told)? {
        None if told.direct => T::from_native(item).map(Some),
        taken => Ok(taken),
    }
}

/// A set, which Python makes a frozenset of: from either
impl<T: Native + Ord> Native for BTreeSet<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let made = PySet::empty(py)?;
        for item in self {
            made.add(item.to_native(py)?)?;
        }
        Ok(made.into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if !Self::is_native(value) {
            return Err(not_a(value, "a frozenset"));
        }
        value.try_iter()?.map(|item| T::from_native(&item?)).collect()
    }

    fn is_native(value: &Bound<'_, PyAny>) -> bool {
        value.is_exact_instance_of::<PySet>() || value.is_exact_instance_of::<PyFrozenSet>()
    }

    fn to_python<'py>(&self, py: Python<'py>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        let items = self.iter().map(|item| each_to(item, py, told)).collect::<PyResult<Option<Vec<_>>>>()?;
        items.map(|items| Ok(PyFrozenSet::new(py, items)?.into_any())).transpose()
    }

    /// From a frozenset alone
    fn from_python<'py>(value: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        if !value.is_exact_instance_of::<PyFrozenSet>() {
            return Ok(None);
        }
        value.try_iter()?.map(|item| each_from(&item?, told)).collect()
    }
}

impl<K: Native + Ord, V: Native> Native for BTreeMap<K, V> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let made = PyDict::new(py);
        for (key, item) in self {
            made.set_item(key.to_native(py)?, item.to_native(py)?)?;
        }
        Ok(made.into_any())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let held = value.cast_exact::<PyDict>().map_err(|_| not_a(value, "a dict"))?;
        held.iter().map(|(key, item)| Ok((K::from_native(&key)?, V::from_native(&item)?))).collect()
    }

    fn is_native(value: &Bound<'_, PyAny>) -> bool {
        value.is_exact_instance_of::<PyDict>()
    }

    /// From a dict alone, of what is as Python has it: read, it is as to_native gives it
    fn from_python<'py>(value: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Self>> {
        if told.direct && value.is_exact_instance_of::<PyDict>() {
            Self::from_native(value).map(Some)
        } else {
            Ok(None)
        }
    }
}

macro_rules! ordered {
    ($($float:ty),*) => {$(
        impl Native for Ordered<$float> {
            fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                self.0.to_native(py)
            }

            fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
                <$float>::from_native(value).map(Ordered)
            }
        }
    )*};
}

ordered!(f64, f32);

macro_rules! tuple {
    ($count:literal: $($name:ident $index:tt),+) => {
        impl<$($name: Native),+> Native for ($($name,)+) {
            fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                Ok(PyTuple::new(py, [$(self.$index.to_native(py)?),+])?.into_any())
            }

            fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
                let held = value.cast_exact::<PyTuple>().map_err(|_| not_a(value, "a tuple"))?;
                if held.len() != $count {
                    return Err(not_a(value, concat!("a tuple of ", $count)));
                }
                Ok(($($name::from_native(&held.get_item($index)?)?,)+))
            }

            fn is_native(value: &Bound<'_, PyAny>) -> bool {
                value.is_exact_instance_of::<PyTuple>()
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

/// Shared[T]: the object of its T, which it keeps alive, so sharing a value shares the object
impl<T: Frozen> Native for Arc<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, Held::Own(Arc::clone(self)))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        Ok(T::unwrap(value)?.shared())
    }
}

/// A frozen struct where it is, which is not copied: as what a function takes of one
impl<T: Frozen> Native for Held<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, self.clone())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        T::unwrap(value)
    }
}

impl<T: Changing> Native for Mutable<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, self.clone())
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        T::unwrap(value)
    }
}

impl<T: Changing> Native for SharedMutable<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        T::wrap(py, Mutable::clone(self))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        T::unwrap(value).map(SharedMutable::from)
    }
}

/// As its T. One which is empty, which Python cannot make, is None
impl<T: Native> Native for Indirect<T> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        match self.get() {
            Some(value) => value.to_native(py),
            None => Ok(py.None().into_bound(py)),
        }
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        T::from_native(value).map(Indirect::new)
    }
}

/// What an array may be of: by the name which numpy has for it
pub trait Number: Element + Copy + Send + Sync + 'static {
    const DTYPE: &'static str;
}

macro_rules! number {
    ($($number:ty => $dtype:literal),*) => {$(
        impl Number for $number {
            const DTYPE: &'static str = $dtype;
        }
    )*};
}

number!(i8 => "int8", i16 => "int16", i32 => "int32", i64 => "int64", u8 => "uint8", u16 => "uint16",
        u32 => "uint32", u64 => "uint64", f32 => "float32", f64 => "float64");

/// What a numpy array of an array's own numbers is of, which keeps them: as Python's buffer of their bytes
#[pyclass(frozen, module = "dataclass_native")]
struct Numbers {
    _held: Box<dyn Any + Send + Sync>,
    at: usize,
    bytes: usize,
    readonly: bool,
}

#[pymethods]
impl Numbers {
    unsafe fn __getbuffer__(slf: Bound<'_, Self>, view: *mut ffi::Py_buffer, flags: c_int) -> PyResult<()> {
        let held = slf.get();
        let (at, bytes) = (held.at as *mut c_void, held.bytes as ffi::Py_ssize_t);
        // Which also has the view keep this
        if ffi::PyBuffer_FillInfo(view, slf.as_ptr(), at, bytes, c_int::from(held.readonly), flags) == -1 {
            return Err(PyErr::fetch(slf.py()));
        }
        Ok(())
    }

    unsafe fn __releasebuffer__(&self, _view: *mut ffi::Py_buffer) {}
}

/// A numpy array of numbers where they are, not of a copy of them, which keeps what holds them
fn shared<'py, T: Number, const N: usize>(
    py: Python<'py>,
    held: impl Any + Send + Sync,
    at: *const T,
    count: usize,
    shape: &[usize; N],
    readonly: bool,
) -> PyResult<Bound<'py, PyAny>> {
    let bytes = count * std::mem::size_of::<T>();
    let numbers = Bound::new(py, Numbers { _held: Box::new(held), at: at as usize, bytes, readonly })?;
    // Found once, as it is called for each array which is read
    static FROM: PyOnceLock<Py<PyAny>> = PyOnceLock::new();
    let from = FROM.get_or_try_init(py, || py.import("numpy")?.getattr("frombuffer").map(Bound::unbind))?;
    let flat = from.bind(py).call1((numbers, T::DTYPE))?;
    if N == 1 {
        return Ok(flat);
    }
    flat.call_method1("reshape", (PyTuple::new(py, shape.iter())?,))
}

/// The numbers of an array of exactly a type and number of dimensions, copied, and its shape
fn copied<T: Number, const N: usize>(value: &Bound<'_, PyAny>) -> PyResult<(Vec<T>, [usize; N])> {
    let wrong = || not_a(value, "an array of its numbers and dimensions");
    if value.is_none() {
        return Err(wrong());
    }
    let buffer = PyBuffer::<T>::get(value).map_err(|_| wrong())?;
    let shape = <[usize; N]>::try_from(buffer.shape()).map_err(|_| wrong())?;
    Ok((buffer.to_vec(value.py()).map_err(|_| wrong())?, shape))
}

/// A numpy array of its own numbers, not of a copy of them, which cannot be written to. Made from an array of
/// exactly its type and number of dimensions, whose numbers are copied
impl<T: Number, const N: usize> Native for Array<T, N> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        let numbers = self.as_slice();
        shared(py, self.clone(), numbers.as_ptr(), numbers.len(), self.shape(), true)
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let (numbers, shape) = copied(value)?;
        Array::new(numbers, shape).ok_or_else(|| not_a(value, "an array of its shape"))
    }
}

/// As an Array, but that its numbers may be written: which all that hold it then have
impl<T: Number, const N: usize> Native for MutableArray<T, N> {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        shared(py, self.clone(), self.as_ptr(), self.len(), self.shape(), false)
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        let (numbers, shape) = copied(value)?;
        MutableArray::new(numbers, shape).ok_or_else(|| not_a(value, "an array of its shape"))
    }
}

/// Adds a function of Rust to an extension module, for the @native_function of its name to call. It takes and
/// gives what fields may be of, each as a field is: so a frozen class as its struct, which is copied, or as a
/// `Shared` or a `Held` of it, which is not. It may give a `Result`, whose error Python raises.
pub fn function<Taken, F: Function<Taken>>(module: &Bound<'_, PyModule>, name: &str, function: F) -> PyResult<()> {
    // Kept for as long as the function is, which is as long as the process
    let named: &'static CStr = Box::leak(CString::new(name)?.into_boxed_c_str());
    let called = move |taken: &Bound<'_, PyTuple>, _: Option<&Bound<'_, PyDict>>| function.call(taken);
    module.add(name, PyCFunction::new_closure(module.py(), Some(named), None, called)?)
}

/// A function of Rust which Python may call: one of up to 8 arguments
pub trait Function<Taken>: Send + Sync + 'static {
    fn call(&self, taken: &Bound<'_, PyTuple>) -> PyResult<Py<PyAny>>;
}

/// What a function gives: a value, or a Result of one
pub trait Returned {
    fn returned(self, py: Python<'_>) -> PyResult<Py<PyAny>>;
}

impl<T: Native> Returned for T {
    fn returned(self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        Ok(self.into_native(py)?.unbind())
    }
}

impl<T: Native, E: Raised> Returned for Result<T, E> {
    fn returned(self, py: Python<'_>) -> PyResult<Py<PyAny>> {
        self.map_err(Raised::raised)?.returned(py)
    }
}

/// The error of a function, as what Python raises: a ValueError of what it says, if it is not one of Python's
pub trait Raised {
    fn raised(self) -> PyErr;
}

impl Raised for PyErr {
    fn raised(self) -> PyErr {
        self
    }
}

macro_rules! raised {
    ($($error:ty),*) => {$(
        impl Raised for $error {
            fn raised(self) -> PyErr {
                PyValueError::new_err(self.to_string())
            }
        }
    )*};
}

raised!(String, &str, Box<dyn std::error::Error>, Box<dyn std::error::Error + Send + Sync>);

/// Nothing, which is None
impl Native for () {
    fn to_native<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
        Ok(py.None().into_bound(py))
    }

    fn from_native(value: &Bound<'_, PyAny>) -> PyResult<Self> {
        if value.is_none() {
            Ok(())
        } else {
            Err(not_a(value, "None"))
        }
    }
}

fn incompatible(what: String) -> PyErr {
    PyTypeError::new_err(format!("incompatible function arguments: {what}"))
}

fn argument<T: Native>(taken: &Bound<'_, PyTuple>, index: usize) -> PyResult<T> {
    T::from_native(&taken.get_item(index)?)
        .map_err(|error| incompatible(format!("argument {}: {}", index + 1, error.value(taken.py()))))
}

macro_rules! function {
    ($count:literal: $($name:ident $index:tt),*) => {
        impl<Called, Given, $($name),*> Function<($($name,)*)> for Called
        where
            Called: Fn($($name),*) -> Given + Send + Sync + 'static,
            Given: Returned,
            $($name: Native,)*
        {
            fn call(&self, taken: &Bound<'_, PyTuple>) -> PyResult<Py<PyAny>> {
                if taken.len() != $count {
                    return Err(incompatible(format!("{} given, of {}", taken.len(), $count)));
                }
                self($(argument::<$name>(taken, $index)?),*).returned(taken.py())
            }
        }
    };
}

function!(0:);
function!(1: A 0);
function!(2: A 0, B 1);
function!(3: A 0, B 1, C 2);
function!(4: A 0, B 1, C 2, D 3);
function!(5: A 0, B 1, C 2, D 3, E 4);
function!(6: A 0, B 1, C 2, D 3, E 4, F 5);
function!(7: A 0, B 1, C 2, D 3, E 4, F 5, G 6);
function!(8: A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7);

/// A struct as msgpack, and one read from it: what the class of each has as `__msgpack__` and `__from_msgpack__`,
/// which dataclass_native's to_msgpack and from_msgpack call
pub fn to_msgpack<'py, T: msgpack::Wire>(py: Python<'py>, value: &T) -> PyResult<Bound<'py, PyBytes>> {
    match msgpack::to_msgpack(value) {
        Ok(data) => Ok(PyBytes::new(py, &data)),
        Err(error) => Err(PyValueError::new_err(error.0)),
    }
}

pub fn from_msgpack<T: msgpack::Wire>(data: &[u8]) -> PyResult<T> {
    msgpack::from_msgpack(data).map_err(|error| PyValueError::new_err(error.0))
}

/// A struct as JSON, and one read from it: what the class of each has as `__json__` and `__from_json__`, which
/// dataclass_native's to_json and from_json call
pub fn to_json<'py, T: json::Form>(py: Python<'py>, value: &T) -> PyResult<Bound<'py, PyBytes>> {
    match json::to_json(value) {
        Ok(data) => Ok(PyBytes::new(py, &data)),
        Err(error) => Err(PyValueError::new_err(error.to_string())),
    }
}

pub fn from_json<T: json::Form>(of: &str, data: &[u8]) -> PyResult<T> {
    json::from_json(data).map_err(|error| {
        // Whether it is what was read which is wrong, or that it is not of the type: as serde says which
        PyValueError::new_err(if error.is_data() {
            format!("The data is not a {of}, as written: {error}")
        } else {
            format!("The data is not JSON: {error}")
        })
    })
}

/// Structs as Arrow tables, and those which tables hold: what the class of each has as `__arrow__` and
/// `__from_arrow__`, which dataclass_native's to_arrow and from_arrow call. A table is given as the capsules of the
/// Arrow PyCapsule interface, of its schema and of its array, which pyarrow imports and exports without copying
#[cfg(feature = "arrow")]
pub use held_in_arrow::{erased_changing, erased_frozen, from_arrow, to_arrow, Erase};

#[cfg(feature = "arrow")]
mod held_in_arrow {
    use super::{Changing, Frozen};
    use crate::arrow::arrow_array::ffi::{from_ffi, FFI_ArrowArray, FFI_ArrowSchema};
    use crate::arrow::arrow_array::{make_array, Array, ArrayRef, RecordBatch, StructArray};
    use crate::arrow::arrow_schema::DataType;
    use crate::arrow::{self, Table, Tables};
    use arrow_data::ArrayData;
    use pyo3::exceptions::PyValueError;
    use pyo3::prelude::*;
    use pyo3::types::{PyCapsule, PyDict};
    use std::ffi::{c_char, c_void, CStr};
    use std::sync::Arc;

    type Capsules<'py> = (Bound<'py, PyCapsule>, Bound<'py, PyCapsule>);

    /// A schema as the Arrow C data interface has it, which is how arrow-rs holds one
    #[repr(C)]
    struct Schema {
        format: *const c_char,
        name: *const c_char,
        metadata: *const c_char,
        flags: i64,
        n_children: i64,
        children: *mut *mut Schema,
        dictionary: *mut Schema,
        release: Option<unsafe extern "C" fn(*mut Schema)>,
        private_data: *mut c_void,
    }

    /// Says of each map that its keys are in order: which arrow-rs does not, of one which is a field
    unsafe fn sorted(schema: *mut Schema) {
        const MAP_KEYS_SORTED: i64 = 4;
        if CStr::from_ptr((*schema).format) == c"+m" {
            (*schema).flags |= MAP_KEYS_SORTED;
        }
        for child in 0..(*schema).n_children as usize {
            sorted(*(*schema).children.add(child));
        }
        if !(*schema).dictionary.is_null() {
            sorted((*schema).dictionary);
        }
    }

    fn capsules<'py>(py: Python<'py>, table: &RecordBatch) -> PyResult<Capsules<'py>> {
        let schema = FFI_ArrowSchema::try_from(table.schema().as_ref());
        let mut schema = schema.map_err(|error| PyValueError::new_err(error.to_string()))?;
        unsafe { sorted(std::ptr::from_mut(&mut schema).cast()) };
        let array = FFI_ArrowArray::new(&StructArray::from(table.clone()).to_data());
        Ok((
            PyCapsule::new_with_value(py, schema, c"arrow_schema")?,
            PyCapsule::new_with_value(py, array, c"arrow_array")?,
        ))
    }

    /// The capsules of the table of some structs, and those of each class they may share, with its tag
    pub fn to_arrow<'a, 'py, T: Table>(
        py: Python<'py>,
        values: impl IntoIterator<Item = &'a T>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let tables = arrow::to_arrow(values).map_err(|error| PyValueError::new_err(error.0))?;
        let shared = tables.shared.iter().map(|(tag, table)| Ok((tag.as_str(), capsules(py, table)?)));
        Ok((capsules(py, &tables.root)?, shared.collect::<PyResult<Vec<_>>>()?).into_pyobject(py)?.into_any())
    }

    /// The table which capsules are of, which it takes: or None, if it is not one of rows
    fn imported(schema: &Bound<'_, PyAny>, array: &Bound<'_, PyAny>) -> PyResult<Option<RecordBatch>> {
        let schema = schema.cast::<PyCapsule>()?.pointer_checked(Some(c"arrow_schema"))?;
        let array = array.cast::<PyCapsule>()?.pointer_checked(Some(c"arrow_array"))?;
        // What the capsules hold is as their names say, by the interface
        let data = unsafe {
            let array = FFI_ArrowArray::from_raw(array.as_ptr().cast());
            from_ffi(array, schema.cast::<FFI_ArrowSchema>().as_ref())
        };
        let Some(rows) = data.ok().and_then(|data| rows(&data)) else { return Ok(None) };
        Ok(rows.as_any().downcast_ref::<StructArray>().filter(|rows| rows.null_count() == 0).map(RecordBatch::from))
    }

    /// The array which what was imported is of. A struct which is some of the rows of another, as a table which
    /// is some of the rows of another has, is made here: arrow-rs takes the rows of what is within it twice
    fn rows(data: &ArrayData) -> Option<ArrayRef> {
        let DataType::Struct(fields) = data.data_type() else { return Some(make_array(data.clone())) };
        let (offset, len) = (data.offset(), data.len());
        let within = |child: &ArrayData| rows(child).filter(|held| offset + len <= held.len());
        let children: Option<Vec<ArrayRef>> = data.child_data().iter().map(within).collect();
        let children = children?.iter().map(|held| held.slice(offset, len)).collect::<Vec<_>>();
        let nulls = data.nulls().cloned();
        Some(Arc::new(if fields.is_empty() {
            StructArray::new_empty_fields(len, nulls)
        } else {
            StructArray::try_new(fields.clone(), children, nulls).ok()?
        }))
    }

    /// What a native object holds, as whatever shares it holds it
    pub type Erase = for<'a, 'py> fn(&'a Bound<'py, PyAny>) -> PyResult<arrow::Object>;

    /// Of the object of a class which is frozen
    pub fn erased_frozen<T: Frozen>(value: &Bound<'_, PyAny>) -> PyResult<arrow::Object> {
        Ok(T::unwrap(value)?.shared())
    }

    /// Of the object of a class which is not
    pub fn erased_changing<T: Changing + Send + Sync + 'static>(value: &Bound<'_, PyAny>) -> PyResult<arrow::Object> {
        Ok(T::unwrap(value)?.0)
    }

    /// The structs which tables hold, given as their capsules: shared is of those of the objects they share, by
    /// tag, and given of the native objects which have been made of their rows, or None for each which has not:
    /// which erase makes what is held of, by the tag of each class the structs may share. None if the tables are not
    /// read, for whatever reason: Python then reads them, or says why not
    pub fn from_arrow<T: Table>(
        schema: &Bound<'_, PyAny>,
        array: &Bound<'_, PyAny>,
        shared: &Bound<'_, PyDict>,
        given: &Bound<'_, PyDict>,
        erase: &[(&str, Erase)],
    ) -> PyResult<Option<Vec<T>>> {
        let Some(root) = imported(schema, array)? else { return Ok(None) };
        let mut tables = Tables { root, shared: Vec::new() };
        for (tag, held) in shared.iter() {
            let (schema, array): (Bound<'_, PyAny>, Bound<'_, PyAny>) = held.extract()?;
            let Some(table) = imported(&schema, &array)? else { return Ok(None) };
            tables.shared.push((tag.extract()?, table));
        }
        let mut objects = Vec::new();
        for (tag, made) in given.iter() {
            let tag: String = tag.extract()?;
            let Some((_, erase)) = erase.iter().find(|(held, _)| *held == tag) else { return Ok(None) };
            let mut held = Vec::new();
            for object in made.try_iter()? {
                let object = object?;
                held.push(if object.is_none() { None } else { Some(erase(&object)?) });
            }
            objects.push((tag, held));
        }
        Ok(arrow::from_arrow_given(&tables, &objects).ok())
    }
}
