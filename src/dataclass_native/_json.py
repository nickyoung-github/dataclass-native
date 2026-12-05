"""
JSON of @native objects, in the format of JSON_FORMAT.md: such that pydantic reads what this writes, and this reads
what pydantic writes. In Python alone, in every mode: but that pydantic, where it is installed, writes and reads
what is held in Python, as _pydantic says.
"""

import base64
import binascii
import datetime as dt
import decimal
import json
import math
import re
import struct
import uuid
from collections.abc import Callable, Mapping
from typing import Any, overload
from weakref import WeakKeyDictionary

from pydantic_addons import frozendict

from . import schema as s
from ._native import is_native
from ._wire import (
    _DECIMAL,
    _EPOCH,
    _LOCAL_EPOCH,
    _MAX_DEPTH,
    _MICROSECOND,
    _array,
    _brief,
    _Invalid,
    _member,
    _name,
    _native_class,
    _numbers,
    _order,
    _ordered,
    _struct_class,
)
from ._wire import _codec as _wire_codec
from .introspect import _tag, describe, resolve
from .schema import SchemaError

# Makes a value of a type plain: what the json module writes. Given how many objects which are not frozen it is within
type _Plain = Callable[[Any, int], Any]
# Makes a value of a type from what the json module read
type _Object = Callable[[Any], Any]

_DATE = r"\d{4}-\d\d-\d\d"
_TIME = r"([01]\d|2[0-3]):[0-5]\d:[0-5]\d(\.\d{1,6})?"
_FORMS = {
    s.Date: re.compile(_DATE, re.ASCII),
    s.Time: re.compile(_TIME, re.ASCII),
    s.DateTime: re.compile(
        rf"{_DATE}T{_TIME}(Z|[+-]([01]\d|2[0-3]):[0-5]\d)", re.ASCII
    ),
    s.NaiveDateTime: re.compile(rf"{_DATE}T{_TIME}", re.ASCII),
    s.Uuid: re.compile(
        r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.ASCII | re.IGNORECASE
    ),
}
# As ISO 8601 has a duration, of days and less: and of years of 365 days, which pydantic writes
_DURATION = re.compile(
    r"(-)?P(?:(\d+)Y)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)(?:\.(\d{1,6}))?S)?)?",
    re.ASCII,
)
_NOT_FINITE = {"NaN": math.nan, "Infinity": math.inf, "-Infinity": -math.inf}


def _is_bytes(t: s.Type) -> bool:
    """Whether a type is a tuple of UInt8, which is written as bytes are"""
    return isinstance(t, s.Sequence) and t.element == s.Int(8, signed=False)


@overload
def from_json[T](tp: type[T], data: str | bytes) -> T: ...


@overload
def from_json(tp: Any, data: str | bytes) -> Any: ...


def to_json(value: Any, tp: Any = None) -> bytes:
    """
    A value as JSON, in the format of JSON_FORMAT.md: as UTF-8, which is what is stored or sent. An object stored
    natively is written natively.

    :param tp: Its type, if not a @native class: any type a field may have, e.g. tuple[Trade, ...]
    """
    cls = type(value)
    native = _native_class(cls) if tp in (None, cls) else None
    # Which has no JSON if a union it holds cannot be told apart: as the Python then says
    if native is not None and hasattr(native, "__json__"):
        from ._runtime import native_object

        return native_object(value).__json__()
    if by_pydantic := _by_pydantic(cls if tp is None else tp):
        try:
            return by_pydantic[0](value)
        except Exception:  # noqa: BLE001, S110
            # The Python says why, or writes what pydantic does not
            pass
    return write(value, tp)


