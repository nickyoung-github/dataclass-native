"""Kinds of field which the other schema modules do not have"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum, auto

from pydantic_addons import frozendict

from dataclass_native import DiscriminatedUnion, Shared, UInt8, native

from .common import Currency, Fund, Money, Party, Side


@native
@dataclass(frozen=True)
class Kinds:
    octets: tuple[UInt8, ...] = ()
    number: int | float | str = 0
    nested: tuple[tuple[Money, ...], ...] = ()
    by_name: Mapping[str, tuple[Side, ...]] = field(default_factory=dict)
    sides: frozenset[Side] = frozenset()
    pair: tuple[int, Money] | None = None
    container: tuple[int, ...] | Mapping[str, Money] | None = None
    tagged: DiscriminatedUnion[Money, Side, int] = 0
    blobs: tuple[bytes, ...] = ()


class Level(StrEnum):
    LOW = auto()
    HIGH = auto()


@native
@dataclass(frozen=True)
class Graded:
    """Enums, which may be given by value"""

    level: Level = Level.LOW
    side: Side | None = None
    currencies: tuple[Currency, ...] = ()
    levels: frozenset[Level] = frozenset()
    by_side: Mapping[Side, Level] = field(default_factory=dict)
    either: Level | int = 0


@native
@dataclass(frozen=True)
class Link:
    """Shares objects of its own class"""

    name: str
    next: "Shared[Link] | None" = None


@native
@dataclass(frozen=True)
class Dealt:
    """Shares an object of one of several classes, saying which it is"""

    party: Shared[DiscriminatedUnion[Party, Fund]]
    others: tuple[Shared[DiscriminatedUnion[Party, Fund]], ...] = ()
    last: Shared[DiscriminatedUnion[Party, Fund]] | None = None


@native
@dataclass(frozen=True)
class Limits:
    """Of frozendicts, so hashed"""

    by_desk: frozendict[str, int] = frozendict()
    by_side: frozendict[Side, Money] = frozendict()
    each: tuple[frozendict[str, int], ...] = ()
    either: frozendict[str, int] | None = None
