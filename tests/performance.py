"""
The times of the README's Performance section, as its tables. Run once the tests have built the extensions:

uv run python tests/performance.py
"""

import json
import os
import shutil
import subprocess
import sys
import timeit
from importlib import import_module
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

TESTS = Path(__file__).parent
BUILD = TESTS.parent / "build" / "tests"

# What is timed, by what the README says of it
OBJECTS = {
    "Make `Money(1.5, Currency.EUR)`": "Money(1.5, Currency.EUR)",
    "Make a `Trade`, of 19 fields": "Trade(1, Side.BUY, cash, party, money)",
    "Make a `Customer`, which is not frozen": "Customer('ann', address)",
    "Read a float": "money.amount",
    "Read an enum": "money.currency",
    "Read a str": "party.name",
    "Read a nested object": "trade.price",
    "Read a `Shared` object": "trade.counterparty",
    "Read a tuple of 3 strs": "trade.tags",
    "Read an array of 1,000 floats": "curve.points",
    "Set an int": "customer.age = 31",
    "Set a str": "customer.name = 'amy'",
    "Set a nested object": "customer.address = address",
}
WRITTEN = {
    "msgpack": ("to_msgpack(order)", "from_msgpack(Order, packed)"),
    "JSON": ("to_json(order)", "from_json(Order, text)"),
    "Arrow": ("to_arrow(orders)", "from_arrow(Order, tables)"),
}
# How many orders the Arrow tables are of, so the time for each is that for them all over this
ORDERS = 10_000


# What the statements are of
SETUP = """
import numpy as np
from schemas.arrays import Curve
from schemas.common import Currency, Money, Party, Side
from schemas.mutable import Address, Customer, Order
from schemas.trades import Cash, Trade

from dataclass_native import from_arrow, from_json, from_msgpack, to_arrow, to_json, to_msgpack

money, party = Money(1.5, Currency.EUR), Party("Acme", "LEI1", 3)
cash, address = Cash(money), Address("London", ("1 High St",))
customer, curve = Customer("ann", address), Curve("c", np.zeros(1000))
trade = Trade(1, Side.BUY, cash, party, money)

def an_order(number):
    # Of two customers, each with two addresses: 15 values, in 7 objects
    first = Customer(f"ann {number}", address, 31, ("a", "b"), (Address("Paris"),))
    second = Customer("bob", Address("Leeds", ("2 Low St",)), 47, (), (address,))
    return Order(first, 9.5 + number, (second,), number)

order, orders = an_order(0), tuple(map(an_order, range(ORDERS)))
packed, text, tables = to_msgpack(order), to_json(order), to_arrow(orders)
"""


def _measure(root: str, how: str) -> dict[str, float]:
    """The seconds each takes, in this process: which has the mode it was started with"""
    # Before this directory, whose schemas have no extensions
    sys.path.insert(0, root)
    if how == "alone":
        # As where pydantic is not installed, which else writes and reads the JSON of what is held in Python
        codec = import_module("dataclass_native._json")
        codec._by_pydantic = lambda tp: None  # pyright: ignore[reportAttributeAccessIssue]
    if how == "descriptors":
        # As an extension built before it had its own: so before any class is bound to it
        for module in ("common", "trades", "mutable", "arrays"):
            try:
                extension = import_module(f"schemas._{module}_native")
            except ImportError:
                # Of Rust, which has one extension for them all
                extension = getattr(import_module("schemas._native"), module)
            delattr(extension, "__fields__")
            delattr(extension, "__maker__")
    names: dict = {"ORDERS": ORDERS}
    exec(SETUP, names)  # noqa: S102

    def seconds(statement: str) -> float:
        timer = timeit.Timer(statement, globals=names)
        number, _ = timer.autorange()
        return min(timer.repeat(5, number)) / number

    statements = [*OBJECTS.values(), *(s for pair in WRITTEN.values() for s in pair)]
    return {statement: seconds(statement) for statement in statements}


def _rust() -> Path:
    """Where the schemas are with their extension in Rust, built for release: the tests build one to debug"""
    crate = BUILD / "rust" / "extension"
    subprocess.run(
        # Not stripped, as the loader of macOS has refused one which cargo had
        ["cargo", "build", "--release", "--quiet", "--features", "arrow"]
        + ["--config", "profile.release.strip=false"],
        cwd=crate,
        env=os.environ
        | {"PYO3_BUILD_EXTENSION_MODULE": "1", "PYO3_PYTHON": sys.executable},
        check=True,
    )
    root = BUILD / "rust" / "release"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(
        TESTS / "schemas", root / "schemas", dirs_exist_ok=True, ignore=ignore
    )
    (library,) = (
        path
        for name in ("lib_native.so", "lib_native.dylib", "_native.dll")
        if (path := crate / "target" / "release" / name).is_file()
    )
    shutil.copyfile(library, root / "schemas" / f"_native{EXTENSION_SUFFIXES[0]}")
    return root


def _row(label: str, times: list[float | None], unit: float, places: int) -> str:
    cells = ("" if t is None else f"{t / unit:,.{places}f}" for t in times)
    return f"| {label} | " + " | ".join(cells) + " |"


def main():
    from dataclass_native import ENV_VAR, Mode

    # Each in a process of its own, as a process has one mode
    rust = _rust()
    configurations = {
        "`pure`": (Mode.PURE, TESTS, "alone"),
        "`pure`, with pydantic": (Mode.PURE, TESTS, ""),
        "C++": (Mode.STRICT, BUILD / "src", ""),
        "Rust": (Mode.STRICT, rust, ""),
        "C++, Python's descriptors": (Mode.STRICT, BUILD / "src", "descriptors"),
        "Rust, Python's descriptors": (Mode.STRICT, rust, "descriptors"),
    }
    times = {}
    for name, (mode, root, how) in configurations.items():
        result = subprocess.run(
            [sys.executable, __file__, str(root), how],
            env=os.environ | {ENV_VAR: mode},
            capture_output=True,
            text=True,
            check=True,
        )
        times[name] = json.loads(result.stdout)

    # Which pydantic has no part in
    objects = {name: of for name, of in times.items() if "pydantic" not in name}
    print("| Nanoseconds to | " + " | ".join(objects) + " |")
    print("|---|" + "---:|" * len(objects))
    for label, statement in OBJECTS.items():
        print(_row(label, [of[statement] for of in objects.values()], 1e-9, 0))

    # Which the descriptors have no part in
    written = {name: of for name, of in times.items() if "descriptors" not in name}
    print("\n| Microseconds, for each `Order`, to | " + " | ".join(written) + " |")
    print("|---|" + "---:|" * len(written))
    for name, (write, read) in WRITTEN.items():
        unit = 1e-6 * (ORDERS if name == "Arrow" else 1)
        for label, statement in ((f"Write {name}", write), (f"Read {name}", read)):
            cells = [
                None if "pydantic" in column and name != "JSON" else of[statement]
                for column, of in written.items()
            ]
            print(_row(label, cells, unit, 1))


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(_measure(sys.argv[1], sys.argv[2])))
    else:
        main()