def from_json(tp: Any, data: str | bytes) -> Any:
    """
    The value of a type, read from JSON in the format of JSON_FORMAT.md. Raises ValueError if the data is not that.

    :param tp: A @native class, or any type a field may have
    """
    native = _native_class(tp)
    # A pydantic dataclass is made in Python, so that pydantic validates it
    if (
        native is not None
        and hasattr(native, "__from_json__")
        and not _wire_codec(tp).validated
    ):
        from ._runtime import wrap

        return wrap(
            tp,
            native.__from_json__(
                data.encode() if isinstance(data, str) else bytes(data)
            ),
        )
    if by_pydantic := _by_pydantic(tp):
        try:
            return by_pydantic[1](data)
        except Exception:  # noqa: BLE001, S110
            # The Python says why, or reads what pydantic does not
            pass
    return read(tp, data)


def _by_pydantic(tp: Any, /) -> Any:
    """What writes and reads a type by pydantic, if it is installed and may: see _pydantic"""
    global _by_pydantic
    # Found when first asked, as pydantic is then imported
    _by_pydantic = _pydantic_codec()
    return _by_pydantic(tp)


def _pydantic_codec() -> Callable[[Any], Any]:
    try:
        from ._pydantic import codec
    except ImportError:
        # It is not installed
        return lambda tp: None
    return codec


