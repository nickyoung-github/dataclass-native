"""Fields of the scalar types which the other schema modules do not have"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from dataclass_native import DiscriminatedUnion, NaiveDatetime, native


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
