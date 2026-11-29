"""Reads, in Python, the orders which the Rust program wrote"""

import sys

from dataclass_native import from_parquet
from shop.model import Order

orders = from_parquet(Order, sys.argv[1] if len(sys.argv) > 1 else "orders")
for order in orders:
    print(order)
print(f"The customer is still shared: {orders[0].customer is orders[1].customer}")
