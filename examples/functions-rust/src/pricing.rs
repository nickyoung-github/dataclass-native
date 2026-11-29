//! Plain Rust, of the generated structs: nothing here knows about Python

use crate::shop::model::{Address, Order, Status};

pub fn total(order: &Order) -> f64 {
    order.lines.iter().map(|line| f64::from(line.quantity) * line.unit_price).sum()
}

/// The order, shipped to the address given, or else to its customer's
pub fn ship(order: &Order, to: Option<Address>) -> Order {
    let ship_to = to.unwrap_or_else(|| order.customer.address.clone());
    Order { status: Status::SHIPPED, ship_to: Some(ship_to), ..order.clone() }
}
