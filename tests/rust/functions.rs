//! The native functions of tests/schemas/functions.py, written by hand as a project's would be: in the extension
//! which holds its classes, schemas._native
use crate::schemas::common::{Currency, Money, Party};
use dataclass_native::python::{function, Held};
use dataclass_native::{Array, Date, Shared};
use pyo3::prelude::*;

fn total(amounts: Vec<Money>, currency: Currency) -> Money {
    let amount = amounts.iter().filter(|money| money.currency == currency).map(|money| money.amount).sum();
    Money { amount, currency }
}

fn renamed(party: Party, name: Option<String>) -> Party {
    Party { name: name.unwrap_or("?".to_string()), ..party }
}

fn scaled(points: Array<f64>, factor: f64) -> Array<f64> {
    points.as_slice().iter().map(|point| point * factor).collect::<Vec<_>>().into()
}

fn transposed(values: Array<f64, 2>) -> Array<f64, 2> {
    let [rows, columns] = *values.shape();
    let numbers = values.as_slice();
    let turned = (0..columns).flat_map(|column| (0..rows).map(move |row| numbers[row * columns + column]));
    Array::new(turned.collect(), [columns, rows]).expect("as many numbers as there were")
}

/// Whose error Python raises
fn halved(whole: i64) -> Result<i64, String> {
    if whole % 2 == 0 {
        Ok(whole / 2)
    } else {
        Err(format!("{whole} is odd"))
    }
}

pub fn register(extension: &Bound<'_, PyModule>) -> PyResult<()> {
    function(extension, "implementation", || "native".to_string())?;
    function(extension, "total", total)?;
    function(extension, "renamed", renamed)?;
    function(extension, "same", |party: Shared<Party>| party)?;
    function(extension, "later", |day: Date, days: i32| Date(day.0 + days))?;
    function(extension, "scaled", scaled)?;
    function(extension, "transposed", transposed)?;
    function(extension, "nothing", |_: i64| ())?;
    function(extension, "unannotated", |value: i64| value)?;
    // Which the functions of the schema do not have: a struct where it is, not a copy of it, and an error
    function(extension, "amount", |money: Held<Money>| money.amount)?;
    function(extension, "halved", halved)
}
