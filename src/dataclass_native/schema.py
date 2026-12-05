"""
The schema model: a language-neutral description of the @native dataclasses and enums, from which each backend
generates code. Built by dataclass_native.introspect.
"""

import datetime as dt
import decimal
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass, field, fields, is_dataclass, replace
from enum import Enum as PyEnum
from hashlib import sha256
from typing import Any

from pydantic_addons import frozendict


class SchemaError(TypeError):
    """A class cannot be described by the schema"""


@dataclass(frozen=True)
class Bool:
    pass


@dataclass(frozen=True)
class Int:
    bits: int = 64
    signed: bool = True

    @property
    def min(self) -> int:
        return -(2 ** (self.bits - 1)) if self.signed else 0

    @property
    def max(self) -> int:
        return 2 ** (self.bits - 1) - 1 if self.signed else 2**self.bits - 1


@dataclass(frozen=True)
class Float:
    bits: int = 64


@dataclass(frozen=True)
class Str:
    pass


@dataclass(frozen=True)
class Bytes:
    pass


@dataclass(frozen=True)
class Date:
    pass


@dataclass(frozen=True)
class Time:
    """A time of day, without a timezone"""


@dataclass(frozen=True)
class DateTime:
    """An instant: a timezone-aware datetime, stored as microseconds since the epoch, UTC"""


@dataclass(frozen=True)
class NaiveDateTime:
    """A datetime with no timezone: a date and a time of day, stored as microseconds since 1970-01-01T00:00"""


@dataclass(frozen=True)
class TimeDelta:
    pass


@dataclass(frozen=True)
class Uuid:
    """uuid.UUID: its 16 bytes"""


# The digits of the greatest Decimal: as many as a 64-bit integer holds of any value
DECIMAL_DIGITS = 18


@dataclass(frozen=True)
class Decimal:
    """decimal.Decimal, of a fixed number of decimal places: stored as the integer which is that many places of it"""

    places: int

    def unscaled(self, value: decimal.Decimal) -> int:
        """The integer a value is stored as. Raises ValueError unless it is that exactly, in no more than 18 digits"""
        if not value.is_finite():
            raise ValueError(f"{value} is not a number")
        sign, digits, exponent = value.as_tuple()
        assert isinstance(exponent, int)
        number, shift = int("".join(map(str, digits))), exponent + self.places
        if not number:
            return 0
        # Bounded first, as an exponent may be vast
        if shift > DECIMAL_DIGITS or -shift > len(digits):
            raise ValueError(f"{value} has not {self.places} decimal places")
        number, rest = (
            (number * 10**shift, 0) if shift >= 0 else divmod(number, 10**-shift)
        )
        if rest or number >= 10**DECIMAL_DIGITS:
            raise ValueError(
                f"{value} has not {self.places} decimal places, in {DECIMAL_DIGITS} digits"
            )
        return -number if sign else number

    def value(self, unscaled: int) -> decimal.Decimal:
        """The value which an integer is stored for: of exactly as many decimal places"""
        digits = tuple(map(int, str(abs(unscaled))))
        return decimal.Decimal((unscaled < 0, digits, -self.places))


@dataclass(frozen=True)
class EnumRef:
    module: str
    name: str
    cls: type[PyEnum] = field(compare=False, repr=False)


@dataclass(frozen=True)
class StructRef:
    module: str
    name: str
    cls: type = field(compare=False, repr=False)
    mutable: bool = field(default=False, repr=False)
    """Whether its class is not frozen: then it is held by reference, as Python holds it, not by value"""


@dataclass(frozen=True)
class Optional:
    inner: "Type"


@dataclass(frozen=True)
class Sequence:
    """tuple[T, ...]"""

    element: "Type"


