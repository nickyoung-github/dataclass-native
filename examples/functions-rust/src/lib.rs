//! The extension shop._native: the classes which hold Python's objects in the generated structs, and the functions
//! of pricing.rs, for those of python/shop/pricing.py

mod pricing;
// Generated from python/shop, by build.rs
#[allow(dead_code)]
mod shop;
mod shop_native;

use dataclass_native::python::{function, Held};
use pyo3::prelude::*;
use shop::model::{Address, Order};

#[pymodule(name = "_native")]
fn init(extension: &Bound<'_, PyModule>) -> PyResult<()> {
    shop_native::register(extension)?;
    // A Held is the struct in which Python's order is stored, not a copy of it
    function(extension, "total", |order: Held<Order>| pricing::total(&order))?;
    function(extension, "ship", |order: Held<Order>, to: Option<Address>| pricing::ship(&order, to))
}
