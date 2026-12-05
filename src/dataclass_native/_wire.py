"""
Reads and writes values of the schema's types as msgpack, in the wire format of WIRE_FORMAT.md.

write() and read() are the reference implementation of that format, in Python alone: they get and set the fields of
@native objects as any Python code does, so work in every mode. to_msgpack() and from_msgpack() use them, unless the
object is stored natively: then the C++ of dataclass_native/msgpack.hpp writes and reads the native object itself.
"""

import datetime as dt
import decimal
import math
import re
import struct
import sys
import uuid
from collections.abc import Callable, Mapping
from typing import Any, overload
from weakref import WeakKeyDictionary

from pydantic_addons import frozendict

from . import _msgpack as m
from . import schema as s
from ._mode import Mode, mode
from ._native import is_native, native_info
from .introspect import _tag, describe, resolve, walk

REF = 1
"""The extension type of a reference to a shared object: the index of its table, and its row in it"""
TIMESTAMP = -1

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
_EPOCH_DAY = dt.date(1970, 1, 1).toordinal()
# What a Decimal is written as: digits, with no exponent
_DECIMAL = re.compile(r"-?[0-9]+(\.[0-9]+)?", re.ASCII)
# Of a datetime with no timezone
_LOCAL_EPOCH = dt.datetime(1970, 1, 1)
_MICROSECOND = dt.timedelta(microseconds=1)
_SECOND = dt.timedelta(seconds=1)
_DAY_MICROSECONDS = 86_400_000_000
# As deeply as what is read may be nested
_MAX_DEPTH = 256
# How many shared objects one is read within, before it is read first: so that reading is not too deeply nested
_MAX_SHARED = 64
_BYTE = s.Int(8, signed=False)


class _Invalid(Exception):
    """A value is not of the type being written, or what is being read is not that type as written"""


class _Writer:
    """The shared objects of what is being written"""

    def __init__(self):
        self.tables: dict[str, list[bytes]] = {}
        """By tag, in the order first used: the objects, as written"""
        self.references: dict[int, int] = {}
        """By id of a shared object, which of the shared objects it is"""
        self.shared: list[tuple[Any, _Encode, tuple[int, int]]] = []
        """The shared objects, in the order met: each with what writes it, and its reference. Kept, so that no other
        object comes to have an id of theirs"""
        self.writing: int | None = None
        """Which of them is being written, if one is"""
        self.holds: list[tuple[int, int]] = []
        """Each pair of them of which the first holds the second"""
        self.depth = 0
        """How many objects which are not frozen what is being written is within"""


class _Reader:
    """The shared objects of what is being read"""

    def __init__(self, tables: list[tuple[str, list[Any]]]):
        self.tables = tables
        self.objects: dict[tuple[int, int], Any] = {}
        """By reference, the objects read so far: _READING while one is being read"""
        self.depth = 0
        """How many shared objects what is being read is within"""


_READING = object()


class _Deep(Exception):
    """A shared object is within too many others to be read within them: it is to be read first, by read"""

    def __init__(self, reference: tuple[Any, ...], read: Callable[[], Any]):
        self.reference = reference
        self.read = read


def _shallowly[T](read: Callable[[], T]) -> T:
    """What read gives, however many shared objects are within one another: each which is within too many is read
    first, and then what was reading it again"""
    first: list[_Deep] = []
    while True:
        try:
            if not first:
                return read()
            first[-1].read()
            first.pop()
        except _Deep as deep:
            # Met again in reading itself: it shares itself, which no object written could
            if any(deep.reference == other.reference for other in first):
                raise _Invalid from None
            first.append(deep)


type _Encode = Callable[[Any, bytearray, _Writer], None]
type _Decode = Callable[[Any, _Reader], Any]


@overload
def from_msgpack[T](tp: type[T], data: bytes) -> T: ...


@overload
def from_msgpack(tp: Any, data: bytes) -> Any: ...


def to_msgpack(value: Any, tp: Any = None) -> bytes:
    """
    A value as msgpack, in the wire format. An object stored natively is written natively.

    :param tp: Its type, if not a @native class: any type a field may have, e.g. tuple[Trade, ...]
    """
    cls = type(value)
    native = _native_class(cls) if tp in (None, cls) else None
    # Which an extension need not write itself: then Python does
    if native is not None and hasattr(native, "__msgpack__"):
        from ._runtime import native_object

        return native_object(value).__msgpack__()
    return write(value, tp)


