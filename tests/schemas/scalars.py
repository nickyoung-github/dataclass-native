"""Fields of the scalar types which the other schema modules do not have"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import Field

from dataclass_native import DecimalPlaces, DiscriminatedUnion, NaiveDatetime, native

type Price = Annotated[Decimal, DecimalPlaces(2)]


@native
@dataclass(frozen=True)
class Identified:
    id: UUID
    parent: UUID | None = None
    known: UUID = UUID("12345678-1234-5678-1234-567812345678")
    others: tuple[UUID, ...] = ()
    seen: frozenset[UUID] = frozenset()
    names: Mapping[UUID, str] = field(default_factory=dict)
    either: UUID | str | int = 0
    tagged: DiscriminatedUnion[UUID, bytes] = b""
    pair: tuple[UUID, int] | None = None


@native
@dataclass(frozen=True)
class Scheduled:
    """Datetimes with no timezone"""

    at: NaiveDatetime
    until: NaiveDatetime | None = None
    start: NaiveDatetime = dt.datetime(2026, 1, 2, 3, 4, 5, 6)
    times: tuple[NaiveDatetime, ...] = ()
    by_time: Mapping[NaiveDatetime, str] = field(default_factory=dict)
    # With a timezone, or without
    either: dt.datetime | NaiveDatetime | None = None
    tagged: DiscriminatedUnion[NaiveDatetime, int] = 0


@native
@dataclass(frozen=True)
class Priced:
    """Decimals, each of a number of decimal places"""

    price: Price
    # As pydantic says it
    rate: Annotated[Decimal, Field(decimal_places=6)] | None = None
    units: Annotated[Decimal, DecimalPlaces(0)] = Decimal(1)
    fee: Price = Decimal("-0.05")
    prices: tuple[Price, ...] = ()
    by_price: Mapping[Price, str] = field(default_factory=dict)
    either: Price | int | None = None
    tagged: DiscriminatedUnion[Price, int] = 0
