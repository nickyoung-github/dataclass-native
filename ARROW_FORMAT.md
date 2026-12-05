# dataclass-native: Arrow and Parquet layout

How objects of a `@native` class are held in [Arrow](https://arrow.apache.org/docs/format/Columnar.html) tables,
and in the Parquet files of those tables. There are three implementations, in Python, in C++ and in Rust. The
Python one is the reference: where this document and it disagree, one of them has a bug. What is asked of them is
that each reads the tables which any of them makes.

The objects of a class are a table: a row for each object, and a column for each field. A reader is given the class
it is to read.

## Types

| Type | Arrow type |
|---|---|
| `bool` | `bool` |
| `int`, and the sized ints | `int64`, and `int8` ... `uint64` |
| `float`, `Float32` | `float64`, `float32` |
| `str` | `string` |
| `bytes`, `tuple[UInt8, ...]` | `binary` |
| `datetime.date` | `date32` |
| `datetime.time` | `time64[us]` |
| `datetime.datetime` | `timestamp[us, UTC]` |
| `NaiveDatetime` | `timestamp[us]`, of no timezone |
| `datetime.timedelta` | `duration[us]` |
| `uuid.UUID` | `arrow.uuid`, which is stored as `fixed_size_binary[16]` |
| `Decimal` | `decimal128(18, places)` |
| an enum | `dictionary<int32, string>`: the member's name |
| `X \| None` | as `X`, null for `None` |
| `tuple[X, ...]` | `list<X>` |
| a numpy array of numbers, of one dimension | as the `tuple` of its numbers: `list<X>`, or `binary` if they are `uint8` |
| one of more dimensions | `struct<data, shape: fixed_size_list<int32>[N]>`: `data` is its numbers as those of one dimension are, the last dimension varying fastest. As `arrow.variable_shape_tensor` is stored |
| `frozenset[K]` | `list<K>`, in ascending order |
| `tuple[A, B]` | `struct<0: A, 1: B>` |
| `Mapping[K, V]` | `map<K, V>`, in ascending order of key |
| a `@native` class | `struct`, of a field for each of its fields |
| `A \| B`, `DiscriminatedUnion[A, B]` | `struct`, of a field for each member: see [Unions](#unions) |
| `Shared[A]` | `uint32`: see [Shared objects](#shared-objects) |

Details:

- **Null.** No field is declared as not null. A value is null only where its type has `None`, and a reader rejects
  a null elsewhere.
- **Order** of a set's elements and a map's keys is as in [WIRE_FORMAT.md](WIRE_FORMAT.md): enums by the value of
  their members, not by name.
- **Enums.** Which names an enum's dictionary holds, and in what order, is not specified: only the name each value
  refers to.
- **Metadata.** A table's schema has `dataclass_native:tag`, the tag of the class its rows are of.
- **A class which holds itself**, such as a tree whose nodes hold nodes, cannot be written: an Arrow type cannot
  contain itself. A class may hold its own class through a `Shared` field.

## Unions

A union is a struct with a field for each of its members, exactly one of which is not null. Where the union's
type has `None`, the struct itself is null for `None`.

Arrow has a union type, but Parquet has not, and few tools read Arrow's. A struct is read by all of them.

A member's field is named by its tag, as in a discriminated union when written as msgpack: for a class its tag,
for an enum `module.QualName`, and for the rest `bool`, `int`, `int8` ... `uint64`, `float`, `float32`, `str`,
`bytes`, `date`, `time`, `datetime`, `naivedatetime`, `timedelta`, `uuid` and `decimal`. A member which has no tag, as it is not allowed in a
discriminated union, is named `array` if it is a tuple or a frozenset, `map` if a `Mapping`, and `bytes` if a
`tuple[UInt8, ...]`, which is held as `bytes` is.

A plain union and a discriminated union are held alike: the field which is not null says which member it is.

## Shared objects

Besides the table of the objects themselves, the **root**, there is a table for each class which they may share,
however deeply. Which classes those are is known from the schema, so each has a table even when it has no rows.

- A `Shared[A]` field is the row, in the table of `A`, of the object it shares. Its field has the metadata
  `dataclass_native:shared`, which is the tag of `A`.
- An object is a row once however many fields share it, across all the rows of the root. Objects are the same by
  identity, not by value. Reading gives back one object for each row, so what was shared still is.
- A shared object's own `Shared` fields are rows too, of any of the tables, its own included.
- One of a class which is not frozen is shared likewise. It may have been set to hold itself, directly or through
  others: it is then not written, as it could not be read.
- A root object is not a row of its class's shared table, even if that class is shared elsewhere: the root is a
  table of its own.
- `Shared[A | B]` is a union as any other: a struct of a row in the table of `A` and one in the table of `B`, of
  which one is not null.
- Rows are in the order in which their objects are first met, in writing the root, row by row and fields in order,
  and then each shared object in the order met: so what an object shares follows what was met before it.

This is how a database holds them: a shared object is a row of its own table, and a field which shares it is a
foreign key.

In Python the tables are an `ArrowTables`: `root`, and `shared`, the other tables by tag. They are what the methods
of pydantic-addons' `HeldInArrow` give and take, which every `@native` class has.

A reader may be given objects which have already been made of rows of the shared tables, as `from_arrow` is by its
`shared`: by tag, each where its row is. One given is the object of its row, which is not read. So the objects of a
table may be read once, as those of a root, and given to whatever reads the tables which refer to them: and a shared
table may be left out, if the object of each of its rows which is referred to is given.

## Parquet

Each table is a file, written by pyarrow, in one directory:

```
trades/
  root.parquet
  shared/
    party.v1.parquet
    schemas.common.Fund.parquet
```

A shared table's file is named by its tag, percent-encoded but for letters, digits and `-._~`.

A class with no fields cannot be written as Parquet, where it is a field of another: Parquet has no struct without
fields.

## Reading

- A field which has no column takes its default. If it has none, the table is rejected.
- A column which is not a field is ignored, and columns may be in any order. The same holds for the fields of a
  struct.
- An enum's names may be in a dictionary or not, and a string or binary may be of the large kind.
- A reference to a table or a row which is not there is rejected, as is an object which refers to itself, directly
  or through others.

## In C++

`dataclass_native/arrow.hpp` builds and reads the tables as the
[Arrow C data interface](https://arrow.apache.org/docs/format/CDataInterface.html) has them, which any Arrow
library imports and exports without copying. It needs no Arrow library itself.

- What it builds is as above, with every member's name in an enum's dictionary, in the order of the members.
- It reads the layout above, with columns in any order, missing or added. It does not read the variations which
  the Python implementation allows, such as an enum's names which are not in a dictionary of `int32`, or a large
  list: from Python, such tables are read by the Python implementation instead.
- It does not check that the tables it is given are valid Arrow.

## In Rust

The crate's `arrow`, with its feature of that name, builds and reads the tables as the arrays of
[arrow-rs](https://github.com/apache/arrow-rs): so they are what the rest of Rust's Arrow takes, as its Parquet.

- What it builds is as above, with every member's name in an enum's dictionary, in the order of the members, as
  C++ builds.
- It reads what C++ reads, and not the variations which the Python implementation allows: from Python, such
  tables are read by the Python implementation instead.
- With Python it exchanges them as the Arrow PyCapsule interface has them, without copying.

## Not decided

- Holding a class which holds itself, as rows which refer to rows of its own table.
- Writing a table in batches, and appending to Parquet files.