def from_msgpack(tp: Any, data: bytes) -> Any:
    """
    The value of a type, read from msgpack in the wire format. Raises ValueError if the data is not that.

    :param tp: A @native class, or any type a field may have
    """
    native = _native_class(tp)
    # A pydantic dataclass is made in Python, so that pydantic validates it
    if (
        native is not None
        and hasattr(native, "__from_msgpack__")
        and not _codec(tp).validated
    ):
        from ._runtime import wrap

        return wrap(tp, native.__from_msgpack__(bytes(data)))
    return read(tp, data)


def _native_class(cls: Any) -> type | None:
    """The native class of a @native class which is bound to one"""
    if mode() is Mode.PURE or not (isinstance(cls, type) and is_native(cls)):
        return None
    from ._runtime import bind

    return bind(cls, required=mode() is Mode.STRICT)


def write(value: Any, tp: Any = None) -> bytes:
    """As to_msgpack, in Python alone"""
    encode, _, bundled = _root(type(value) if tp is None else tp)
    writer = _Writer()
    root = bytearray()
    try:
        encode(value, root, writer)
    except _Invalid:
        raise TypeError(
            f"{value!r} cannot be written as {_name(tp or type(value))}"
        ) from None
    if not bundled:
        return bytes(root)

    # Each shared object after what first met it, not within it: so however many are within one another
    for index, (shared, encode, (table, row)) in enumerate(writer.shared):
        writer.writing = index
        written = bytearray()
        encode(shared, written, writer)
        list(writer.tables.values())[table][row] = bytes(written)
    if _looped(len(writer.shared), writer.holds):
        raise ValueError("An object which holds itself cannot be written")

    out = bytearray()
    m.pack_map(out, 2)
    m.pack_str(out, "root")
    out += root
    m.pack_str(out, "shared")
    m.pack_array(out, len(writer.tables))
    for tag, rows in writer.tables.items():
        m.pack_array(out, 2)
        m.pack_str(out, tag)
        m.pack_array(out, len(rows))
        for row in rows:
            out += row
    return bytes(out)


def read(tp: Any, data: bytes) -> Any:
    """As from_msgpack, in Python alone"""
    _, decode, bundled = _root(tp)
    wire = m.unpack(data)
    reader = _Reader([])
    try:
        if bundled:
            wire, reader = _unbundle(wire)
        return _shallowly(lambda: decode(wire, reader))
    except _Invalid:
        raise ValueError(
            f"The data is not a {_name(tp)}, as written: {_brief(wire)}"
        ) from None


def _name(tp: Any) -> str:
    return tp.__qualname__ if isinstance(tp, type) else str(tp)


def _brief(wire: Any) -> str:
    text = repr(wire)
    return text if len(text) <= 80 else f"{text[:77]}..."


def _looped(count: int, holds: list[tuple[int, int]]) -> bool:
    """Whether any of a number of objects holds itself, directly or through others, given each pair of them of which
    the first holds the second: as only an object which is not frozen may"""
    held: list[list[int]] = [[] for _ in range(count)]
    holders = [0] * count
    for holder, shared in holds:
        held[holder].append(shared)
        holders[shared] += 1
    # Those which nothing holds, then those held only by them, and so on: which leaves those which hold themselves
    free = [index for index in range(count) if not holders[index]]
    for index in free:
        for shared in held[index]:
            holders[shared] -= 1
            if not holders[shared]:
                free.append(shared)
    return len(free) < count


def _unbundle(wire: Any) -> tuple[Any, _Reader]:
    if (
        type(wire) is not dict
        or "root" not in wire
        or type(wire.get("shared")) is not list
    ):
        raise _Invalid
    tables = []
    for table in wire["shared"]:
        if type(table) is not list or len(table) != 2:
            raise _Invalid
        tag, rows = table
        if type(tag) is not str or type(rows) is not list:
            raise _Invalid
        tables.append((tag, rows))
    return wire["root"], _Reader(tables)


