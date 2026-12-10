# dataclass-native

Use Python dataclasses as a data description language.

Why do this? I'm glad you asked! This approach solves several problems I've wrestled with when creating object models in Python which need to interact with native code implementations for performance reasons. The classic example is quant finance code. My main requirements are:

1. Pythonic data classes, which interact nicely with pyright and other static checkers
2. Idiomatic generated classes/structs in C++ and Rust, which integrate well with native code
3. Ability to run the python code without code generation steps
4. No-copy semantics when interacting with native code

Protobufs fail on points 1. and 2., produce hideous python and require you to distribute the protobuf definitions.

AVRO is a bit more friendly but generates its classes dynamically which fails point 1.

dataclass-native provides ways to generate native C++ and Rust structs, whose storage the Python classes use directly.
Descriptors replace the dataclass attributes which marshal the values into the native classes. The initial implementation of these was in
python but they have been superseded by native implementations for performance reasons.

Serialisation to JSON, msgpack and arrow is supported in python, Rust and C++. Going from arrow to parquet is a simple step, illustrated
in the examples.

Write your object model using standard python dataclasses. Annotate with `@native`. Let dataclass-native generate you the
C++ and Rust structs to use in your native code. Invoke native code taking your dataclasses using `@native_function`.

**Status:** early. Caveat Emptor. Tests cover foreseeable edge cases but there are naturally some compromises: see
[DESIGN.md](DESIGN.md).

## Contents

