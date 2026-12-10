"""pydantic models of the same fields as some of the classes of schemas, to compare them with in performance.py"""

import datetime as dt
from collections.abc import Mapping

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from schemas.common import Currency, Side

from dataclass_native import DiscriminatedUnion, Float32, Int32, Shared, UInt8

__all__ = [
    "Address",
    "Cash",
    "Currency",
    "Curve",
    "Customer",
    "Money",
    "Party",
    "Side",
    "Trade",
    "ValidatingCustomer",
]

FROZEN = ConfigDict(frozen=True)


class Money(BaseModel):
    model_config = FROZEN

    amount: float
    currency: Currency = Currency.USD


class Party(BaseModel):
    model_config = FROZEN

    name: str
    lei: str | None = None
    rating: Int32 = 0


class Fund(Party):
    manager: str = ""


class Cash(BaseModel):
    model_config = FROZEN

    money: Money


class Bond(BaseModel):
    model_config = FROZEN

    isin: str
    coupon: Float32 = 0.05


class Trade(BaseModel):
    model_config = FROZEN

    id: int
    side: Side
    instrument: DiscriminatedUnion[Cash, Bond]
    counterparty: Shared[Party | Fund]
    price: Money = Money(amount=100.0, currency=Currency.EUR)
    quantity: float = 1
    flags: UInt8 = 255
    tags: tuple[str, ...] = ("a\nb", 'q"uote', "café")
    labels: frozenset[str] = frozenset({"x", "y"})
    limits: Mapping[Currency, float] = Field(default_factory=dict)
    pair: tuple[int, str] = (1, "one")
    payload: bytes = b"\x00\x01"
    note: str | int | None = "n/a"
    trade_date: dt.date = dt.date(2026, 11, 27)
    cut_off: dt.time = dt.time(16, 30)
    executed: dt.datetime = dt.datetime(2026, 11, 27, 12, 0, tzinfo=dt.UTC)
    settle_lag: dt.timedelta = dt.timedelta(days=2)
    broker: Shared[Party] | None = None
    parties: tuple[Shared[Party], ...] = ()


class Address(BaseModel):
    model_config = FROZEN

    city: str
    lines: tuple[str, ...] = ()


class Customer(BaseModel):
    """Not frozen. A field is not validated when it is set, as pydantic has it by default"""

    name: str
    address: Address
    age: int = 0
    tags: tuple[str, ...] = ()
    previous: tuple[Address, ...] = ()


class ValidatingCustomer(Customer):
    """Whose fields are validated when they are set"""

    model_config = ConfigDict(validate_assignment=True)


class Curve(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    name: str
    points: np.ndarray
