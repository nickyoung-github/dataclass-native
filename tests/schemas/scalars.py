"""Fields of the scalar types which the other schema modules do not have"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from pydantic import Field

from dataclass_native import (
    DecimalPlaces,
    DiscriminatedUnion,
    Float32,
    Int8,
    NaiveDatetime,
    UInt64,
    native,
)

from .common import Currency, Side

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


@native
@dataclass(frozen=True)
class Everything:
    """A field of each type which is written as a number or as text, and of each as the key of a Mapping"""

    flag: bool = False
    whole: Int8 = 0
    big: UInt64 = 0
    real: float = 0.0
    single: Float32 = 0.0
    text: str = ""
    data: bytes = b""
    day: dt.date = dt.date(1970, 1, 1)
    at: dt.time = dt.time()
    instant: dt.datetime = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
    local: NaiveDatetime = dt.datetime(1970, 1, 1)
    length: dt.timedelta = dt.timedelta()
    id: UUID = UUID(int=0)
    price: Price = Decimal(0)
    side: Side = Side.BUY
    currency: Currency = Currency.USD
    by_whole: Mapping[int, bool] = field(default_factory=dict)
    by_flag: Mapping[bool, float] = field(default_factory=dict)
    by_real: Mapping[float, int] = field(default_factory=dict)
    by_text: Mapping[str, str] = field(default_factory=dict)
    by_data: Mapping[bytes, int] = field(default_factory=dict)
    by_day: Mapping[dt.date, dt.time] = field(default_factory=dict)
    by_at: Mapping[dt.time, int] = field(default_factory=dict)
    by_instant: Mapping[dt.datetime, dt.timedelta] = field(default_factory=dict)
    by_local: Mapping[NaiveDatetime, int] = field(default_factory=dict)
    by_length: Mapping[dt.timedelta, int] = field(default_factory=dict)
    by_id: Mapping[UUID, str] = field(default_factory=dict)
    by_price: Mapping[Price, int] = field(default_factory=dict)
    by_side: Mapping[Side, Currency] = field(default_factory=dict)
    by_currency: Mapping[Currency, Side] = field(default_factory=dict)
    lengths: frozenset[dt.timedelta] = frozenset()
    reals: tuple[float, ...] = ()
    either: dt.datetime | NaiveDatetime | float | None = None
    pair: tuple[UUID, Price] | None = None