@dataclass(frozen=True)
class Array:
    """A numpy array of numbers, of a known number of dimensions, which is not copied when read"""

    element: "Int | Float"
    dimensions: int = 1
    writeable: bool = field(default=False, repr=False)
    """Whether it may be written to: as that of a class which is not frozen may"""

    @property
    def dtype(self) -> str:
        """The name of the numpy dtype of its elements, e.g. float64"""
        match self.element:
            case Int(bits, signed):
                return f"{'' if signed else 'u'}int{bits}"
            case Float(bits):
                return f"float{bits}"


@dataclass(frozen=True)
class Tuple:
    """tuple[A, B, ...]: a fixed number of elements"""

    elements: "tuple[Type, ...]"


@dataclass(frozen=True)
class Set:
    """frozenset[T], of scalars or enums"""

    element: "Type"


@dataclass(frozen=True)
class Map:
    """Mapping[K, V], or frozendict[K, V], keyed by scalars or enums"""

    key: "Type"
    value: "Type"
    frozen: bool = field(default=False, repr=False)
    """Whether it is a frozendict in Python, which is all it tells: not what is generated for it, nor how it is
    written"""


@dataclass(frozen=True)
class Union:
    """Two or more members, never Optional. Serialised with a tag if discriminated"""

    members: "tuple[Type, ...]"
    discriminated: bool = False


@dataclass(frozen=True)
class Shared:
    """A value shared rather than copied, serialised by reference"""

    target: StructRef


@dataclass(frozen=True)
class Indirect:
    """
    A struct held by value but stored out of line, as it is part of a recursive cycle of types. Inserted where needed
    by introspection, so that all backends break cycles at the same fields
    """

    target: StructRef


type Scalar = (
    Bool
    | Int
    | Float
    | Str
    | Bytes
    | Date
    | Time
    | DateTime
    | NaiveDateTime
    | TimeDelta
    | Uuid
    | Decimal
)
type Type = (
    Scalar
    | EnumRef
    | StructRef
    | Optional
    | Sequence
    | Array
    | Tuple
    | Set
    | Map
    | Union
    | Shared
    | Indirect
)

SCALARS = (
    Bool,
    Int,
    Float,
    Str,
    Bytes,
    Date,
    Time,
    DateTime,
    NaiveDateTime,
    TimeDelta,
    Uuid,
    Decimal,
)


class _NoDefault:
    def __repr__(self) -> str:
        return "NO_DEFAULT"


NO_DEFAULT: Any = _NoDefault()


@dataclass(frozen=True)
class Field:
    name: str
    type: Type
    default: Any = NO_DEFAULT
    """A Python value conforming to type, from the field's default or default_factory"""

    @property
    def has_default(self) -> bool:
        return self.default is not NO_DEFAULT


@dataclass(frozen=True)
class Struct:
    module: str
    name: str
    tag: str
    fields: tuple[Field, ...]
    """All fields, including those inherited, in dataclass order"""
    cls: type = field(compare=False, repr=False)
    mutable: bool = False
    """Whether its class is not frozen, so its fields may be set"""

    @property
    def ref(self) -> StructRef:
        return StructRef(self.module, self.name, self.cls, self.mutable)


@dataclass(frozen=True)
class EnumMember:
    name: str
    value: int
    """The Python value if an int, else the member's position"""
    text: str = ""
    """What it is written as in JSON: its Python value, if every member's is a str or an int, else its name"""
    quoted: bool = True
    """Whether that is written as a string"""


@dataclass(frozen=True)
class Enum:
    module: str
    name: str
    tag: str
    members: tuple[EnumMember, ...]
    cls: type[PyEnum] = field(compare=False, repr=False)


@dataclass(frozen=True)
class Module:
    name: str
    enums: tuple[Enum, ...]
    structs: tuple[Struct, ...]
    """Ordered so that each struct follows those it holds by value"""
    dependencies: tuple[str, ...]
    """Other modules whose types this module's structs use"""


