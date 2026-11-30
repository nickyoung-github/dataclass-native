# dataclass-native: JSON format

How a value of a schema type is written as JSON. The aim is that [pydantic](https://docs.pydantic.dev) reads what
this writes, and that this reads what pydantic writes: not that the two write the same text. Python, C++ and
Rust implement it, Rust by [serde](https://serde.rs). What is asked of them is likewise that each reads what the
others write: they do also write the same text as each other, but need not. The Python one is the reference:
where this document and it disagree, one of them has a bug.

Where pydantic is installed, it is also what writes and reads the objects which Python holds itself, as it does
every object in `pure` mode: several times faster than the Python does, and as this document has it, but for
what is said of it below. It is given a schema made from the type, not the one a `TypeAdapter` would make. The
Python still says why a value or data is refused, and writes and reads what pydantic has no equal of.

A reader is given the type it is to read, as with [msgpack](WIRE_FORMAT.md).

## Values

| Type | Written as |
|---|---|
| `bool` | `true` or `false` |
| `int` and the sized ints | a number, with no fraction or exponent |
| `float` | a number, with a fraction or an exponent: `1.0`. One which is not finite, a string: `"NaN"`, `"Infinity"` or `"-Infinity"` |
| `str` | a string |
| `bytes`, `tuple[UInt8, ...]` | a string: base64, of the alphabet which is safe in a URL (`-` and `_`), padded with `=` |
| `datetime.date` | a string: `"2026-01-02"` |
| `datetime.time` | a string: `"03:04:05"`, or `"03:04:05.000006"` if it has microseconds |
| `datetime.datetime` | a string, in UTC: `"2026-01-02T03:04:05Z"`, or `"2026-01-02T03:04:05.000006Z"` |
| `NaiveDatetime` | a string, as a `datetime` with no `Z`: `"2026-01-02T03:04:05"` |
| `datetime.timedelta` | a string: an ISO 8601 duration of days, hours, minutes and seconds, as `"P1DT2H3M4.000005S"`, `"-PT0.000001S"` or `"PT0S"` |
| `uuid.UUID` | a string: `"12345678-1234-5678-1234-567812345678"` |
| `Decimal` | a string: its digits, with a point before its decimal places, as `"-1.50"` |
| an enum | the member's value, if every member's is a `str` or an `int` and they differ as text. Else the member's name |
| `X \| None` | `null`, or `X` |
| `tuple[X, ...]` | an array |
| `tuple[A, B]` | an array, of as many elements as the tuple has |
| `frozenset[K]` | an array, in ascending order |
| `Mapping[K, V]` | an object, in ascending order of key. A key is the string it is written as, or which holds the text of its number or `bool`: `{"1": ...}`, `{"2026-01-02": ...}` |
| a numpy array of numbers, of one dimension | as the `tuple` of its numbers: an array, or base64 if they are `uint8` |
| one of more dimensions | an array of two: its shape, an array of the size of each dimension, then its numbers as those of one dimension are, the last dimension varying fastest |
| a `@native` class | an object of its fields, by name, in order: every field, even if it has its default |
| `A \| B` (plain union) | the member, as itself |
| `DiscriminatedUnion[A, B]` | `{"t": tag, "v": value}`, the tags being those of [msgpack](WIRE_FORMAT.md) |
| `Shared[A]` | as `A`: see below |

It is written as UTF-8, with no spaces between its tokens: `to_json` gives `bytes`. A float is written as Python
writes one: in the fewest digits which read back as it, in full from `0.0001` to `1000000000000000.0` and with an
exponent beyond, as `1e-05` and `1e+16`. A `Float32` is written as the `float` of the same value.

pydantic writes a float as it does, which is `0.00001` where Python writes `1e-05`, and a timedelta of a year or
more with its years, as `"P1Y35D"`: each of which the others read.

For example, `Money(1.5, Currency.EUR)`, whose currencies are numbered, is `{"amount":1.5,"currency":2}`.

## Unions

No two members of a plain union may be written as the same kind of JSON value, as what is read could then be
either. A schema with such a union cannot be written as JSON: the error says to use a `DiscriminatedUnion`. This
is stricter than msgpack, which has more kinds of value. In JSON:

- A `str`, `bytes` and an enum of strings may each be any string, so none may be with another member which is
  written as a string.
- A date, a time, a datetime, a `NaiveDatetime`, a timedelta, a UUID and a Decimal are each a string of their own
  form, so they may be with each other: `datetime | NaiveDatetime`, `UUID | date`.
- An `int` and a `float` differ, as a float is always written with a fraction or an exponent. An enum of ints is a
  number, so may not be with an `int`.
- Two classes are both objects, as are a class and a `Mapping`, and two tuples are both arrays.
- A float which is not finite is not written in a union which has a `str`, `bytes` or an enum of strings.

## Shared objects

A `Shared` field is written as the object it holds, wherever it is held. So an object which is shared is written
once for each field which holds it, and is read back as an object for each: that it was shared is lost. This is
unlike msgpack and Arrow, which write it once and refer to it, and is so that pydantic reads it.

So `Shared[A | B]` is a plain union of two classes, which cannot be told apart: it cannot be written. A
`Shared[DiscriminatedUnion[A, B]]` can, as `{"t": tag, "v": object}`, and is what the error says to use.

## Objects which are not frozen

One which holds itself, as only an object which is not frozen may, is not written, nor is one within more than 256
others.

## Reading

- A field which is not in a class's object takes its default. If it has none, the data is rejected.
- An entry of a class's object which is not one of its fields is ignored. So a field may be added, given a
  default, or removed, and old and new readers each read what the other wrote.
- The entries of an object may be in any order. One with a key twice is rejected, where the key is a field's or
  the object is a `Mapping`: elsewhere, such as within an entry which is ignored, a reader may not notice.
- A `float` is read from a number of either kind, as another writer may write `1.0` as `1`. An `int` is not read
  from a number with a fraction or an exponent, nor either from a string, but for a float which is not finite.
- A number too great to be a `float`, or a `Float32`, is rejected, and one too small to be is nought. `-0` with no
  fraction is the integer nought, so is read as `0.0`.
- A string with half of a character, as the escape `\ud83d` with no other after it, is rejected.
- An integer outside the range of its type is rejected, as is an enum's value which is not a member's.
- `NaN` and `Infinity` are not JSON, so are rejected where they are not in a string.
- `bytes` are read from base64 of either alphabet.
- A datetime is read with any offset, `Z` or `+01:00`, and is then in UTC: it is an instant. One with no offset is
  rejected, as one with an offset is for a `NaiveDatetime`. A date and its time are separated by `T`. Hours are
  to 23, minutes and seconds to 59, and the datetime is of the years 1 to 9999 in UTC.
- A timedelta may also have years, each of 365 days, as pydantic writes one of a year or more: `"P1Y35D"`.
- A Decimal is read as in msgpack: from digits alone, of up to 18 in all, of other decimal places than the
  field's if no digit but a zero is lost.
- An array of a `frozenset` with an element twice is rejected, and the elements may be in any order.

Rust reads as serde does, which is otherwise of what none of them writes: `-0` is not an integer to it, and is
the float `-0.0`; and the text of a number which is a key may have no spaces about it, as Python allows.

pydantic likewise reads as it does: of a key which is twice in an object, the last; and it does not notice `NaN`
or `Infinity` within an entry which is ignored.

## With pydantic

Written by this, and read by pydantic's `TypeAdapter` of the same type, or the reverse:

- `bytes` need `ser_json_bytes="base64"` and `val_json_bytes="base64"`, as pydantic's default is to write them as
  text.
- A float which is not finite needs `ser_json_inf_nan="strings"`, as pydantic's default is to write `null`.
- A `DiscriminatedUnion` is [pydantic-addons](https://github.com/nickyoung-github/pydantic-addons)', which
  tells pydantic to write and read it as `{"t": ..., "v": ...}`, with these tags.
- pydantic writes a `tuple[UInt8, ...]` as an array of numbers, so of that neither reads the other's. Nor does
  pydantic read a numpy array.
- pydantic does not read an object whose keys are of an enum of ints, though it writes one as this does.
- pydantic reads a datetime with the offset it was written with, and this reads it as UTC: they are equal.

This is of a `TypeAdapter` of your own. None of it is so of what this writes and reads by pydantic itself, which
is this format.

## Not decided

- Whether a `Shared` object may instead be written once, with what shares it referring to it, as in msgpack: which
  would keep that it is shared, but which pydantic would not read.