def write(value: Any, tp: Any = None) -> bytes:
    """As to_json, in Python alone"""
    plain, _ = _root(type(value) if tp is None else tp)
    try:
        made = plain(value, 0)
    except _Invalid:
        raise TypeError(
            f"{value!r} cannot be written as {_name(tp or type(value))}"
        ) from None
    text = json.dumps(made, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    return text.encode()


def read(tp: Any, data: str | bytes) -> Any:
    """As from_json, in Python alone"""
    _, make = _root(tp)
    try:
        read = json.loads(data, object_pairs_hook=_once, parse_constant=_constant)
    except (ValueError, RecursionError) as e:
        raise ValueError(f"The data is not JSON: {e}") from None
    try:
        return make(read)
    except _Invalid:
        raise ValueError(
            f"The data is not a {_name(tp)}, as written: {_brief(read)}"
        ) from None


def _once(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    made = dict(pairs)
    if len(made) != len(pairs):
        raise ValueError("an object has a key twice")
    return made


def _constant(name: str) -> Any:
    raise ValueError(f"{name} is not JSON")


def _root(tp: Any) -> tuple[_Plain, _Object]:
    if isinstance(tp, type) and is_native(tp):
        codec = _codec(tp)
        return codec.plain, codec.object
    t = resolve(tp, _name(tp))
    return _plain(t, _name(tp)), _object(t, _name(tp))


class _Codec:
    """Writes and reads a struct, as an object of its fields"""

    def __init__(self, cls: type):
        struct_ = describe(cls)
        assert isinstance(struct_, s.Struct)
        self.cls = cls
        self.fields: list[tuple[str, _Plain, _Object]] | None = None
        self.struct = struct_

    def __fields(self) -> list[tuple[str, _Plain, _Object]]:
        # When used, not when made, as a field may be of its own class
        if self.fields is None:
            self.fields = [
                (f.name, _plain(f.type, where), _object(f.type, where))
                for f in self.struct.fields
                for where in [f"{self.cls.__qualname__}.{f.name}"]
            ]
        return self.fields

    def plain(self, value: Any, depth: int) -> dict[str, Any]:
        # Exactly, as a subclass is another struct
        if type(value) is not self.cls:
            raise _Invalid
        made = {}
        for name, plain, _ in self.__fields():
            item = getattr(value, name)
            try:
                made[name] = plain(item, depth)
            except _Invalid:
                raise TypeError(
                    f"{self.cls.__qualname__}.{name} cannot be {item!r}"
                ) from None
        return made

    def object(self, read: Any) -> Any:
        if type(read) is not dict:
            raise _Invalid
        # Those written: one which is not takes its default, and one which is not a field is ignored
        fields = {}
        for name, _, make in self.__fields():
            if name in read:
                try:
                    fields[name] = make(read[name])
                except _Invalid:
                    raise ValueError(
                        f"{self.cls.__qualname__}.{name} cannot be read from {_brief(read[name])}"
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


def _text(t: s.Type) -> tuple[Callable[[Any], str], Callable[[str], Any]]:
    """Writes a value of a type which is written as a string, and reads it: _Invalid if it is not one"""

    def checked(typ: type, write: Callable[[Any], str]) -> Callable[[Any], str]:
        def text(value: Any) -> str:
            if type(value) is not typ or not s.conforms(t, value):
                raise _Invalid
            try:
                return write(value)
            except (OverflowError, ValueError):
                raise _Invalid from None

        return text

    def formed(read: Callable[[str], Any]) -> Callable[[str], Any]:
        form = _FORMS[type(t)]

        def value(text: str) -> Any:
            if not form.fullmatch(text):
                raise _Invalid
            try:
                return read(text)
            except (OverflowError, ValueError):
                raise _Invalid from None

        return value

    match t:
        case s.Str():

            def text(value: Any) -> str:
                if type(value) is not str:
                    raise _Invalid
                try:
                    value.encode()
                except UnicodeEncodeError:
                    raise _Invalid from None
                return value

            # Nor read: half of a character, which an escape may be of, is not text
            return text, text

        case s.Bytes() | s.Sequence(s.Int(bits=8, signed=False)):
            typ = bytes if isinstance(t, s.Bytes) else tuple

            def encoded(value: Any) -> str:
                if type(value) is not typ:
                    raise _Invalid
                try:
                    return base64.urlsafe_b64encode(bytes(value)).decode()
                except (TypeError, ValueError):
                    raise _Invalid from None

            def decoded(read: str) -> Any:
                if len(read) % 4:
                    raise _Invalid
                try:
                    # Of either alphabet
                    data = base64.b64decode(
                        read.replace("+", "-").replace("/", "_"), b"-_", validate=True
                    )
                except (binascii.Error, ValueError):
                    raise _Invalid from None
                return typ(data)

            return encoded, decoded

        case s.Date():
            return checked(dt.date, dt.date.isoformat), formed(dt.date.fromisoformat)

        case s.Time():
            return checked(dt.time, dt.time.isoformat), formed(dt.time.fromisoformat)

        case s.DateTime():
            # As UTC, which it is read back as: it is an instant
            return (
                checked(
                    dt.datetime,
                    lambda v: (_LOCAL_EPOCH + (v - _EPOCH)).isoformat() + "Z",
                ),
                formed(lambda read: dt.datetime.fromisoformat(read).astimezone(dt.UTC)),
            )

        case s.NaiveDateTime():
            return checked(dt.datetime, dt.datetime.isoformat), formed(
                dt.datetime.fromisoformat
            )

        case s.Uuid():
            return checked(uuid.UUID, str), formed(uuid.UUID)

        case s.TimeDelta():

            def duration(value: dt.timedelta) -> str:
                whole = value // _MICROSECOND
                days, rest = divmod(abs(whole), 86_400_000_000)
                hours, rest = divmod(rest, 3_600_000_000)
                minutes, rest = divmod(rest, 60_000_000)
                seconds, micros = divmod(rest, 1_000_000)
                parts = [(hours, "H"), (minutes, "M")]
                time = "".join(f"{n}{unit}" for n, unit in parts if n)
                if seconds or micros:
                    time += f"{seconds}.{micros:06}S" if micros else f"{seconds}S"
                if not days and not time:
                    time = "0S"
                return (
                    ("-" if whole < 0 else "")
                    + "P"
                    + (f"{days}D" if days else "")
                    + (f"T{time}" if time else "")
                )

            def elapsed(read: str) -> dt.timedelta:
                found = _DURATION.fullmatch(read)
                if (
                    not found
                    or not any(found.groups()[1:6])
                    or read.endswith(("T", "P"))
                ):
                    raise _Invalid
                sign, years, days, hours, minutes, seconds, fraction = found.groups()
                try:
                    value = dt.timedelta(
                        days=int(years or 0) * 365 + int(days or 0),
                        hours=int(hours or 0),
                        minutes=int(minutes or 0),
                        seconds=int(seconds or 0),
                        microseconds=int((fraction or "0").ljust(6, "0")),
                    )
                except OverflowError:
                    raise _Invalid from None
                return -value if sign else value

            return checked(dt.timedelta, duration), elapsed

        case s.Decimal():

            def number(read: str) -> decimal.Decimal:
                if not _DECIMAL.fullmatch(read):
                    raise _Invalid
                try:
                    return t.value(t.unscaled(decimal.Decimal(read)))
                except ValueError:
                    raise _Invalid from None

            return (
                checked(decimal.Decimal, lambda v: format(t.value(t.unscaled(v)), "f")),
                number,
            )

        case s.EnumRef(cls=enum):
            by_value = s.json_values(enum)
            members = (
                {str(value): member for value, member in by_value.items()}
                if by_value
                else {member.name: member for member in enum}
            )
            names = {member: name for name, member in members.items()}

            def name(value: Any) -> str:
                try:
                    return names[s.enum_members(enum)[value]]
                except (KeyError, TypeError):
                    raise _Invalid from None

            def member(read: str) -> Any:
                try:
                    return members[read]
                except KeyError:
                    raise _Invalid from None

            return name, member

        case s.Bool():
            return (
                checked(bool, lambda v: "true" if v else "false"),
                lambda read: _of({"true": True, "false": False}, read),
            )

        case s.Int(min=low, max=high):

            def whole(read: str) -> int:
                if not re.fullmatch(r"-?(0|[1-9][0-9]*)", read, re.ASCII):
                    raise _Invalid
                if not low <= (value := int(read)) <= high:
                    raise _Invalid
                return value

            return checked(int, str), whole

        case s.Float():
            write, read = _float(t)
            return lambda value: str(write(value)), lambda text: read(_parsed(text))

        case _:
            raise AssertionError(t)


def _of(values: dict[str, Any], read: str) -> Any:
    try:
        return values[read]
    except KeyError:
        raise _Invalid from None


def _parsed(text: str) -> Any:
    """A number which is a key, so was written as text"""
    if text in _NOT_FINITE:
        return text
    try:
        return json.loads(text, parse_constant=_constant)
    except ValueError:
        raise _Invalid from None


def _float(t: s.Float) -> tuple[Callable[[Any], Any], Callable[[Any], float]]:
    """Writes a float as a number, or as text if it is not finite, which JSON has no number for: and reads it"""

    def write(value: Any) -> Any:
        if type(value) not in (float, int):
            raise _Invalid
        try:
            number = float(value)
            if t.bits == 32 and math.isfinite(number):
                # As it is held natively
                number = struct.unpack("f", struct.pack("f", number))[0]
        except (OverflowError, struct.error):
            raise _Invalid from None
        if math.isfinite(number):
            return number
        return (
            "NaN" if math.isnan(number) else "Infinity" if number > 0 else "-Infinity"
        )

    def read(plain: Any) -> float:
        if type(plain) is str and plain in _NOT_FINITE:
            return _NOT_FINITE[plain]
        # Of either kind of number: another may write a float which is whole as an integer
        if type(plain) not in (float, int):
            raise _Invalid
        try:
            number = float(plain)
            if t.bits == 32:
                struct.pack("f", number)
        except (OverflowError, struct.error):
            raise _Invalid from None
        if not math.isfinite(number):
            # Too great to be written as a number
            raise _Invalid
        return number

    return write, read


def _plain(t: s.Type, where: str) -> _Plain:
    """Makes a value of the type plain, raising _Invalid if it is not one"""
    if cls := _struct_class(t):
        # Also if Shared, as JSON has no references: it is written wherever it is held
        held = t.target if isinstance(t, s.Shared) else t
        if isinstance(held, s.StructRef) and held.mutable:

            def nested(value: Any, depth: int) -> Any:
                # Which only an object that is not frozen may do
                if depth == _MAX_DEPTH:
                    raise ValueError(
                        "An object which holds itself, or is too deeply nested, cannot be written"
                    )
                return _codec(cls).plain(value, depth + 1)

            return nested

        # Its codec is found when used, not now, as the type may be recursive. One which is Shared is written
        # wherever it is held
        return lambda value, depth: _codec(cls).plain(value, depth)

    match t:
        case s.Bool():
            return lambda value, depth: _exactly(bool, value)

        case s.Int(min=low, max=high):

            def integer(value: Any, depth: int) -> int:
                if type(value) is not int or not low <= value <= high:
                    raise _Invalid
                return value

            return integer

        case s.Float():
            write, _ = _float(t)
            return lambda value, depth: write(value)

        case s.EnumRef(cls=enum) if (by_value := s.json_values(enum)) is not None:
            values = {member: value for value, member in by_value.items()}
            members = s.enum_members(enum)

            def valued(value: Any, depth: int) -> Any:
                try:
                    return values[members[value]]
                except (KeyError, TypeError):
                    raise _Invalid from None

            return valued

        case s.Optional(inner):
            plain = _plain(inner, where)
            return lambda value, depth: None if value is None else plain(value, depth)

        case s.Sequence(element) | s.Set(element) if not _is_bytes(t):
            plain = _plain(element, where)
            typ, key = (
                (frozenset, _order(element)) if isinstance(t, s.Set) else (tuple, None)
            )

            def array(value: Any, depth: int) -> list[Any]:
                if type(value) is not typ:
                    raise _Invalid
                items = _ordered(value, key) if typ is frozenset else value
                return [plain(item, depth) for item in items]

            return array

        case s.Array(element, dimensions):
            numbers, plain = _numbers(t), _plain(s.Sequence(element), where)
            if dimensions == 1:
                return lambda value, depth: plain(numbers(value), depth)
            return lambda value, depth: [
                list(value.shape),
                plain(numbers(value), depth),
            ]

        case s.Tuple(elements):
            plains = [_plain(e, where) for e in elements]

            def fixed(value: Any, depth: int) -> list[Any]:
                if type(value) is not tuple or len(value) != len(plains):
                    raise _Invalid
                return [
                    plain(item, depth)
                    for plain, item in zip(plains, value, strict=True)
                ]

            return fixed

        case s.Map(key_type, value_type):
            name, _ = _text(key_type)
            plain, key = _plain(value_type, where), _order(key_type)

            def mapping(value: Any, depth: int) -> dict[str, Any]:
                if not isinstance(value, Mapping):
                    raise _Invalid
                return {name(k): plain(value[k], depth) for k in _ordered(value, key)}

            return mapping

        case s.Union(members, discriminated):
            _told_apart(t, where)
            plains = [_plain(member, where) for member in members]
            tags = [_tag(member) for member in members]
            any_string = any("str" in s.json_kinds(m) for m in members)

            def union(value: Any, depth: int) -> Any:
                index = _member(members, value)
                made = plains[index](value, depth)
                if discriminated:
                    return {"t": tags[index], "v": made}
                if (
                    any_string
                    and isinstance(members[index], s.Float)
                    and type(made) is str
                ):
                    # Which would be read as the string it is written as
                    raise _Invalid
                return made

            return union

        case _:
            text, _ = _text(t)
            return lambda value, depth: text(value)


def _exactly(typ: type, value: Any) -> Any:
    if type(value) is not typ:
        raise _Invalid
    return value


def _told_apart(t: s.Union, where: str):
    """Raises if a union's members are not written as different kinds of JSON, unless it says which each is"""
    if pair := s.json_collision(t):
        # Which are written where they are held, so as their classes are
        shared = all(isinstance(member, s.Shared) for member in pair)
        raise SchemaError(
            f"{where}: cannot be written as JSON, as union members {pair[0]} and {pair[1]} cannot be told "
            f"apart in it: use {'Shared[DiscriminatedUnion[A, B]]' if shared else 'DiscriminatedUnion'}"
        )


def _object(t: s.Type, where: str) -> _Object:
    """Makes a value of the type from what was read, raising _Invalid if that is not one"""
    if cls := _struct_class(t):
        return lambda read: _codec(cls).object(read)

    match t:
        case s.Bool():
            return lambda read: _exactly(bool, read)

        case s.Int(min=low, max=high):

            def integer(read: Any) -> int:
                if type(read) is not int or not low <= read <= high:
                    raise _Invalid
                return read

            return integer

        case s.Float():
            _, read_float = _float(t)
            return read_float

        case s.EnumRef(cls=enum) if (by_value := s.json_values(enum)) is not None:

            def valued(read: Any) -> Any:
                # Of its type too: 1 is not True
                if type(read) not in (str, int):
                    raise _Invalid
                try:
                    return by_value[read]
                except KeyError:
                    raise _Invalid from None

            return valued

        case s.Optional(inner):
            make = _object(inner, where)
            return lambda read: None if read is None else make(read)

        case s.Sequence(element) | s.Set(element) if not _is_bytes(t):
            make = _object(element, where)
            container = frozenset if isinstance(t, s.Set) else tuple

            def array(read: Any) -> Any:
                if type(read) is not list:
                    raise _Invalid
                made = container(make(item) for item in read)
                if len(made) != len(read):
                    # An element twice
                    raise _Invalid
                return made

            return array

        case s.Array(element, dimensions):
            held, make = _array(t), _object(s.Sequence(element), where)
            if dimensions == 1:
                return lambda read: held(make(read))
            make_shape = _object(s.Sequence(s.Int(64, signed=False)), where)

            def shaped(read: Any) -> Any:
                if type(read) is not list or len(read) != 2:
                    raise _Invalid
                return held(make(read[1]), make_shape(read[0]))

            return shaped

        case s.Tuple(elements):
            makes = [_object(e, where) for e in elements]

            def fixed(read: Any) -> tuple[Any, ...]:
                if type(read) is not list or len(read) != len(makes):
                    raise _Invalid
                return tuple(make(item) for make, item in zip(makes, read, strict=True))

            return fixed

        case s.Map(key_type, value_type, frozen):
            _, key = _text(key_type)
            make = _object(value_type, where)

            def mapping(read: Any) -> Mapping[Any, Any]:
                if type(read) is not dict:
                    raise _Invalid
                made = {key(k): make(v) for k, v in read.items()}
                if len(made) != len(read):
                    # A key twice, though written differently
                    raise _Invalid
                return frozendict(made) if frozen else made

            return mapping

        case s.Union(members, discriminated=True):
            by_tag = {_tag(member): _object(member, where) for member in members}

            def tagged(read: Any) -> Any:
                if type(read) is not dict or read.keys() != {"t", "v"}:
                    raise _Invalid
                try:
                    make = by_tag[read["t"]]
                except (KeyError, TypeError):
                    raise _Invalid from None
                return make(read["v"])

            return tagged

        case s.Union(members):
            _told_apart(t, where)
            # Each kind of JSON value is of one member: but a string, which is of whichever reads it
            by_kind: dict[str, list[_Object]] = {}
            any_string = any("str" in s.json_kinds(m) for m in members)
            for member in members:
                make = _object(member, where)
                kinds = set(s.json_kinds(member))
                if isinstance(member, s.Float) and not any_string:
                    # One which is not finite, which is written as a string
                    kinds.add("str")
                for kind in kinds:
                    by_kind.setdefault(kind.partition(":")[0], []).append(make)
            if "float" in by_kind and "int" not in by_kind:
                by_kind["int"] = by_kind["float"]

            def union(read: Any) -> Any:
                kind = _JSON_KINDS.get(type(read))
                for make in by_kind.get(kind or "", ()):
                    try:
                        return make(read)
                    except _Invalid:
                        pass
                raise _Invalid

            return union

        case _:
            _, value = _text(t)

            def text(read: Any) -> Any:
                if type(read) is not str:
                    raise _Invalid
                return value(read)

            return text


_JSON_KINDS: dict[type, str] = {
    bool: "bool",
    int: "int",
    float: "float",
    str: "str",
    list: "array",
    dict: "object",
}
