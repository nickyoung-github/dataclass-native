//! Writes orders as Parquet files, and reads them back, in Rust alone. Given `read` after the directory, it only
//! reads them: as Python or C++ may have written them.

mod parquet_files;
// Generated from python/shop/model.py, by build.rs
#[allow(dead_code)]
mod shop;

use dataclass_native::{Date, Shared};
use parquet_files::{from_parquet, to_parquet};
use shop::model::{Address, Customer, Line, Order, Status};
use std::path::PathBuf;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let mut arguments = std::env::args().skip(1);
    let directory = PathBuf::from(arguments.next().unwrap_or("orders".to_string()));
    let only_read = arguments.next().as_deref() == Some("read");

    // Shared by her orders, so written once: as a row of the customers' own file
    let address =
        Address { street: "1 High St".into(), city: "Leeds".into(), postcode: "LS1 1AA".into(), ..Address::default() };
    let alice = Shared::new(Customer { id: 1, name: "Alice".into(), address, ..Customer::default() });
    // 2026-11-27, as the days since 1970-01-01 which a Date is
    let placed = Date(20_784);
    let line = |sku: &str, quantity, unit_price| Line { sku: sku.into(), quantity, unit_price };
    let orders = vec![
        Order {
            id: 100,
            customer: alice.clone(),
            lines: vec![line("widget", 2, 9.99), line("gadget", 1, 24.5)],
            placed,
            ..Order::default()
        },
        Order {
            id: 101,
            customer: alice.clone(),
            lines: vec![line("widget", 5, 9.99)],
            placed: Date(placed.0 + 1),
            status: Status::SHIPPED,
            ship_to: Some(Address {
                street: "2 Low Rd".into(),
                city: "York".into(),
                postcode: "YO1 7HH".into(),
                ..Address::default()
            }),
        },
    ];

    if !only_read {
        to_parquet(&orders, &directory)?;
        println!("Wrote {} orders to {}", orders.len(), directory.display());
    }

    let read: Vec<Order> = from_parquet(&directory)?;
    println!("Read them back the same: {}", read == orders);
    println!("The customer is still shared: {}", Shared::ptr_eq(&read[0].customer, &read[1].customer));
    if read != orders {
        return Err("What was read is not what was written".into());
    }
    Ok(())
}