def _root(tp: Any) -> tuple[_Encode, _Decode, bool]:
    """To write and to read a type, and whether it is written as a bundle: with the objects it shares"""
    if isinstance(tp, type) and is_native(tp):
        codec = _codec(tp)
        return codec.encode, codec.decode, codec.bundled
    t = resolve(tp, _name(tp))
    return _encoder(t), _decoder(t), _reaches(t, set())


def _reaches(t: s.Type, classes: set[type]) -> bool:
    """Whether a value of the type may hold, however deeply, a Shared one: adds the classes it may hold to classes"""
    shared = False
    for inner in walk(t):
        if isinstance(inner, s.Shared):
            shared = True
        if isinstance(inner, s.StructRef) and inner.cls not in classes:
            classes.add(inner.cls)
            struct = describe(inner.cls)
            assert isinstance(struct, s.Struct)
            for f in struct.fields:
                shared |= _reaches(f.type, classes)
    return shared


class _Codec:
    """Writes and reads a struct"""

    def __init__(self, cls: type):
        struct = describe(cls)
        assert isinstance(struct, s.Struct)
        self.cls = cls
        self.tag = struct.tag
        classes: set[type] = set()
        self.bundled = _reaches(struct.ref, classes)
        self.validated = any(hasattr(c, "__pydantic_validator__") for c in classes)
        """Whether it, or a class it may hold, is a pydantic dataclass"""
        self.header = _packed(m.pack_map, len(struct.fields))
        # Of each field: its name, that as written, and how to write and read it
        self.fields = [
            (f.name, _packed(m.pack_str, f.name), _encoder(f.type), _decoder(f.type))
            for f in struct.fields
        ]

    def encode(self, value: Any, out: bytearray, writer: _Writer):
        # Exactly, as a subclass is another struct
        if type(value) is not self.cls:
            raise _Invalid
        out += self.header
        for name, key, encode, _ in self.fields:
            out += key
            item = getattr(value, name)
            try:
                encode(item, out, writer)
            except _Invalid:
                raise TypeError(
                    f"{self.cls.__qualname__}.{name} cannot be {item!r}"
                ) from None

    def decode(self, wire: Any, reader: _Reader) -> Any:
        if type(wire) is not dict:
            raise _Invalid
        # Those written: one which is not takes its default, and one which is not a field is ignored
        fields = {}
        for name, _, _, decode in self.fields:
            if name in wire:
                try:
                    fields[name] = decode(wire[name], reader)
                except _Invalid:
                    raise ValueError(
                        f"{self.cls.__qualname__}.{name} cannot be read from {_brief(wire[name])}"
                    ) from None
        try:
            return self.cls(**fields)
        except TypeError as e:
            # A field with no default was not written, or a native field rejects what was
            raise ValueError(f"{self.cls.__qualname__} cannot be read: {e}") from None


_codecs: WeakKeyDictionary[type, _Codec] = WeakKeyDictionary()


def _codec(cls: type) -> _Codec:
    try:
        return _codecs[cls]
    except KeyError:
        codec = _codecs[cls] = _Codec(cls)
        return codec


def _packed(pack: Callable[[bytearray, Any], None], value: Any) -> bytes:
    out = bytearray()
    pack(out, value)
    return bytes(out)


def _struct_class(t: s.Type) -> type | None:
    match t:
        case (
            s.StructRef(cls=cls)
            | s.Shared(s.StructRef(cls=cls))
            | s.Indirect(s.StructRef(cls=cls))
        ):
            return cls
        case _:
            return None


def _order(t: s.Type) -> Callable[[Any], Any] | None:
    """The key by which the elements of a set, or the keys of a map, are ordered when written"""
    if not isinstance(t, s.EnumRef):
        # As they are natively: numbers and times by value, str by code point and bytes by byte
        return None
    enum = describe(t.cls)
    assert isinstance(enum, s.Enum)
    order = {member.name: member.value for member in enum.members}
    return {
        value: order[member.name] for value, member in s.enum_members(t.cls).items()
    }.__getitem__


def _ordered(values: Any, key: Callable[[Any], Any] | None) -> list[Any]:
    try:
        ordered = sorted(values, key=key)
    except (TypeError, KeyError):
        # Not all of the type, so they have no order
        raise _Invalid from None
    if key and len({key(value) for value in ordered}) < len(ordered):
        # An enum's member, and its value too
        raise _Invalid
    return ordered


