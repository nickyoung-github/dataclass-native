"""Fields of the scalar types which the other schema modules do not have"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from uuid import UUID

from dataclass_native import DiscriminatedUnion, native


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
