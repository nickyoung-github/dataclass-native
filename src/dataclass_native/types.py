"""
Annotations for schema fields, beyond the builtin types:

- Sized numbers, e.g. Int32 or Float32 (int and float are 64-bit)
- Shared[T]: the field shares its value, rather than holding its own copy, and is serialised by reference
- DiscriminatedUnion[A, B, ...]: a union serialised with a tag naming the member type
  Both are pydantic-addons', which pydantic reads and writes too
- NaiveDatetime: a datetime with no timezone
- DecimalPlaces(2): the number of decimal places of a Decimal

None of these depend on the rest of dataclass_native: to type checkers, they are the types they annotate.
"""

import datetime as dt
from dataclasses import dataclass
from typing import Annotated

from pydantic_addons import (
    DISCRIMINATED,
    SHARED,
    DiscriminatedMarker,
    DiscriminatedUnion,
    Shared,
    SharedMarker,
)

__all__ = [
    "DISCRIMINATED",
    "NAIVE",
    "SHARED",
    "DecimalPlaces",
    "DiscriminatedMarker",
    "DiscriminatedUnion",
    "Float32",
    "Float64",
    "FloatSpec",
    "Int8",
    "Int16",
    "Int32",
    "Int64",
    "IntSpec",
    "NaiveDatetime",
    "NaiveMarker",
    "Shared",
    "SharedMarker",
    "UInt8",
    "UInt16",
    "UInt32",
    "UInt64",
]


@dataclass(frozen=True)
class IntSpec:
    bits: int
    signed: bool = True

    @property
    def __tag__(self) -> str:
        """Which names the type in a DiscriminatedUnion: as pydantic-addons asks"""
        return (
            "int"
            if self == IntSpec(64)
            else f"{'' if self.signed else 'u'}int{self.bits}"
        )


@dataclass(frozen=True)
class FloatSpec:
    bits: int

    @property
    def __tag__(self) -> str:
        return "float" if self.bits == 64 else f"float{self.bits}"


@dataclass(frozen=True)
class DecimalPlaces:
    """
    Annotated metadata giving the number of decimal places which a Decimal field holds: Annotated[Decimal,
    DecimalPlaces(2)]. pydantic's Field(decimal_places=2) and condecimal(decimal_places=2) say the same.
    """

    decimal_places: int


Int8 = Annotated[int, IntSpec(8)]
Int16 = Annotated[int, IntSpec(16)]
Int32 = Annotated[int, IntSpec(32)]
Int64 = Annotated[int, IntSpec(64)]
UInt8 = Annotated[int, IntSpec(8, signed=False)]
UInt16 = Annotated[int, IntSpec(16, signed=False)]
UInt32 = Annotated[int, IntSpec(32, signed=False)]
UInt64 = Annotated[int, IntSpec(64, signed=False)]
Float32 = Annotated[float, FloatSpec(32)]
Float64 = Annotated[float, FloatSpec(64)]


class NaiveMarker:
    """Annotated metadata marking a datetime as having no timezone"""

    __tag__ = "naivedatetime"

    def __repr__(self) -> str:
        return "Naive"


NAIVE = NaiveMarker()

NaiveDatetime = Annotated[dt.datetime, NAIVE]
"""
A datetime with no timezone: a date and a time of day, wherever it is, not an instant. A plain datetime must have a
timezone. pydantic's NaiveDatetime means the same.
"""