# Each size of an array's shape
_SHAPE = s.Sequence(s.Int(64, signed=False))


def _numbers(t: s.Array) -> Callable[[Any], tuple[Any, ...]]:
    """Gives the numbers of an array of the type, the last of its dimensions varying fastest: it is written as the
    tuple of them is, after its shape if it is of more than one dimension"""
    np = sys.modules["numpy"]
    dtype = np.dtype(t.dtype)

    def numbers(value: Any) -> tuple[Any, ...]:
        if (
            type(value) is not np.ndarray
            or value.dtype != dtype
            or value.ndim != t.dimensions
        ):
            raise _Invalid
        return tuple(value.ravel().tolist())

    return numbers


def _array(t: s.Array) -> Callable[..., Any]:
    """Gives the array of the type which holds some numbers, of a shape if it is of more than one dimension: one
    which can be written to only if the type's can, as natively"""
    np = sys.modules["numpy"]
    dtype = np.dtype(t.dtype)

    def array(numbers: tuple[Any, ...], shape: tuple[int, ...] | None = None) -> Any:
        value = np.array(numbers, dtype)
        if shape is not None:
            if (
                len(shape) != t.dimensions
                or min(shape) < 0
                or math.prod(shape) != len(numbers)
            ):
                raise _Invalid
            value = value.reshape(shape)
        value.flags.writeable = t.writeable
        return value

    return array


def _exactly(typ: type, pack: Callable[[bytearray, Any], None]) -> _Encode:
    def encode(value: Any, out: bytearray, writer: _Writer):
        if type(value) is not typ:
            raise _Invalid
        pack(out, value)

    return encode