@dataclass(frozen=True)
class Schema:
    modules: Mapping[str, Module]

    def struct(self, ref: StructRef) -> Struct:
        return next(s for s in self.modules[ref.module].structs if s.name == ref.name)

    def enum(self, ref: EnumRef) -> Enum:
        return next(e for e in self.modules[ref.module].enums if e.name == ref.name)


def _signature(t: Any) -> str:
    """A type as text, the same whether or not introspection has made its recursive references Indirect"""
    if isinstance(t, Indirect):
        t = t.target
    if isinstance(t, StructRef) and t.mutable:
        return f"Mutable({_signature(replace(t, mutable=False))})"
    if isinstance(t, tuple):
        return f"({', '.join(map(_signature, t))})"
    if not is_dataclass(t):
        return repr(t)
    args = ", ".join(_signature(getattr(t, f.name)) for f in fields(t) if f.repr)
    return f"{type(t).__name__}({args})"


def schema_hash(item: Struct | Enum) -> str:
    """
    Identifies what code generated for a struct or enum depends on, so that code generated from another version of
    it can be told. Not a struct's defaults: Python sets every field of the objects it makes
    """
    if isinstance(item, Struct):
        lines = [f"{f.name}: {_signature(f.type)}" for f in item.fields]
    else:
        # With what it is in JSON, where that is not the number it is
        lines = [
            f"{m.name} = {m.value}"
            + ("" if (m.text, m.quoted) == (str(m.value), False) else f" {m.text!r}")
            for m in item.members
        ]
    if isinstance(item, Struct) and item.mutable:
        lines.append("mutable")
    return sha256("\n".join([item.tag, *lines]).encode()).hexdigest()[:16]


def is_key(t: Type) -> bool:
    """Whether t may be a frozenset element or Mapping key: scalars and enums only"""
    return isinstance(t, SCALARS + (EnumRef,))


def enum_members(cls: type[PyEnum]) -> dict[Any, PyEnum]:
    """The member which each value given for an enum stands for: itself, or the member whose value it is"""
    members: dict[Any, PyEnum] = {member: member for member in cls}
    for member in cls:
        with suppress(TypeError):  # A value which cannot be hashed
            members.setdefault(member.value, member)
    return members


def json_values(cls: type[PyEnum]) -> dict[Any, PyEnum] | None:
    """An enum's members by their values, if each is a str or an int and they differ as text: as JSON has them"""
    values = [member.value for member in cls]
    if all(type(v) in (str, int) for v in values) and len(set(map(str, values))) == len(
        values
    ):
        return {member.value: member for member in cls}
    return None


def json_kinds(t: Type) -> frozenset[str]:
    """The kinds of JSON value a type is written as: of a string, also what form of one, if it has its own"""
    match t:
        case Bool():
            return frozenset({"bool"})
        case Int():
            return frozenset({"int"})
        case Float():
            return frozenset({"float"})
        case Str() | Bytes() | Sequence(Int(bits=8, signed=False)):
            return frozenset({"str"})
        case EnumRef(cls=cls):
            by_value = json_values(cls)
            return frozenset(
                {"str"}
                if by_value is None
                else {"str" if type(v) is str else "int" for v in by_value}
            )
        case Date() | Time() | DateTime() | NaiveDateTime() | Uuid():
            return frozenset({f"str:{type(t).__name__}"})
        case TimeDelta() | Decimal():
            return frozenset({f"str:{type(t).__name__}"})
        case Sequence() | Tuple() | Set() | Array():
            return frozenset({"array"})
        case StructRef() | Shared() | Indirect() | Map():
            return frozenset({"object"})
        case Union(discriminated=True):
            return frozenset({"object"})
        case Optional() | Union():
            raise ValueError(f"{t} is not a union member")


