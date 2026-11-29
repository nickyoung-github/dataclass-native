// Writes orders as Parquet files, and reads them back, in C++ alone
#include <chrono>
#include <iostream>
#include <span>
#include <vector>

#include "parquet.hpp"

// Generated from src/shop/model.py
#include "shop/model.hpp"

using namespace shop::model;

int main(int argc, char** argv)
{
    const std::filesystem::path directory = argc > 1 ? argv[1] : "orders";

    // Shared by her orders, so written once: as a row of the customers' own file
    const dataclass_native::Shared<Customer> alice{
        Customer{.id = 1, .name = "Alice", .address = {.street = "1 High St", .city = "Leeds", .postcode = "LS1 1AA"}}};
    const dataclass_native::Date placed = std::chrono::sys_days{std::chrono::year{2026} / 11 / 27};
    const std::vector<Order> orders{
        {.id = 100,
         .customer = alice,
         .lines = {{.sku = "widget", .quantity = 2, .unit_price = 9.99}, {.sku = "gadget", .quantity = 1, .unit_price = 24.5}},
         .placed = placed},
        {.id = 101,
         .customer = alice,
         .lines = {{.sku = "widget", .quantity = 5, .unit_price = 9.99}},
         .placed = placed + std::chrono::days{1},
         .status = Status::SHIPPED,
         .ship_to = Address{.street = "2 Low Rd", .city = "York", .postcode = "YO1 7HH"}},
    };

    parquet_files::to_parquet<Order>(std::span<const Order>(orders), directory);
    std::cout << "Wrote " << orders.size() << " orders to " << directory.string() << std::endl;

    const std::vector<Order> read = parquet_files::from_parquet<Order>(directory);
    std::cout << "Read them back the same: " << std::boolalpha << (read == orders) << std::endl;
    std::cout << "The customer is still shared: " << (read[0].customer.ptr() == read[1].customer.ptr()) << std::endl;
    return read == orders ? 0 : 1;
}