- [Defining a schema](#defining-a-schema)
  - [Frozen or not](#frozen-or-not)
- [Generating C++](#generating-c)
- [Generating Rust](#generating-rust)
- [Storing Python objects in the structs](#storing-python-objects-in-the-structs)
- [Calling C++ functions](#calling-c-functions)
- [Serialising](#serialising)
  - [JSON](#json)
  - [Arrow and Parquet](#arrow-and-parquet)
- [Modes](#modes)
- [Performance](#performance)
- [Examples](#examples)
- [Development](#development)

## Defining a schema

```python
import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum, auto

from dataclass_native import DiscriminatedUnion, Int32, Shared, native


class Currency(Enum):
    USD = auto()
    EUR = auto()


@native
@dataclass(frozen=True)
class Money:
    amount: float
    currency: Currency = Currency.USD


@native(tag="party.v1")  # Names the type when serialised
@dataclass(frozen=True)
class Party:
    name: str
    rating: Int32 = 0


@native
@dataclass(frozen=True)
class Cash:
    money: Money


@native
@dataclass(frozen=True)
class Bond:
    isin: str


@native
@dataclass(frozen=True)
class Trade:
    id: int
    # Two structs: needs a tag when serialised
    instrument: DiscriminatedUnion[Cash, Bond]
    # Shared, not copied; serialised by reference
    counterparty: Shared[Party]
    tags: tuple[str, ...] = ()
    limits: Mapping[Currency, float] | None = None
    executed: dt.datetime | None = None
```

Classes are best frozen. A class that is not frozen may have its fields set. Whatever holds one of its objects
holds that object, not a copy of it, as in Python: `order.customer.name = "Ann"` changes the customer. Its
containers are still immutable, so a container is replaced whole. See [Frozen or not](#frozen-or-not).

Containers are `tuple[T, ...]`, `tuple[A, B]`, `frozenset[T]`, `frozendict[K, V]` and `Mapping[K, V]`.

`frozendict` is Python's own from 3.15. Before that, it is the one from the
[frozendict](https://pypi.org/project/frozendict) package. `from pydantic_addons import frozendict` gives whichever
applies, and pydantic converts any mapping it is given to one. A `frozendict` field must be given a `frozendict`,
and is read as one, so that a frozen class which holds it can be hashed. A `Mapping[K, V]` field may be given any
mapping. It is read as a new `dict`, and changing that `dict` does not change the object.

As well as the builtin types and those of `datetime`, a field may be a `UUID`, a `NaiveDatetime` (a plain `datetime`
must have a timezone), or a `Decimal` with a given number of decimal places: `Annotated[Decimal, DecimalPlaces(2)]`.

A field may also be a numpy array of numbers. Use `points: Vector[np.float64]` or `surface: Matrix[np.float64]`,
from `dataclass_native.arrays`. For more dimensions, annotate it as numpy does:
`np.ndarray[tuple[int, int, int], np.dtype[np.uint8]]`. Unlike a tuple, an array is not copied when it is read. The
array you get is a view of the numbers in the C++ struct. It is read-only if its class is frozen, and may be written
to if not. This needs numpy: install `dataclass-native[numpy]`.

A class may also be a pydantic dataclass (`pydantic.dataclasses.dataclass(frozen=True)`), to validate and convert
what its objects are made from. pydantic's `BaseModel` is not supported, it does unfortunate things like setting `__dict__` directly on objects and has complicated (and rather ugly) code in `__setattr__` etc, which interferes with the descriptors. `BaseModel` and descriptors are generally unhappy bedfellows.

`DiscriminatedUnion` and `Shared` come from [pydantic-addons](https://github.com/nickyoung-github/pydantic-addons),
which is installed with this package and has no dependencies of its own. So where pydantic is used, it writes and
reads a `DiscriminatedUnion` in the same way as dataclass-native.

### Frozen or not

A class may be frozen (`@dataclass(frozen=True)`) or not. Frozen is the better default. The differences are
mostly in what the objects mean, not in speed.

| | Frozen | Not frozen |
|---|---|---|
| Its fields | Set once, when it is made | May be set at any time |
| Held by another object | By value. Natively, it is inside the struct that holds it | By reference. Whatever holds it holds that same object, and sees changes made to it |
| Read from a field | A view of it, without copying, if the object that holds it is frozen. A copy, if the object that holds it is not frozen | The same object that was given |
| `Shared[...]` | Allowed. The object is then written once, and is still shared when read back | Allowed, with the same effect, though the object is held by reference already. Without `Shared`, it is written wherever it is held, so one object is read back as several |
| Hash | As for any frozen dataclass | None |
| Numpy arrays | Read-only | May be written to |
| An object that holds itself | Not possible | Possible, but it cannot then be written as msgpack or JSON |
| Natively | A plain struct | A struct behind a reference-counted pointer. In Rust it is also behind a lock |

Either kind may hold the other, and both are compared by value. The containers of both are immutable. A tuple of
objects that are not frozen is replaced whole, though the fields of the objects in it may be set.

There is little between them in speed. Setting a field costs about the same as reading one, and making an object
costs about the same for either kind: see [Performance](#performance). The table shows the time to read an object
from a field, in nanoseconds, measured in the same way as the tables there:

| Read | C++ | Rust |
|---|---:|---:|
| A frozen object from a frozen one | 148 | 166 |
| A frozen object from one which is not, which is a copy | 179 | 216 |
| An object which is not frozen, which is the object given | 97 | 157 |

## Generating C++

```shell
dataclass-native generate cpp --package my_schemas --out generated/include
dataclass-native include-dir   # dataclass_native's own headers, which the generated headers include
```

This writes a header per module (`my_schemas/trades.hpp`, namespace `my_schemas::trades`) of plain C++20 structs,
with no dependency on Python:

```cpp
struct Trade
{
    std::int64_t id{};
    dataclass_native::DiscriminatedUnion<Cash, Bond> instrument{};
    dataclass_native::Shared<Party> counterparty{};
    std::vector<std::string> tags = std::vector<std::string>{};
    std::optional<std::map<Currency, double>> limits = std::nullopt;
    std::optional<dataclass_native::DateTime> executed = std::nullopt;

    bool operator==(const Trade&) const = default;
};
```

Unchanged files are untouched, so builds don't rerun needlessly.

## Generating Rust

```shell
dataclass-native generate rust --package my_schemas --out src
```

The generated modules use the crate [`dataclass_native`](https://crates.io/crates/dataclass_native). It is released
together with the Python package, under the same version number, so depend on the version that generated the
modules.

```toml
[dependencies]
dataclass_native = "=2.0.1"
```

The crate is also inside the Python package. `dataclass-native rust-dir` prints where, so that you can depend on it
by path.

`generate rust` writes a file of plain structs and enums for each module. `src/my_schemas/trades.rs` is the module
`my_schemas::trades`, once the crate has `mod my_schemas;`. Each union is an enum of its own, named after its class
and field:

```rust
#[derive(Debug, Clone, PartialEq)]
pub struct Trade {
    pub id: i64,
    pub instrument: TradeInstrument,
    pub counterparty: dataclass_native::Shared<Party>,
    pub tags: Vec<String>,
    pub limits: Option<std::collections::BTreeMap<Currency, f64>>,
    pub executed: Option<dataclass_native::DateTime>,
}
```

The structs are written to msgpack and read from it, in the same format as Python and C++ use, with no need for
Python:

```rust
use dataclass_native::msgpack::{from_msgpack, to_msgpack};

let data: Vec<u8> = to_msgpack(&trade)?;
let trade: Trade = from_msgpack(&data)?;
```

With the crate's feature `json`, each struct also implements [serde](https://serde.rs)'s `Serialize` and
`Deserialize`, in the format of [JSON_FORMAT.md](JSON_FORMAT.md). So it is written as the JSON that Python and C++
read:

```rust
use dataclass_native::json::{from_json, to_json};

let data: Vec<u8> = to_json(&trade)?;
let trade: Trade = from_json(&data)?;
```

`serde_json::to_string(&trade)` writes the same JSON, except for the exponent of a float: it writes `1e-5` where
Python writes `1e-05`. Either is read. Without the feature, the crate has no dependencies.

With its feature `arrow`, the structs are converted to and from Arrow tables, in the layout of
[ARROW_FORMAT.md](ARROW_FORMAT.md), using [arrow-rs](https://github.com/apache/arrow-rs). Use version 59 of
arrow-rs, because arrays from two different versions do not mix.

```rust
use dataclass_native::arrow::{from_arrow, to_arrow};

let tables = to_arrow(&trades)?;   // tables.root is a RecordBatch, and tables.shared one for each class shared
let trades: Vec<Trade> = from_arrow(&tables)?;
```

arrow-rs's `parquet` crate writes the tables as files. The [parquet-rust example](examples/parquet-rust) writes and
reads the same files as `to_parquet` and `from_parquet` do, in Rust alone.

To store Python's objects in the Rust structs, as they are stored in the C++ structs below, generate for
[pyo3](https://pyo3.rs) instead. This also writes `src/my_schemas_native.rs`:

```shell
dataclass-native generate pyo3 --package my_schemas --out src
```

A single extension, `my_schemas._native`, covers the whole package. Its crate depends on `pyo3`, and on
`dataclass_native` with the feature `python`. Its `src/lib.rs` is:

```rust
use pyo3::prelude::*;

mod my_schemas;
mod my_schemas_native;

#[pymodule(name = "_native")]
fn init(extension: &Bound<'_, PyModule>) -> PyResult<()> {
    my_schemas_native::register(extension)
}
```

Build the crate as an extension module (`crate-type = ["cdylib"]`) and place it in the package as `_native`. The
classes of `my_schemas` are then bound to the Rust structs, as they would be to C++ structs. Rust writes and reads
them as msgpack and as JSON. Rust also converts them to and from Arrow tables if the extension's crate has a
feature `arrow`, defined as `["dataclass_native/arrow"]`, and is built with it. Otherwise Python does that, because
arrow-rs takes a long time to build. [examples/functions-rust](examples/functions-rust) is such a project, built
with [maturin](https://www.maturin.rs).

## Storing Python objects in the structs

Each schema module `my_schemas.trades` has an extension module, `my_schemas._trades_native`, generated by
`dataclass-native generate nanobind` and built with [nanobind](https://nanobind.readthedocs.io). With CMake:

```cmake
cmake_minimum_required(VERSION 3.25)
project(my_schemas LANGUAGES CXX)

find_package(Python REQUIRED COMPONENTS Interpreter Development.Module)

execute_process(
  COMMAND "${Python_EXECUTABLE}" -m nanobind --cmake_dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE nanobind_ROOT)
find_package(nanobind CONFIG REQUIRED)

execute_process(
  COMMAND "${Python_EXECUTABLE}" -m dataclass_native cmake-dir
  OUTPUT_STRIP_TRAILING_WHITESPACE OUTPUT_VARIABLE dataclass_native_ROOT)
find_package(dataclass_native CONFIG REQUIRED)

# Generates the C++ and adds an extension for each schema module of the package, installed alongside it
dataclass_native_add_extensions(PACKAGES my_schemas PYTHONPATH "${CMAKE_SOURCE_DIR}/src")
```

The extensions are installed to their packages' directories, as a build backend such as scikit-build-core expects.
To use them in place instead, add `LIBRARY_DIRECTORY "${CMAKE_SOURCE_DIR}/src"`.

A class is then bound to its struct when first instantiated. Nothing else changes: it is still the dataclass you
wrote, to type checkers and to `dataclasses`. A bound class also validates what it is given, as the last two lines
below show: a value that does not fit the type of its field raises a `TypeError`.

```python
party = Party("Acme")
trade = Trade(id=1, instrument=Cash(Money(100.0)), counterparty=party)

trade.instrument.money.amount   # 100.0, read from the C++ struct
trade.counterparty is party     # True: shared, not copied
vars(trade)                     # {'__native__': <my_schemas._trades_native.Trade object>}
Trade(id="1", ...)              # TypeError: Trade.id cannot be '1'
Trade(id=1, tags=["new"], ...)  # TypeError: Trade.tags cannot be ['new'], which is not a tuple
```

## Calling C++ functions

A C++ function that takes the structs can be called from Python as a function that takes the dataclasses. Bind it
with nanobind, in an extension of your own:

```cpp
#include "dataclass_native/python.hpp"
#include "my_schemas/trades.hpp"

int rating(const my_schemas::trades::Trade& trade);   // Plain C++, knowing nothing of Python

NB_MODULE(_risk, m)
{
    m.def("rating", &rating);
}
```

Then declare it in Python, naming that extension:

```python
from dataclass_native import native_function


@native_function("._risk")  # my_schemas._risk: relative to this module's package
def rating(trade: Trade) -> int:
    return trade.counterparty.rating
```

`rating(trade)` then calls the C++ function with the struct that stores the trade's fields, without copying it. A
struct that C++ returns likewise becomes an object of the class in the return annotation. The body is the
function's Python implementation, which is what runs in `pure` mode. See [examples/functions](examples/functions).

A Rust function is called in the same way. Add it to the extension that holds the classes, `my_schemas._native`,
and name that extension in its `@native_function`:

```rust
use dataclass_native::python::{function, Held};

fn rating(trade: &Trade) -> i32 { ... }   // Plain Rust, knowing nothing of Python

#[pymodule(name = "_native")]
fn init(extension: &Bound<'_, PyModule>) -> PyResult<()> {
    my_schemas_native::register(extension)?;
    // A Held is the struct in which the trade's fields are stored, not a copy of it
    function(extension, "rating", |trade: Held<Trade>| rating(&trade))
}
```

Its arguments and its result may be of any type that a field may have. If it returns a `Result`, Python raises
the error. The error is raised as a `ValueError`, unless it is already one of pyo3's exceptions. See
[examples/functions-rust](examples/functions-rust).

## Serialising

```python
from dataclass_native import from_msgpack, to_msgpack

data = to_msgpack(trade)  # bytes
from_msgpack(Trade, data) == trade  # True
```

The bytes are msgpack, in the format of [WIRE_FORMAT.md](WIRE_FORMAT.md). An object held by `Shared` fields is
written once, so the party two trades share is still one object when they are read back.

An object stored natively is written and read by C++. A plain one, as in `pure` mode, is written and read by
Python. Both write the same bytes, so each can read what the other wrote. Your own C++ can do the same, with no
dependency on Python:

```cpp
#include "dataclass_native/msgpack.hpp"

dataclass_native::Bytes data = dataclass_native::msgpack::to_msgpack(trade);
auto read = dataclass_native::msgpack::from_msgpack<Trade>(data);
```

### JSON

```python
from dataclass_native import from_json, to_json

data = to_json(trade)  # bytes, of UTF-8
from_json(Trade, data) == trade  # True
```

The JSON is in the format of [JSON_FORMAT.md](JSON_FORMAT.md). pydantic's `TypeAdapter` for the same class reads
it, and writes JSON that dataclass-native reads. An object held by `Shared` fields is written wherever it is held,
so it is no longer shared when read back.

As with msgpack, objects stored natively are written and read by C++, and plain ones by Python. The two write
exactly the same characters. With pydantic installed (`pip install dataclass-native[pydantic]`), plain objects are
written and read by pydantic instead. The format is the same, and it is several times faster (see
[Performance](#performance)). In your own C++:

```cpp
#include "dataclass_native/json.hpp"

std::string data = dataclass_native::json::to_json(trade);
auto read = dataclass_native::json::from_json<Trade>(data);
```

### Arrow and Parquet

```python
from dataclass_native import from_parquet, to_arrow, to_parquet

tables = to_arrow(trades)  # tables.root is a pyarrow.Table, with a row for each trade
# trades/root.parquet, and a file for each class the trades share
to_parquet(trades, "trades")
from_parquet(Trade, "trades") == trades  # True
```

This needs pyarrow: install `dataclass-native[arrow]`. Each field is a column. An object held by `Shared` fields
is a row in a table for its own class, and those fields refer to it by row number, as a foreign key does. The
layout is described in [ARROW_FORMAT.md](ARROW_FORMAT.md). A class that holds itself, such as a tree, cannot be
written.

`from_arrow(Trade, tables)` reads them back. It may also be given objects that have already been made from the rows
of a shared table, keyed by the tag of their class: `from_arrow(Trade, tables, {"party.v1": parties})`. The trades
then hold those objects, and the rows are not read again.

A `@native` class has the methods of pydantic-addons' `HeldInArrow`. Anything that keeps objects in tables, such as
an object store, can use them to ask a class to convert its own objects. They are `to_arrow` and `from_arrow`, for
that class.

As with msgpack, objects stored natively are converted by C++, and plain ones by Python, to the same layout. Your
own C++ can build the tables without an Arrow library. They are built as the structs of Arrow's C data interface,
which any Arrow library imports without copying:

```cpp
#include "dataclass_native/arrow.hpp"

auto tables = dataclass_native::arrow::to_arrow<Trade>(std::span<const Trade>(trades));
// tables.root.schema and tables.root.array: an ArrowSchema and an ArrowArray
```

In C++, Parquet files are written from the tables by an Arrow library that you link. The
[parquet example](examples/parquet) does so with Arrow C++, writing and reading the same files as `to_parquet` and
`from_parquet`. In Rust, arrow-rs's `parquet` crate writes them, as in the
[parquet-rust example](examples/parquet-rust).

## Modes

`DATACLASS_NATIVE_MODE` is one of:

- `strict` (the default): fields are stored in the native structs, and a class whose binding is missing raises.
- `mixed`: as `strict`, but a class whose binding is missing behaves as a plain dataclass.
- `pure`: `@native` returns every class unchanged, as a plain dataclass, for testing.

A `@native_function` follows the mode. In `strict` it raises if its native function is missing. In `mixed` it calls
its body instead. In `pure` it always calls its body.

A binding that was built from a different version of its class raises in `strict` and `mixed` modes. Build it
again.

## Performance

This section shows what it costs to hold objects natively, and what is gained by it. Each time is the least of
five runs, on an Apple M1 with Python 3.14, with extensions built for release. `uv run python tests/performance.py`
prints these tables, using the classes in [tests/schemas](tests/schemas).

- `pure`: plain dataclasses, as Python has them. Nothing is validated.
- pydantic model: a pydantic `BaseModel` with the same fields, for comparison. It validates what it is made from,
  and its `Customer` validates each field that is set (`validate_assignment=True`).
- pydantic model, not validating: the same models made with `model_construct`, and set without
  `validate_assignment`, which is pydantic's default.
- C++ and Rust: classes bound to the structs of each language. The extension reads and sets the fields itself. A
  bound class validates too. Each value is checked against the type of its field when an object is made and when a
  field is set, and a `TypeError` is raised if it does not fit. Unlike pydantic, it checks values and does not
  convert them: `Trade(id="1")` raises, where pydantic makes it `1`.

| Nanoseconds to | `pure` | pydantic model | pydantic model, not validating | C++ | Rust |
|---|---:|---:|---:|---:|---:|
| Make `Money(1.5, Currency.EUR)` | 157 | 416 | 970 | 302 | 440 |
| Make a `Trade`, of 19 fields | 1,113 | 2,526 | 23,160 | 2,714 | 3,234 |
| Make a `Customer`, which is not frozen | 104 | 471 | 1,647 | 330 | 539 |
| Make each of 100,000 `Money`s, kept in a list | 270 | 812 | 1,307 | 588 | 802 |
| Make each of 100,000 `Trade`s, kept in a list | 1,477 | 3,286 | 23,201 | 3,095 | 3,694 |
| Read a float | 9 | 28 | 26 | 29 | 43 |
| Read an enum | 17 | 27 | 26 | 25 | 40 |
| Read a str | 9 | 29 | 26 | 39 | 54 |
| Read a nested object | 17 | 28 | 26 | 151 | 172 |
| Read a `Shared` object | 9 | 27 | 27 | 81 | 81 |
| Read a tuple of 3 strs | 9 | 27 | 26 | 104 | 152 |
| Read an array of 1,000 floats | 9 | 27 | 26 | 307 | 428 |
| Set an int | 17 | 533 | 134 | 25 | 41 |
| Set a str | 9 | 522 | 136 | 31 | 60 |
| Set a nested object | 9 | 549 | 136 | 58 | 108 |

The two rows of 100,000 objects include the work of Python's garbage collector, which the other rows leave out.

A bound object is slower to make and to read than a plain dataclass. Each field is converted to and from what the
struct holds, where Python only keeps a reference. For a number, that makes a read about three times slower in C++
and five times slower in Rust. It costs more for a value that Python must make a new object for each time it is
read. An array is not copied, whatever its size.

A field that is given its default is not set when an object is made, because the struct already holds the default.
So a class with many defaults, such as `Trade`, costs less to make than setting each of its fields would.

Of the three, a plain dataclass is the fastest to make, read and set, because it validates nothing. The other two
both validate, and compare like this:

- Making an object costs about the same bound as it does for a pydantic model. A bound `Trade` takes 2.7
  microseconds in C++ and 3.2 in Rust, and a pydantic one 2.5. A small object such as `Money` is quicker bound to
  C++ than as a pydantic model
- Setting a field is 5 to 20 times faster on a bound object than on a pydantic model that validates it. It is also
  faster than on a pydantic model that does not
- Reading a number or a string costs about the same in C++, and a little more in Rust. Reading a nested object, a
  tuple or an array is slower on a bound object, because Python makes a new object for it each time
- pydantic's `model_construct` is slower than its validating constructor, not faster. It is written in Python and
  copies each default, where the validating constructor is written in Rust

The gain is in what native code can then do with the structs, without Python. Serialising is an example. An `Order`
here holds two customers, each with two addresses: 15 values in 7 objects. The Arrow rows are for tables of 10,000
orders.

| Microseconds, for each `Order`, to | `pure` | `pure`, with pydantic | C++ | Rust |
|---|---:|---:|---:|---:|
| Write msgpack | 9.0 | | 1.9 | 1.8 |
| Read msgpack | 24.7 | | 2.7 | 2.8 |
| Write JSON | 11.0 | 3.4 | 2.4 | 2.1 |
| Read JSON | 13.8 | 3.6 | 3.3 | 2.8 |
| Write Arrow | 11.4 | | 0.4 | 0.3 |
| Read Arrow | 9.5 | | 0.7 | 0.8 |

C++ and Rust write and read the structs themselves. Rust does so for Arrow only if its crate is built with the
feature `arrow`. Without it, Python does the work, reading each field from the struct, which is slower than `pure`.
With pydantic installed, pydantic writes and reads the JSON of plain dataclasses instead of Python. pydantic plays
no part in msgpack or Arrow.

## Examples

[examples](examples) has projects to copy from:

- A schema stored natively, built by scikit-build-core
- A schema with C++ functions, also built by scikit-build-core
- The same functions in Rust, built by maturin
- Two programs that write Parquet files: one in C++ with Arrow C++, and one in Rust with arrow-rs

## Development

```shell
uv sync
uv run pre-commit install   # Then ruff and pyright run on committing
uv run pytest               # Builds the extensions of tests/schemas, and the examples, with CMake in build/tests
uv run python tests/performance.py   # Then the tables of Performance, above: it also needs cargo
```

CI runs the same hooks (`uv run pre-commit run --all-files`) and the tests, on Linux, macOS and Windows.