def json_collision(t: Union) -> tuple[Type, Type] | None:
    """Two members of a plain union which cannot be told apart in JSON, if any: a value of one may be taken for one
    of the other, as any string may be for a string of a form"""
    if t.discriminated:
        return None
    kinds = [json_kinds(member) for member in t.members]
    for i, first in enumerate(kinds):
        for j in range(i + 1, len(kinds)):
            strings = [
                {k for k in each if k.startswith("str")} for each in (first, kinds[j])
            ]
            if (
                first & kinds[j]
                or ("str" in strings[0] and strings[1])
                or ("str" in strings[1] and strings[0])
            ):
                return t.members[i], t.members[j]
    return None


def wire_kind(t: Type) -> tuple[str, ...]:
    """How t is represented when serialised: plain union members must differ by this, else need discrimination"""
    match t:
        case Bool():
            return ("bool",)
        case Int() | Date() | Time() | NaiveDateTime() | TimeDelta():
            return ("int",)
        case Float():
            return ("float",)
        case Str() | EnumRef() | Decimal():
            return ("str",)
        case Bytes() | Sequence(Int(bits=8, signed=False)) | Uuid():
            # Bytes natively too: a std::vector of them
            return ("bin",)
        case DateTime():
            return ("timestamp",)
        case StructRef() | Indirect() | Map():
            return ("map",)
        case Sequence() | Tuple() | Set():
            return ("array",)
        case Shared(target):
            # The reference names its target's type
            return ("ref", target.module, target.name)
        case Union(discriminated=True):
            return ("map",)
        case Optional() | Union() | Array():
            raise ValueError(f"{t} is not a union member")


def conforms(t: Type, value: Any, schema: "Schema | None" = None) -> bool:
    """Whether value is valid for t: with schema, also checks the fields of struct values"""
    match t:
        case Bool():
            return type(value) is bool
        case Int():
            return type(value) is int and t.min <= value <= t.max
        case Float():
            return type(value) in (float, int)
        case Str():
            return type(value) is str
        case Bytes():
            return type(value) is bytes
        case Date():
            return type(value) is dt.date
        case Time():
            return type(value) is dt.time and value.tzinfo is None
        case DateTime():
            return type(value) is dt.datetime and value.utcoffset() is not None
        case NaiveDateTime():
            return type(value) is dt.datetime and value.tzinfo is None
        case TimeDelta():
            return type(value) is dt.timedelta
        case Uuid():
            return type(value) is uuid.UUID
        case Decimal():
            if type(value) is not decimal.Decimal:
                return False
            with suppress(ValueError):
                t.unscaled(value)
                return True
            return False
        case EnumRef(cls=cls):
            return type(value) is cls
        case StructRef() | Shared(target=StructRef()) | Indirect(target=StructRef()):
            ref = t if isinstance(t, StructRef) else t.target
            if type(value) is not ref.cls:
                return False
            return schema is None or all(
                conforms(f.type, getattr(value, f.name), schema)
                for f in schema.struct(ref).fields
            )
        case Optional(inner):
            return value is None or conforms(inner, value, schema)
        case Sequence(element):
            return type(value) is tuple and all(
                conforms(element, v, schema) for v in value
            )
        case Array():
            # Which has no default, and is in no union
            return False
        case Tuple(elements):
            return (
                type(value) is tuple
                and len(value) == len(elements)
                and all(
                    conforms(e, v, schema) for e, v in zip(elements, value, strict=True)
                )
            )
        case Set(element):
            return type(value) is frozenset and all(
                conforms(element, v, schema) for v in value
            )
        case Map(key, val, frozen):
            return isinstance(value, frozendict if frozen else Mapping) and all(
                conforms(key, k, schema) and conforms(val, v, schema)
                for k, v in value.items()
            )
        case Union(members):
            return any(conforms(m, value, schema) for m in members)


def union_member(u: Union, value: Any, schema: "Schema | None" = None) -> int:
    """The index of the first member of u that value conforms to"""
    for i, member in enumerate(u.members):
        if conforms(member, value, schema):
            return i
    raise ValueError(f"{value!r} conforms to no member of {u}")
