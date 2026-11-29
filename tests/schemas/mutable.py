"""Classes which are not frozen, whose fields may be set"""

from dataclasses import dataclass
from typing import Annotated

import numpy as np
import pydantic
from pydantic import ConfigDict, Field

from dataclass_native import DiscriminatedUnion, native
from dataclass_native.arrays import Matrix, Vector


@native
@dataclass(frozen=True)
class Address:
    city: str
    lines: tuple[str, ...] = ()


@native
@dataclass
class Customer:
    name: str
    # Frozen, so held by value
    address: Address
    age: int = 0
    tags: tuple[str, ...] = ()
    previous: tuple[Address, ...] = ()


@native
@dataclass(frozen=True)
class Order:
    """Frozen, but for what its customers are"""

    # Not frozen, so held by reference
    customer: Customer
    amount: float = 0.0
    others: tuple[Customer, ...] = ()
    either: DiscriminatedUnion[Customer, Address, int] = 0


@native
@dataclass
class Node:
    """Holds its own class"""

    name: str
    next: "Node | None" = None


@native
@dataclass
class Basket:
    orders: tuple[Order, ...] = ()
    owner: Customer | None = None


@native
@pydantic.dataclasses.dataclass(config=ConfigDict(validate_assignment=True))
class Checked:
    """Validated by pydantic, when made and when set"""

    count: Annotated[int, Field(ge=0)] = 0
    name: str = ""
    address: Address | None = None


@native
@dataclass
class Path:
    """Arrays which may be written to"""

    points: Vector[np.float64]
    grid: Matrix[np.int32] | None = None
