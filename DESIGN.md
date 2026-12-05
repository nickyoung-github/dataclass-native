# dataclass-native: design

Python dataclasses are used as a data description language. We generate native structs, C++ currently, Rust to follow.
The storage of a Python instance lives in its native struct: the dataclass's fields become descriptors which get
and set the native struct's members. A class can also stay a plain dataclass: see [Modes](#modes).

This is a rewrite of [pydantic-bind](https://github.com/nickyoung-github/pydantic-bind), which this document refers
to as "the old implementation".

## Decisions

| | Decision | Why |
|---|---|---|
| Schema | Plain stdlib `@dataclass(frozen=True)`, plus `@native` | Type checkers and IDEs see ordinary dataclasses |
| Mutability | A frozen class is held by value, one which is not by reference | A copy and a view of an immutable value cannot be told apart, so Python's reference semantics and native value semantics agree. An object which may be set is held as Python holds it |
| Opt-in | The `@native` decorator, applied above `@dataclass` | It runs once the dataclass's fields are final, needs no metaclass, and so never conflicts with other metaclasses |
| Polymorphism | None: use unions | Inheritance only reuses fields, which are copied into each native struct, so C++ and Rust match |
| C++ bindings | nanobind | It is faster and smaller than pybind11, stores C++ objects inside the Python object, and makes Python enums |
| pydantic | Its dataclasses, not `BaseModel` | A pydantic dataclass is a stdlib dataclass which validates. Its validation sets `__dict__` directly, which bypasses the descriptors, so needs the handling described below. A `BaseModel` is not a dataclass: it has its own metaclass, storage and methods, and pydantic have not made it easy |
| Serialisation | Our own drivers, using reflection generated from the schema | We know the schema at generation time, which opens up cross-language serialisation. |
| msgpack structs | Maps keyed by field name | Readers can tolerate added or removed fields |

## Architecture

```
schema modules (.py) ──introspect──▶ schema model ──backends──▶ C++ headers ──▶ nanobind extensions
                                         │                   ──▶ Rust crate (phase 5)
                                         └──▶ runtime: @native descriptors, pure-Python codecs
```

- `dataclass_native.schema` is the language-neutral schema model. Introspection does everything that must agree
  across languages: union rules, where recursion is broken, ordering, defaults, tags.
- Each backend only renders the model. Language-specific concerns stay in the backend: keywords, how
  defaults are written. A backend works out what a file holds, and a Jinja template lays it out
  (`backends/templates`).

## Modes

`DATACLASS_NATIVE_MODE` (read once, at import):

- `strict` (default): instances store their fields in the native struct. A missing binding raises
  `NativeBindingError` rather than falling back silently: the binding must have been generated, compiled and be
  importable.
- `mixed`: as `strict` for a class whose binding is available. A class without one behaves as a plain dataclass.
  The rules which do not depend on the binding still apply, e.g. that subclasses are decorated, so that code which
  runs without a binding also runs with one.
- `pure`: `@native` returns the class unchanged, as a plain dataclass, whether or not its binding is available.
  This is for testing, and code generation always runs in this mode.

`set_mode()` may be called before any `@native` class is defined. Each mode needs its own process, e.g. one CI job
per mode.

With frozen classes, the remaining difference between a bound class and a plain dataclass is validation. Native
setters reject values of the wrong type or out of range, while a plain dataclass accepts anything. So `mixed` mode
validates only the classes which are bound. A `pure-checked` mode, validating against the schema, may be added.

A native struct cannot hold a plain dataclass, so in `mixed` mode a class is bound only if every class its fields
use is bound. A binding which is there but was built from another version of its class raises in `mixed` mode too:
it is wrong, not missing.

## Types

| Python | Schema model | C++ | Rust |
|---|---|---|---|
| `bool` | `Bool` | `bool` | `bool` |
| `int`, `Int8`…`Int64`, `UInt8`…`UInt64` | `Int(bits, signed)` | `std::int64_t` etc. | `i64` etc. |
| `float`, `Float32` | `Float(bits)` | `double`, `float` | `f64`, `f32` |
| `str` | `Str` | `std::string` | `String` |
| `bytes` | `Bytes` | `dataclass_native::Bytes` (`std::vector<std::uint8_t>`) | `dataclass_native::Bytes` (of a `Vec<u8>`) |
| `datetime.date` | `Date` | `dataclass_native::Date` (`sys_days`) | `dataclass_native::Date` (days since 1970-01-01) |
| `datetime.time` (no tz) | `Time` | `dataclass_native::TimeOfDay` | `dataclass_native::TimeOfDay` (µs since midnight) |
| `datetime.datetime` (aware) | `DateTime` | `dataclass_native::DateTime` (µs since the epoch, UTC) | `dataclass_native::DateTime` (the same) |
| `NaiveDatetime` (no tz) | `NaiveDateTime` | `dataclass_native::NaiveDateTime` (`local_time`, in µs) | `dataclass_native::NaiveDateTime` (µs) |
| `datetime.timedelta` | `TimeDelta` | `dataclass_native::TimeDelta` (µs) | `dataclass_native::TimeDelta` (µs) |
| `uuid.UUID` | `Uuid` | `dataclass_native::Uuid` (its 16 bytes) | `dataclass_native::Uuid` (`[u8; 16]`) |
| `Annotated[Decimal, DecimalPlaces(2)]` | `Decimal(places)` | `dataclass_native::Decimal<2>` (a 64-bit integer of its places) | `dataclass_native::Decimal<2>` (the same) |
| `Enum` | `EnumRef` | `enum class` | `enum` |
| `@native` class | `StructRef` | `struct` | `struct` |
| `@native` class, not frozen | `StructRef`, `mutable` | `dataclass_native::Mutable<A>` | `dataclass_native::Mutable<A>` (`Arc<RwLock<A>>`) |
| `X \| None` | `Optional` | `std::optional<X>` | `Option<X>` |
| `tuple[X, ...]` | `Sequence` | `std::vector<X>` | `Vec<X>` |
| `Vector[np.float64]`, `Matrix[np.float64]` etc. | `Array(element, dimensions)` | `dataclass_native::Array<double>`, `Array<double, 2>` etc. | `dataclass_native::Array<f64>`, `Array<f64, 2>` etc. |
| `tuple[A, B]` | `Tuple` | `std::tuple<A, B>` | `(A, B)` |
| `frozenset[K]` | `Set` | `std::set<K>` | `BTreeSet<K>`: of `dataclass_native::Ordered<f64>`, if of floats |
| `Mapping[K, V]` | `Map` | `std::map<K, V>` | `BTreeMap<K, V>` |
| `frozendict[K, V]` | `Map`, `frozen` | the same | the same |
| `A \| B`, `DiscriminatedUnion[A, B]` | `Union` | `std::variant<A, B>`, `dataclass_native::DiscriminatedUnion<A, B>` | an `enum` of its own, named for its class and field |
| `Shared[A]` | `Shared` | `dataclass_native::Shared<A>` | `dataclass_native::Shared<A>` (`Arc<A>`) |
| `Shared[A]`, `A` not frozen | `Shared`, of one which is `mutable` | `dataclass_native::SharedMutable<A>` | `dataclass_native::SharedMutable<A>` |
| (recursion) | `Indirect` | `dataclass_native::Indirect<A>` | `dataclass_native::Indirect<A>` (a `Box<A>`, or empty) |

- `list`, `dict` and `set` are rejected, with a suggested immutable alternative.
- A field's type which is not supported is rejected as its class is defined, by `@native`, in every mode: so where
  the mistake is, not where the class is first used. One naming a class which is not yet defined cannot be told
  then, so is rejected when the schema is built: for code generation, or when a class is first bound, described or
  serialised.
- Set elements and Mapping keys must be scalars or enums.
- A `frozendict` is a `Mapping` to all but Python: what is generated for it, how it is written, and the hash of
  its schema are a `Mapping`'s, so a field may be changed from one to the other without rebuilding or rewriting
  anything. It is pydantic-addons' `frozendict`, which is Python's own from 3.15 and of the frozendict package
  before, and is installed with it.
- `NewType` and `type X = ...` aliases resolve to their underlying type. `Any`, `object`, `Literal`, `Flag` enums
  and generics are rejected.
- An array is a numpy array of a sized int or float, annotated as numpy annotates one of a known number of
  dimensions: `np.ndarray[tuple[int, int], np.dtype[np.float64]]`, of as many dimensions as its shape has sizes.
  `dataclass_native.arrays` has `Vector[np.float64]` and `Matrix[np.float64]`, which are those of one and of two.
  `NDArray[np.float64]` is rejected, as it may be of any number. An array may be a field, or `None`, but not within
  a tuple, Mapping or union, and it has no default. numpy is needed only by a schema which has one.
- A `datetime` must have a timezone, and is an instant. One with none is a `NaiveDatetime`, from `dataclass_native`
  or from pydantic: a date and a time of day, wherever it is. Neither is taken for the other, and a union may hold
  both.
- A `Decimal` has a fixed number of decimal places, given in its annotation: by `DecimalPlaces(2)`, or by pydantic's
  `Field(decimal_places=2)`. It is stored as the integer which is that many places of it, of 64 bits, so holds 18
  digits: C++ adds, subtracts and compares it as that integer, with no library. A value of more places or digits,
  or which is not a number, is rejected, not rounded. It is read back with all of its places: `1.5` as `1.50`.
- Python ints are unbounded: native setters (and serialisers) raise on overflow.
- Enums keep int values; other enums are numbered by position. Enums are serialised by name, so reordering them
  doesn't break data.
- C++ keywords get a trailing `_` (`default` → `default_`). Names that C++ reserves (containing `__`, or starting
  with `_` and a capital) are rejected.
- Python module `pkg.sub.mod` → header `pkg/sub/mod.hpp`, namespace `pkg::sub::mod`.
- Structs are C++20 aggregates with default member initialisers and a defaulted `operator==`, so designated
  initialisers work, with fields in Python's order.

### Unions

- Members are chosen by exact type. A field typed `Foo` never holds a subclass, so values are never sliced.
- A plain `A | B` must be distinguishable when serialised: no two members may share a wire kind (map, array, str,
  int, ...). Two structs, `str | SomeEnum` or `date | int` need `DiscriminatedUnion`, which is serialised as
  `{"t": tag, "v": value}`.
- Tags are language-neutral: by default `module.QualName`, set with `@native(tag="trade.v1")`, so that moving or
  renaming a class keeps the wire format. Primitives' tags are their type name (`int`, `str`, ...).

### Shared

`Shared[T]` says the value is shared, not copied.

- In memory it is a reference-counted pointer to an immutable value, compared by value, like Rust's `Arc<T>`.
- `Shared` applies to each member of a union: `Shared[A | B]` is `Shared[A] | Shared[B]`. What is shared is a
  particular `A`, which another `Shared[A]` field may also hold.
- `Shared` applies only to `@native` classes (and unions or optionals of them).
- `Shared` says nothing more of how a class which is not frozen is held: that is by reference as it is. But it is
  then written as any `Shared` object is, once, and so read back as one object: natively a
  `dataclass_native::SharedMutable<A>`, which is a `Mutable<A>` in all else. Without it, it is written wherever it
  is held. So what is annotated for another's purposes, as pypersistable's `Reference` is, may be of either kind.
- A graph of frozen objects alone can have no cycles: an immutable object can't be changed after it is built to
  point back at its parent. An object which is not frozen may be set to hold itself, through a `Shared` field or
  not: see Limitations.
- When serialised, `Shared` means "write separately, and refer to it" (see below).

### Recursion

- A struct may hold itself, or a type in a cycle with it, through `Optional`, `Union`, `Tuple` or `Map`.
  Introspection finds these cycles (as strongly connected components of by-value references) and makes exactly
  those references `Indirect`, so every backend breaks cycles at the same fields.
- Sequences already store their elements out of line, so need no `Indirect`.
- Types in a cycle must be in the same module, and modules may not use each other's types.
- `dataclass_native::Indirect` is empty when default-constructed, unlike C++26's `std::indirect`, so that
  default-constructing a recursive type terminates.

## Serialisation (phases 3 and 4)

All three implementations (C++, Rust and a pure-Python one, used by plain dataclasses) follow one wire format. The
pure-Python codec is the reference implementation, and writes golden files that the C++ and Rust tests must read.
The msgpack format is specified in [WIRE_FORMAT.md](WIRE_FORMAT.md), and the Arrow layout in
[ARROW_FORMAT.md](ARROW_FORMAT.md).

| Kind | msgpack | Arrow |
|---|---|---|
| struct | map keyed by field name. Readers ignore unknown fields; missing fields take their default | struct |
| `X \| None` | nil | nullable |
| plain union | the member's own encoding | struct of its members, of which one is not null |
| discriminated union | `{"t": tag, "v": value}` | as a plain union. Arrow's own union type is not used: Parquet has none, and few tools read it |
| enum | name | dictionary-encoded string |
| datetime | msgpack timestamp extension (-1) | `timestamp[us, UTC]` |
| date / time / timedelta | int days / µs / µs | `date32` / `time64[us]` / `duration[us]` |
| `Shared[T]` | extension type `(tag index, row)` | `Shared[A]`: `uint32` row. `Shared[A \| B]`: as any union, a struct of a row for each class |

**Shared and bundles.** A type reaching any `Shared` field is serialised as a bundle: the roots, plus a table of
objects per type. Each `Shared` field is a reference to a row of one of those tables.

- msgpack: `{"root": ..., "shared": [[tag, [...]], ...]}`. An array of tables, not a map, as a reference gives
  the index of its table.
- Arrow: the root table, and a table per tag: `ArrowTables` in Python, and a file for each for Parquet.

This means:

1. `Shared[A | B]` holds no object: in msgpack the reference carries the tag, and in Arrow it is a row for each class.
2. Objects are deduplicated by identity within a write, so sharing survives a round trip.
3. Recursive types become representable in Arrow, as rows referring to rows: so far only through `Shared` fields.
4. Reading uses a cached recursive lookup of `(tag, row)`, which builds each shared object once.

Identities are only valid within one write. Content-hash ids, for deduplication across writes, may come later.

**C++ drivers.** For each struct, the generator emits `dataclass_native::Reflect<T>`: its name, its tag, whether it
may hold a `Shared` value and of which classes, whether it may be held in Arrow tables, and a tuple of its fields,
each a name, a member pointer and whether it has a default.
For each enum, its members' names. The drivers are written against that, and otherwise go by the C++ type alone:

- How a value is written must therefore follow from its C++ type. So a discriminated union is a type of its own,
  `dataclass_native::DiscriminatedUnion<A, B>`, which is a `std::variant<A, B>`: nothing else tells it from a
  plain union of the same members. And a `tuple[UInt8, ...]` is written as `bytes` is, both being a
  `std::vector<std::uint8_t>`.
- msgpack: `dataclass_native/msgpack.hpp`, a hand-written encoder and decoder, with no msgpack-c or Boost
  dependency. It reads from the bytes it is given, without first building a tree of them: it finds a bundle's
  tables before it reads the root, and reads each shared object when first referred to.
- From Python, an object stored natively is written and read by it, through `__msgpack__` and `__from_msgpack__`
  of its native class. A pydantic dataclass, or a class which may hold one, is read by the Python codec instead,
  so that pydantic validates what is read.
- Arrow: `dataclass_native/arrow.hpp`, which builds and reads tables as the Arrow C data interface has them:
  an `ArrowSchema` and an `ArrowArray`. pyarrow, polars and duckdb import those without copying, and our extension
  needn't link Arrow C++, which avoids version clashes with pyarrow. Written by hand against that interface, which
  is two structs, and not with nanoarrow as first planned: so the headers still depend on nothing.
- It finds the objects which are shared before it builds any column, so that each has its row: a column cannot be
  added to while a row of it is being added. From Python, through `__arrow__` and `__from_arrow__` of the native
  class, as capsules of the Arrow PyCapsule interface. What the C++ does not read, the Python implementation
  does: a layout it allows for, or tables which do not hold the class, of which it then says why.
- `from_arrow` may be given objects already made of rows of the shared tables, which it then does not read: so that
  what reads several tables referring to the same objects, as a store of them does, has one object of each. Natively
  they are given as whatever shares them holds them, and the rows of a table are those given, then those read.
- Parquet: written with pyarrow from Python. For C++ users, an optional component linking Arrow C++.

**Rust.** serde, with `rmp_serde::to_vec_named` (structs as maps). Unions need a custom serialiser for the
`{"t", "v"}` layout. Arrow is via arrow-rs; the result must be checked against the C++ output.

## Rust

`dataclass-native generate rust` writes a file for each schema module, in directories as its packages are, each of
which has a `mod.rs` naming what is in it: so `mod pkg;` in a crate whose `src` they are written to is all of a
package. A type of another module is named by way of what both are within, as `super::common::Money`, so the
modules may be anywhere in a crate.

- The generated code uses the crate `dataclass_native`, which depends on nothing but for its features: pyo3
  for `python`, serde for `json` and arrow-rs for `arrow`. It is released to crates.io with the Python package,
  at its version, as what is generated and the crate are of each other: which is the tag's, written to its
  `Cargo.toml` when it is released. It is also in the Python package, where `dataclass-native rust-dir`
  prints, to depend on by path.
- Names are Python's: a struct's, its fields', an enum's and its members', so `Currency::USD`. One which is a
  keyword of Rust has `_` after it.
- A struct has the defaults of its class, as its `Default`: a field which has none has that of its type, as in C++.
- A union is an enum of its own, as Rust has no type which is one of several: named for the class and field it is
  of, so `Kinds.number` is `KindsNumber`, with a member for each of the union's, named for its type.
- Dates and times are the numbers they are written as, as in C++: `Date` is days since 1970-01-01, and the rest
  microseconds. So the crate needs no other, and what is read is what was written.
- A float is not ordered in Rust, as a NaN is not: one which is the element of a frozenset, or the key of a
  Mapping, is an `Ordered<f64>`, in which a NaN is after all else.
- A struct is compared by value, but has no `Eq` nor `Hash`, as it may hold a float.
- `Bytes` is a type of its own, not a `Vec<u8>`, as Python has it as one: so what gives Python a `Vec` of numbers
  does not give it `bytes`. An `Indirect` is empty by default, as in C++.

`dataclass-native generate pyo3` also writes, for each package, `pkg_native.rs`: what holds Python's objects in
the structs, by [pyo3](https://pyo3.rs), as nanobind does in those of C++.

- One extension is of all of a package, `pkg._native`, where C++ has one for each module: a class of pyo3 is of
  the extension it is built in, so the classes of one module could not be the fields of another's. Its
  `register` adds to the extension a module for each schema module, by its path within the package, so the types
  of `pkg.sub.mod` are in `pkg._native.sub.mod`, with its `__schema__`.
- The Python runtime looks there for a module which has no `pkg._mod_native`. Nothing else of it differs.
- The structs are not changed to be held: a class is generated for each, which holds an `Arc` of a frozen
  class's struct, or the `Mutable` of one which is not. So what is written in Rust for the structs alone needs
  no Python, and the same structs are held for it.
- A frozen struct read from a field of a frozen object is not copied, as in C++: its class holds the object it
  is within, which it keeps alive, and what gives the field of one. Rust has no reference which Python may
  keep, so it is this, not a pointer to the field. Read from an object which is not frozen, or from within a
  container or a union, it is a copy.
- An array is read as a numpy array of its own numbers, as in C++, which keeps them alive: by Python's buffer of
  them. Those of an array which may be written to are written where they are, by numpy, which does not take
  the lock that `read` and `write` do in Rust: so what either gives is not to be kept while Python is called,
  or let run.
- The crate's feature `python` has the trait `Native`, which a type that a field may be of implements: what
  Python is given of it, and what is taken from Python for it. The generated code implements it for each
  struct, enum and union.
- A class is hashed and compared as what it holds is, by where that is: so that the class made anew for a
  `Shared` field, or for an object which is not frozen, finds the Python object which was given.
- pyo3 says an int which is too great for its field is an `OverflowError`: the runtime makes of it the
  `TypeError` which any value a field cannot be is.

- The extension has the `__fields__` and `__maker__` which one of C++ has, in each of its modules, so a field
  is read and set, and an object made, without Python: by the crate's `Field`, which the generated code gives
  what reads and writes the field of a struct. A type says how it is made as Python itself is to have it, and
  taken from that, with what the field is told: an enum by its members, a frozen struct by its class, and a
  tuple or a frozenset of what is as Python has it. The rest, Python's converters do, as for C++.

- msgpack is written and read by the crate's `msgpack`, which depends on nothing: so by Rust alone, as by an
  extension, whose classes have the `__msgpack__` and `__from_msgpack__` which those of C++ have. The generated
  code implements its `Wire` for each struct, enum and union, and says of each whether it is written as a
  bundle, which the schema tells. It reads where C++ does: a struct's map in one pass, in whatever order, and a
  bundle's shared objects from where they are when first referred to.

- JSON is by [serde](https://serde.rs), with the crate's feature `json`: so the structs are also what a Rust
  program gives any other format of serde's. The generated code is within the crate's macro `json!`, which is
  of nothing without the feature, so that the crate still depends on nothing without it. It implements the
  crate's `Form` for each struct, enum and union, and serde's `Serialize` and `Deserialize` by that: not by
  serde's `derive`, as what the format has of a float which is not finite, or of bytes, it has wherever one is,
  as within a tuple. A plain union is read by the kind of value serde says is next, and of a string by which of
  its members reads it. serde_json is given a formatter which writes a float as Python does, so the text is
  that of Python and C++, though it need not be. What is rejected is said as serde says it.

- Arrow is by [arrow-rs](https://github.com/apache/arrow-rs), with the crate's feature `arrow`: of its crates
  for arrays alone, not of all of it, and of one major version, 59, as the arrays of two do not mix in a
  program. So what is made is a `RecordBatch`, which the rest of Rust's Arrow takes. The generated code says
  what each struct, enum and union is by the crate's macros `arrow_struct!`, `arrow_enum!` and `arrow_union!`,
  which are of nothing without the feature. Each type has a builder of its column, and a reader of one, of its
  own type: so nothing is found by name or cast as each row is held, or read.
- What an object shares is given its row before it is held, by first going through what it shares: so that the
  rows of each table are in the order in which Python has them, though the table of each class is built whole.
- An extension holds its classes in Arrow only if its crate has a feature `arrow`, and is built with it: as
  arrow-rs is much to build, and Python holds them otherwise. Tables go to and from Python as the capsules of
  the Arrow PyCapsule interface, which the extension makes itself, as that of C++ does: not by a crate which
  is tied to a version of pyo3.
- Two faults of arrow-rs are worked around, where tables go to and from Python: it does not say that the keys of
  a map which is a field are in order, and it takes the rows of a struct within a struct twice, where the outer
  is some of the rows of another, as when a table has been sliced.

## Python runtime

### Extensions

`dataclass-native generate nanobind` writes the headers and, for each schema module `pkg.mod`, the source of the
extension module `pkg._mod_native`, which binds the module's types with nanobind:

- A native class per struct, default-constructed, with a property per field, and `__msgpack__` and
  `__from_msgpack__`, which write and read it. A native enum per enum.
- `dataclass_native/python.hpp` converts the types of `types.hpp`: `Bytes` and `bytes`, the dates and times,
  `Shared<T>` (the Python object of its `T`, which it keeps alive, so sharing a value shares the object) and
  `Indirect<T>` (as its `T`). The standard containers use nanobind's own conversions.
- An extension imports those of the modules whose types it uses.
- `__schema__` gives, by name, a hash of each type's schema: its tag, and its fields and their types, or its
  members and their values. Not defaults, as Python sets every field of the objects it makes.
- `__fields__` gives, by the name of each struct and of each of its fields, a descriptor of the field, and
  `__maker__` what gives a class its `__new__`: see Binding. Neither need be there, as they are not in an
  extension built before there were any: the Python runtime then does itself what they would.

This is all that the Python runtime asks of an extension, whatever it is written in.

### Building

`find_package(dataclass_native CONFIG)`, with `dataclass_native_ROOT` from `dataclass-native cmake-dir`, provides
`dataclass_native_add_extensions(PACKAGES ... MODULES ...)`:

- It generates when CMake configures. The generator also writes `extensions.cmake`, listing the extensions and
  the schema files, so that changing a schema file configures, and so generates, again.
- It adds a nanobind module per extension, and installs each to its package's directory, which is where
  scikit-build-core takes the contents of a wheel from. `LIBRARY_DIRECTORY` builds them in place instead.

### Binding

- `@native` installs a `__new__`, which creates the native object and stores it on the instance as `__native__`:
  its handle. It also checks that the class is itself decorated, since a subclass has a native class of its own.
- A class is bound when first instantiated, not when defined. Schema modules therefore import without their
  extension, and a class's annotations may name classes defined after it. Binding finds the native class in
  `pkg._mod_native`, compares the hash of the class as it now is with that it was built from, and binds the
  classes its fields use.
- Each field becomes a data descriptor, getting and setting the handle's member. The stock dataclass `__init__`,
  `__eq__`, `__repr__`, `replace`, `fields` and `asdict` keep working: the frozen `__init__` uses
  `object.__setattr__`, which goes through data descriptors, as does setting a field of a class which is not
  frozen.
- The descriptors, and the `__new__`, are the extension's own, written in C++ in `python.hpp`, so that Python runs
  none of its own code to read a field or to make an object. A descriptor reads and sets, in the struct itself:
  a number, text, an enum's member, a tuple or frozenset of those, and a struct held by value. It sets a `Mapping`
  of them and a tuple of structs too, from a `dict` and from objects of exactly their class. For the rest, and for
  whatever it is given which is not exactly what it takes, it asks nanobind, and Python's converters where there
  is one: so what is rejected, and how, is as it was. An extension built before it had them is used with
  descriptors written in Python, which do the same.
- A default is not set where the struct already holds it. The struct which is generated has the defaults of its
  class, and the dataclass's own `__init__` sets every field, whether given or not: so of an object being made,
  each default would be converted and set though it is there already. When a class is bound, a native object is
  made and each of its fields read: where one is the class's default, the descriptor is told so, and then sets
  nothing when it is given that default and the struct's field is still what it is of a struct newly made. So it
  is right of an object which is not frozen, of which a field may be set back to its default: and of an extension
  built before a default was changed, of which that default is then set as before. Defaults are thus still not of
  the schema's hash. A default is told by which object it is: or by what it equals, if it is of a
  `default_factory`. One which is held by reference is not skipped, as it is which object it is that matters,
  unless it is None or holds nothing. The descriptors written in Python do not do this.
- A class which is not frozen is held by reference, by whatever holds it: natively a `dataclass_native::Mutable<A>`,
  a reference-counted pointer to it. So the object a field is read as is the object it was given, and what is set
  on it is seen by all which hold it. Copies of a struct share it, as a shallow copy does in Python. It is compared
  by value, has no hash, and may not be `Shared`. A class of either kind may hold one of the other.
- A frozen struct read from an object which is not frozen is a copy of the member, not a view of it, as the member
  may be set to another.
- The descriptor converts between Python's values and the extension's: a `@native` object and its handle, an enum's
  member and the native enum's, `tuple` and `list`, `frozenset` and `set`, `Mapping` and `dict`. A struct which is
  read is a view of the member, not a copy: it keeps the object holding it alive.
- An array is read as a numpy array of the native array's own memory, not a copy of it. It cannot be written
  to, and keeps that memory alive: a `dataclass_native::Array` shares what it holds, as a `Shared` does, so is
  neither copied with the struct holding it nor changed by that being given another. What it is made from is
  copied, once, and must be an array of exactly its type and number of dimensions. Natively its numbers are held
  with the last dimension varying fastest (numpy's C order), whatever the order of what it was made from.
- The array of a class which is not frozen may be written to: natively a `dataclass_native::MutableArray`. What
  Python writes to the array it read is written to the native array's memory, and so is seen by C++ and by the
  copies of the struct, which share it. It is still copied when given, so in a bound mode writing to the array
  which was given does not change the object, as it does a plain dataclass. Its size is fixed: for another, the
  field is set.
- In C++ an array is read as a `std::span` of its numbers, `*array`, so that what holds them need not be a
  `std::vector`.
- A class with arrays is given an `__eq__` and `__hash__` of its own, in every mode, as the dataclass's compare
  each field with `==`, which of two arrays gives an array. Arrays are equal which hold the same bits: so one of
  NaN equals itself, and 0.0 is not -0.0.
- It also checks what nanobind would let through: that a container is of its exact type (a `list` is not a
  `tuple`), and that a struct is exactly of its class.
- An enum may be given as a member or as a member's value, as `Side("buy")` takes it, but not by name. Within a
  union only a member will do: a value does not say which of the union's members it is of. A plain dataclass, in
  `pure` mode, holds the value it was given, which the serialisers write as its member.
- `__reduce__` and `__setstate__` are defined, as the default copy and pickle would copy the handle. They give what
  a plain dataclass gives, `(cls,)` and `{field: value}`, so a pickle made in one mode loads in any.
- `cls._from_native(handle)` wraps a native object without copying. `@native_function` is the way to call C++.
- A weak map from a shared handle to its Python object means a `Shared` field gives back the object it was given:
  `trade.counterparty is party`.
- An instance keeps, in its `__dict__`, what it was given for each field which holds anything by reference: a
  `Shared`, an object which is not frozen, or a class held by value which holds either. So those Python objects live
  as long as it does, as those a plain dataclass holds do, and with them whatever else they hold which is no field.
  What was made of no objects, as by `from_json`, keeps those first read. A frozen class's field which is a struct
  gives what is kept: the rest are read from the native object, whose handles find the objects kept.
- An instance without a handle keeps its fields in its `__dict__`, which the descriptors then use. That is an
  instance of an unbound subclass of a bound class, in `mixed` mode.

### Functions

`@native_function("pkg._ext")` marks a Python function as implemented by the function of its name in a hand-written
nanobind extension, so that C++ written against the generated structs is called with, and returns, `@native` objects.

- The Python signature is the declaration: type checkers and callers see an ordinary function. Its annotations are
  resolved as a field's are, and its arguments and result are converted by the converters fields use. So a struct is
  passed as its handle and a returned struct is wrapped, neither copied, and the checks are the same.
- It is bound when first called, as a class is when first instantiated: its module imports without the extension,
  which also lets code generation import it. Binding it binds the classes its signature uses.
- The body is the Python implementation. `pure` mode returns the function unchanged. `mixed` mode calls the body
  if the extension, the function, or the binding of a class it uses is missing, and `strict` mode then raises.
  Running the same tests in `pure` and `strict` modes therefore compares the two implementations.
- Only positional parameters are supported, each annotated, as is what it returns.
- Nothing checks that the C++ function's signature matches the Python one, until a call which nanobind rejects.
- A function of Rust is in the extension which holds the classes, `pkg._native`, as a class of pyo3 is of the
  extension it is built in: so that is what its `@native_function` names. `dataclass_native::python::function`
  adds it, as nanobind's `def` does one of C++: a plain function of up to 8 arguments, each of which, and what it
  gives, is a type which a field may be of, converted as a field is. So a frozen class is taken as its struct,
  which is copied, or as a `Shared` or a `Held` of it, which is not, and what is given is not copied. A `Result`
  it gives is raised if it is an error: as a `ValueError`, if not an exception of pyo3's. An argument it cannot
  take is a `TypeError`, as nanobind's is.

### pydantic dataclasses

`@native` may be applied above `pydantic.dataclasses.dataclass(frozen=True)`. pydantic then validates and converts
what an object is made from, before the native class checks it.

- pydantic sets an instance's `__dict__` once it has validated its fields, which bypasses the descriptors and
  discards the handle. So an instance of a bound class with no handle is given one, holding the fields in its
  `__dict__`, when a field is first read or the instance is given to a native field.
- The class's `__init__` does that as it returns, so that a value which pydantic accepts and the native class
  does not, e.g. an int too large for its field, is rejected when the object is made. For the instances which
  pydantic makes itself, such as those of a `TypeAdapter` or of a nested `dict`, it is rejected when a field is
  first read.
- A default given as a pydantic `Field()` is read from it.

## Limitations

- A field read goes through a descriptor, which is of the extension's own C++: about 25–40 ns for a number, text
  or an enum, 45–65 ns for a small tuple of them and 120–180 ns for a struct, against about 10–20 ns for a plain
  attribute. Constructing an object is two to five times as slow as a plain dataclass, each field set being
  converted and copied into the struct. A union, a tuple of fixed length, a container of enums or of structs which
  is read, and whatever is held by reference, is still converted by Python: which could move to C++ too.
- Reading a container converts all of it, each time, and a `Mapping` is read as a new `dict`: a `frozendict` as a
  new one of those, made of that `dict` by Python, so it is not read or set by the extension's descriptor alone.
- A field which is given a container which is not exactly its own, e.g. a `list` for a tuple or a `dict` for a
  `frozendict`, says what it is not: `Trade.tags cannot be ['a'], which is not a tuple`. It is Python's converter
  which says so, by what it raises, which the descriptor of either language reads. It is not said of a value
  within the one given.
- A datetime is stored as an instant, so is read back in UTC, whatever its timezone was.
- `vars(obj)` doesn't show the fields of a bound class.
- Only classes at the top level of a module are bound, and not dataclasses with slots.
- Free-threaded Python: native members have no locking.
- Using these types from other extension modules requires the same nanobind ABI.
- Generation imports the schema modules, so runs their code.
- Built and tested in CI with gcc on Linux, clang on macOS and Visual Studio on Windows, not elsewhere.
- An object which is not frozen, held more than once other than by `Shared` fields, is read back from msgpack or
  Arrow as an object for each time it was held. One which holds itself is not written, nor is one within more than
  256 others other than by `Shared` fields: and in a bound mode one which holds itself is never freed.
- Shared objects may be within one another however many times, as written and read. But in a bound mode very many,
  each holding the next, are freed by as many nested calls, which may exhaust the stack: tens of thousands did, of
  a stack of 8 MB.
- Containers are immutable whatever holds them: a tuple, frozenset or Mapping is set whole. Lists which change in
  place would be views of the native container, not Python's `list`.

## Phases

1. **Done:** schema model, introspection, C++ header generation, `@native` with its modes, CLI.
2. **Done:** nanobind extensions, the descriptor runtime, the schema-hash check, the CMake package, and
   `@native_function`.
3. **Done:** the written wire format specification, the pure-Python msgpack codec, `Reflect<T>` and the C++
   msgpack driver.
4. **Done:** the Arrow layout, its Python implementation with pyarrow, which also writes Parquet, and Arrow in
   C++. Parquet from C++ alone needs an Arrow library, which is not a dependency: the parquet example links
   Arrow C++.
5. Rust, for what is written in it to use the classes which Python has: analytics, say. **Done:** structs, enums
   and their defaults, generated as modules which cargo compiles, with a crate of the types they use which
   depends on nothing; and Python's objects stored in the structs, as they are in those of C++, by an extension
   generated for pyo3, with arrays which share their numbers with numpy; and functions written in Rust,
   called as those of C++ are, and fields read and set by descriptors of the extension's own, as those of
   C++ are; and msgpack, JSON by serde, and Arrow by arrow-rs. Parquet from Rust alone needs arrow-rs's
   `parquet`, which is not a dependency: the parquet-rust example uses it. The functions-rust example is an
   extension built with maturin, whose `build.rs` generates the Rust when it is built.
6. **Done:** classes which are not frozen, whose fields may be set, held by reference, and whose arrays may be
   written to. To come: lists.
7. JSON. The aim is that pydantic's `TypeAdapter` reads what this writes, and this reads what it writes: not that
   the two write the same. **Done**, in Python and in C++, as [JSON_FORMAT.md](JSON_FORMAT.md) has it.

   **Done:** what Python holds itself, as it does every object in `pure` mode, is written and read by
   pydantic-core where pydantic is installed, which is not a dependency: some three times faster for a class,
   and up to ten for a value. It is given a schema made from the description of the type, one to write by and
   one to read by, so the format is this one's, not that of a `TypeAdapter`:
   - pydantic does not validate what it writes: it would write `None` as `null` in any field, and a value of
     another type as whatever that is, with at most a warning. So each value is first checked to be of its
     type, by a function which pydantic calls: of a tuple, for all of its elements at once where their types
     alone say. A union of pydantic's writes what none of its members does as whatever it is, so a
     discriminated union is not written as one, and a plain union has a last member which takes such a value
     and has what was written discarded.
   - What pydantic has no equal of, or writes otherwise, is written and read by the Python codec's own
     functions, within what pydantic does: a `Decimal`, `bytes`, a `Float32`, an array, a key which is not a
     string, a timedelta which is read, and a plain union of a float and what is written as an integer.
   - If pydantic refuses a value or data, the Python codec is then given it: which says why, as before, or
     writes or reads what pydantic could not. So the Python codec is still the reference, and what is
     refused is the same, but for what [JSON_FORMAT.md](JSON_FORMAT.md) says pydantic reads otherwise.
   - A class is made by pydantic as dataclasses make it, with its defaults and its `__post_init__`. One which
     is bound to a native class, or which validates, or has a field it is not made from, is left to the
     Python codec, as is a type which holds one.
8. More types, each in every layer: the schema, C++, msgpack and Arrow. To revisit:
   - **Done:** `Decimal`, as Arrow's `decimal128`, its scale declared on the field. To come, if wanted: more than
     18 digits, and the digits pydantic's `max_digits` gives as the precision of the Arrow column.
   - **Done:** `UUID`, as 16 bytes. A plain union cannot hold both one and `bytes`, as both are written as binary.
   - **Done:** a datetime with no timezone, `NaiveDatetime`, as distinct from the instant a `datetime` is.
   - **Done:** arrays of numbers which are not copied when read, e.g. a curve as a numpy array of the C++
     storage, of any known number of dimensions. To come, if wanted: arrays within containers.

   Where pydantic already has a way to say these, it is taken too: `decimal_places` for a `Decimal`'s scale, and
   `NaiveDatetime`.

## Open questions

- Should the namespace include the module (`pkg::mod`, current) or only the package?
- When generating from explicit modules, all their dependency modules are generated too. Is a `--no-deps` option
  needed for dependencies generated by another project?
- Should what this has in common with [pypersistable](https://github.com/nickyoung-github/pypersistable) be a
  package of its own? Both map Python types to Arrow. `DiscriminatedUnion`, `Shared` and `frozendict` now are, in
  [pydantic-addons](https://github.com/nickyoung-github/pydantic-addons), which does not depend on pydantic: it tells
  pydantic, if that is installed, to write a `DiscriminatedUnion` as this does, by the same tags. A class's tag
  from `@native(tag=...)` is given to it too, and the sizes of int and float, and `NaiveDatetime`, say theirs.
- Should `arrow.hpp` use nanoarrow after all, at least to read? It would check that the tables given are valid
  Arrow, which ours trusts, read more layouts natively (large strings), and replace about a fifth of the file: the
  ownership and buffers, not the mapping of our types. Against that, it is a C source which every extension would
  compile, and the headers would no longer depend on nothing. To revisit if tables which are not trusted must be
  read.