def _encoder(t: s.Type) -> _Encode:
    """Writes a value of the type, raising _Invalid if it is not one"""
    if cls := _struct_class(t):
        if isinstance(t, s.StructRef) and t.mutable:

            def nested(value: Any, out: bytearray, writer: _Writer):
                # Which only an object that is not frozen may do
                if writer.depth == _MAX_DEPTH:
                    raise ValueError(
                        "An object which holds itself, or is too deeply nested, cannot be written"
                    )
                writer.depth += 1
                _codec(cls).encode(value, out, writer)
                writer.depth -= 1

            return nested

        if not isinstance(t, s.Shared):
            # Its codec is found when used, not now, as the type may be recursive
            return lambda value, out, writer: _codec(cls).encode(value, out, writer)

        def share(value: Any, out: bytearray, writer: _Writer):
            codec = _codec(cls)
            if type(value) is not cls:
                raise _Invalid
            index = writer.references.get(id(value))
            if index is None:
                # Its row is taken now, and it is written once what met it has been
                rows = writer.tables.setdefault(codec.tag, [])
                reference = (list(writer.tables).index(codec.tag), len(rows))
                rows.append(b"")
                index = writer.references[id(value)] = len(writer.shared)
                writer.shared.append((value, codec.encode, reference))
            if writer.writing is not None:
                writer.holds.append((writer.writing, index))
            m.pack_ext(out, REF, struct.pack(">II", *writer.shared[index][2]))

        return share

    match t:
        case s.Bool():
            return _exactly(bool, m.pack_bool)

        case s.Int(min=low, max=high):

            def integer(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not int or not low <= value <= high:
                    raise _Invalid
                m.pack_int(out, value)

            return integer

        case s.Float(bits=bits):

            def number(value: Any, out: bytearray, writer: _Writer):
                if type(value) not in (float, int):
                    raise _Invalid
                try:
                    m.pack_float(out, value, bits)
                except (OverflowError, struct.error):
                    raise _Invalid from None

            return number

        case s.Str():

            def text(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not str:
                    raise _Invalid
                try:
                    m.pack_str(out, value)
                except UnicodeEncodeError:
                    raise _Invalid from None

            return text

        case s.Bytes():
            return _exactly(bytes, m.pack_bin)

        case s.Decimal():

            def number(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not decimal.Decimal:
                    raise _Invalid
                try:
                    m.pack_str(out, format(t.value(t.unscaled(value)), "f"))
                except ValueError:
                    raise _Invalid from None

            return number

        case s.Uuid():
            return _exactly(uuid.UUID, lambda out, value: m.pack_bin(out, value.bytes))

        case s.Date():
            return _exactly(
                dt.date,
                lambda out, value: m.pack_int(out, value.toordinal() - _EPOCH_DAY),
            )

        case s.Time():

            def time(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not dt.time or value.tzinfo is not None:
                    raise _Invalid
                seconds = (value.hour * 60 + value.minute) * 60 + value.second
                m.pack_int(out, seconds * 1_000_000 + value.microsecond)

            return time

        case s.NaiveDateTime():

            def local(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not dt.datetime or value.tzinfo is not None:
                    raise _Invalid
                m.pack_int(out, (value - _LOCAL_EPOCH) // _MICROSECOND)

            return local

        case s.DateTime():

            def instant(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not dt.datetime or value.utcoffset() is None:
                    raise _Invalid
                seconds, rest = divmod(value - _EPOCH, _SECOND)
                nanoseconds = rest // _MICROSECOND * 1000
                # The shortest of msgpack's three timestamps which holds it
                if not 0 <= seconds < 1 << 34:
                    data = struct.pack(">Iq", nanoseconds, seconds)
                elif nanoseconds or seconds >= 1 << 32:
                    data = struct.pack(">Q", nanoseconds << 34 | seconds)
                else:
                    data = struct.pack(">I", seconds)
                m.pack_ext(out, TIMESTAMP, data)

            return instant

        case s.TimeDelta():
            return _exactly(
                dt.timedelta, lambda out, value: m.pack_int(out, value // _MICROSECOND)
            )

        case s.EnumRef(cls=enum):
            names = {
                value: _packed(m.pack_str, member.name)
                for value, member in s.enum_members(enum).items()
            }

            def member(value: Any, out: bytearray, writer: _Writer):
                try:
                    out += names[value]
                except (KeyError, TypeError):
                    raise _Invalid from None

            return member

        case s.Optional(inner):
            encode = _encoder(inner)

            def optional(value: Any, out: bytearray, writer: _Writer):
                if value is None:
                    m.pack_nil(out)
                else:
                    encode(value, out, writer)

            return optional

        case s.Sequence(element) if element == _BYTE:

            def octets(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not tuple:
                    raise _Invalid
                try:
                    m.pack_bin(out, bytes(value))
                except (TypeError, ValueError):
                    raise _Invalid from None

            return octets

        case s.Sequence(element) | s.Set(element):
            encode = _encoder(element)
            typ, key = (
                (frozenset, _order(element)) if isinstance(t, s.Set) else (tuple, None)
            )

            def array(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not typ:
                    raise _Invalid
                m.pack_array(out, len(value))
                for item in _ordered(value, key) if typ is frozenset else value:
                    encode(item, out, writer)

            return array

        case s.Array(element, dimensions):
            numbers, encode = _numbers(t), _encoder(s.Sequence(element))
            if dimensions == 1:
                return lambda value, out, writer: encode(numbers(value), out, writer)
            encode_shape = _encoder(_SHAPE)

            def shaped(value: Any, out: bytearray, writer: _Writer):
                flat = numbers(value)
                m.pack_array(out, 2)
                encode_shape(value.shape, out, writer)
                encode(flat, out, writer)

            return shaped

        case s.Tuple(elements):
            encoders = [_encoder(e) for e in elements]

            def fixed(value: Any, out: bytearray, writer: _Writer):
                if type(value) is not tuple or len(value) != len(encoders):
                    raise _Invalid
                m.pack_array(out, len(value))
                for encode, item in zip(encoders, value, strict=True):
                    encode(item, out, writer)

            return fixed

        case s.Map(key_type, value_type):
            encode_key, encode_value = _encoder(key_type), _encoder(value_type)
            key = _order(key_type)

            def mapping(value: Any, out: bytearray, writer: _Writer):
                if not isinstance(value, Mapping):
                    raise _Invalid
                m.pack_map(out, len(value))
                for k in _ordered(value, key):
                    encode_key(k, out, writer)
                    encode_value(value[k], out, writer)

            return mapping

        case s.Union(members, discriminated):
            encoders = [_encoder(member) for member in members]
            tags = [_packed(m.pack_str, _tag(member) or "") for member in members]

            def union(value: Any, out: bytearray, writer: _Writer):
                index = _member(members, value)
                if discriminated:
                    m.pack_map(out, 2)
                    out += _T + tags[index] + _V
                encoders[index](value, out, writer)

            return union

        case _:
            raise AssertionError(t)


_T, _V = _packed(m.pack_str, "t"), _packed(m.pack_str, "v")


def _member(members: tuple[s.Type, ...], value: Any) -> int:
    """The member of a union which a value is of: by its exact type, so an int is a float only if not an int"""
    whole = type(value) is int
    for as_float in (False, True):
        for index, member in enumerate(members):
            if (whole and isinstance(member, s.Float)) is as_float and s.conforms(
                member, value
            ):
                return index
    raise _Invalid


def _decoder(t: s.Type) -> _Decode:
    """Reads a value of the type from what msgpack holds, raising _Invalid if that is not one as written"""
    if cls := _struct_class(t):
        if not isinstance(t, s.Shared):
            return lambda wire, reader: _codec(cls).decode(wire, reader)

        def shared(wire: Any, reader: _Reader) -> Any:
            codec = _codec(cls)
            if _reference(wire, reader) != codec.tag:
                raise _Invalid
            reference = struct.unpack(">II", wire.data)
            obj = reader.objects.get(reference)
            if obj is None:
                if reader.depth == _MAX_SHARED:
                    raise _Deep(reference, lambda: shared(wire, reader))
                reader.objects[reference] = _READING
                reader.depth += 1
                try:
                    row = reader.tables[reference[0]][1][reference[1]]
                    obj = reader.objects[reference] = codec.decode(row, reader)
                except BaseException:
                    # Not read, e.g. as what it shares is to be read first
                    del reader.objects[reference]
                    raise
                finally:
                    reader.depth -= 1
            elif obj is _READING:
                # It shares itself, which no object written could
                raise _Invalid
            return obj

        return shared

    match t:
        case s.Bool():
            return _of(bool)

        case s.Int(min=low, max=high):

            def integer(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not int or not low <= wire <= high:
                    raise _Invalid
                return wire

            return integer

        case s.Float():
            # Of either size
            return _of(float)

        case s.Str():
            return _of(str)

        case s.Bytes():
            return _of(bytes)

        case s.Decimal():

            def number(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not str or not _DECIMAL.fullmatch(wire):
                    raise _Invalid
                try:
                    return t.value(t.unscaled(decimal.Decimal(wire)))
                except ValueError:
                    raise _Invalid from None

            return number

        case s.Uuid():
            # Which raises ValueError unless there are 16
            return _of(bytes, lambda octets: uuid.UUID(bytes=octets))

        case s.Date():
            return _of(int, lambda days: dt.date.fromordinal(_EPOCH_DAY + days))

        case s.Time():

            def time(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not int or not 0 <= wire < _DAY_MICROSECONDS:
                    raise _Invalid
                return (dt.datetime.min + wire * _MICROSECOND).time()

            return time

        case s.NaiveDateTime():
            # Which raises OverflowError if beyond the years a datetime may be of
            return _of(
                int, lambda microseconds: _LOCAL_EPOCH + microseconds * _MICROSECOND
            )

        case s.DateTime():

            def instant(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not m.Ext or wire.code != TIMESTAMP:
                    raise _Invalid
                match len(wire.data):
                    case 4:
                        nanoseconds, seconds = 0, struct.unpack(">I", wire.data)[0]
                    case 8:
                        both = struct.unpack(">Q", wire.data)[0]
                        nanoseconds, seconds = both >> 34, both & ((1 << 34) - 1)
                    case 12:
                        nanoseconds, seconds = struct.unpack(">Iq", wire.data)
                    case _:
                        raise _Invalid
                # A whole number of microseconds, as that is what a datetime holds
                if nanoseconds >= 1_000_000_000 or nanoseconds % 1000:
                    raise _Invalid
                try:
                    return _EPOCH + dt.timedelta(
                        seconds=seconds, microseconds=nanoseconds // 1000
                    )
                except OverflowError:
                    raise _Invalid from None

            return instant

        case s.TimeDelta():
            return _of(int, lambda microseconds: microseconds * _MICROSECOND)

        case s.EnumRef(cls=enum):
            members = {member.name: member for member in enum}

            def member(wire: Any, reader: _Reader) -> Any:
                try:
                    return members[wire]
                except (KeyError, TypeError):
                    raise _Invalid from None

            return member

        case s.Optional(inner):
            decode = _decoder(inner)
            return lambda wire, reader: None if wire is None else decode(wire, reader)

        case s.Sequence(element) if element == _BYTE:
            return _of(bytes, tuple)

        case s.Sequence(element) | s.Set(element):
            decode = _decoder(element)
            container = frozenset if isinstance(t, s.Set) else tuple

            def array(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not list:
                    raise _Invalid
                return container(decode(item, reader) for item in wire)

            return array

        case s.Array(element, dimensions):
            held, decode = _array(t), _decoder(s.Sequence(element))
            if dimensions == 1:
                return lambda wire, reader: held(decode(wire, reader))
            decode_shape = _decoder(_SHAPE)

            def shaped(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not list or len(wire) != 2:
                    raise _Invalid
                return held(decode(wire[1], reader), decode_shape(wire[0], reader))

            return shaped

        case s.Tuple(elements):
            decoders = [_decoder(e) for e in elements]

            def fixed(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not list or len(wire) != len(decoders):
                    raise _Invalid
                return tuple(
                    decode(item, reader)
                    for decode, item in zip(decoders, wire, strict=True)
                )

            return fixed

        case s.Map(key_type, value_type, frozen):
            decode_key, decode_value = _decoder(key_type), _decoder(value_type)

            def mapping(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not dict:
                    raise _Invalid
                made = {
                    decode_key(k, reader): decode_value(v, reader)
                    for k, v in wire.items()
                }
                return frozendict(made) if frozen else made

            return mapping

        case s.Union(members, discriminated=True):
            by_tag = {_tag(member): _decoder(member) for member in members}

            def tagged(wire: Any, reader: _Reader) -> Any:
                if type(wire) is not dict or wire.keys() != {"t", "v"}:
                    raise _Invalid
                try:
                    decode = by_tag[wire["t"]]
                except (KeyError, TypeError):
                    raise _Invalid from None
                return decode(wire["v"], reader)

            return tagged

        case s.Union(members):
            # No two are written as the same kind of msgpack value, or with the same tag if shared
            by_kind = {_kind(member): _decoder(member) for member in members}

            def union(wire: Any, reader: _Reader) -> Any:
                kind = _KINDS.get(type(wire)) or _extension_kind(wire, reader)
                try:
                    decode = by_kind[kind]
                except KeyError:
                    raise _Invalid from None
                return decode(wire, reader)

            return union

        case _:
            raise AssertionError(t)


def _of(typ: type, convert: Callable[[Any], Any] | None = None) -> _Decode:
    def decode(wire: Any, reader: _Reader) -> Any:
        if type(wire) is not typ:
            raise _Invalid
        if convert is None:
            return wire
        try:
            return convert(wire)
        except (OverflowError, ValueError):
            raise _Invalid from None

    return decode


def _reference(wire: Any, reader: _Reader) -> str:
    """The tag of the shared object which a reference is to"""
    if type(wire) is not m.Ext or wire.code != REF or len(wire.data) != 8:
        raise _Invalid
    table, row = struct.unpack(">II", wire.data)
    if table >= len(reader.tables) or row >= len(reader.tables[table][1]):
        raise _Invalid
    return reader.tables[table][0]


_KINDS: dict[type, tuple[str, ...]] = {
    bool: ("bool",),
    int: ("int",),
    float: ("float",),
    str: ("str",),
    bytes: ("bin",),
    list: ("array",),
    dict: ("map",),
}


def _kind(member: s.Type) -> tuple[str, ...]:
    """As schema.wire_kind, but a shared struct by its tag, which is what a reference to one gives"""
    if isinstance(member, s.Shared):
        return ("ref", native_info(member.target.cls).tag)
    return s.wire_kind(member)


def _extension_kind(wire: Any, reader: _Reader) -> tuple[str, ...]:
    if type(wire) is m.Ext and wire.code == TIMESTAMP:
        return ("timestamp",)
    return ("ref", _reference(wire, reader))
