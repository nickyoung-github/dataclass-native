"""
The JSON format of JSON_FORMAT.md, as written and read in Python, and as pydantic reads and writes it. Run in pure
mode, and by test_bindings in strict and mixed modes.
"""

import datetime as dt
import json
import math
from collections.abc import Mapping
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

import numpy as np
import pytest
from pydantic import ConfigDict, TypeAdapter
from schemas.arrays import Curve, Surface
from schemas.common import Currency, Fund, Money, Party, Side
from schemas.kinds import Dealt, Graded, Kinds, Level, Link
from schemas.mutable import Address, Customer, Node, Order, Path
from schemas.scalars import Identified, Priced, Scheduled
from schemas.trades import Trade
from schemas.validated import Account, Holder

from dataclass_native import (
    DecimalPlaces,
    DiscriminatedUnion,
    Float32,
    Int8,
    NaiveDatetime,
    Shared,
    UInt8,
    from_json,
    to_json,
)
from dataclass_native.schema import SchemaError

UTC = dt.UTC
PARIS = dt.timezone(dt.timedelta(hours=1))
Price = Annotated[Decimal, DecimalPlaces(2)]
KNOWN = UUID("12345678-1234-5678-1234-567812345678")

# A type, a value of it, and the JSON it is written as
VALUES: list[tuple[Any, Any, str]] = [
    (bool, True, "true"),
    (int, -(2**63), "-9223372036854775808"),
    (Int8, 5, "5"),
    (float, 1.5, "1.5"),
    (float, 1.0, "1.0"),
    (float, 1e22, "1e+22"),
    (float, -math.inf, '"-Infinity"'),
    (Float32, 0.5, "0.5"),
    (str, 'é"\n', '"é\\"\\n"'),
    (bytes, b"\xfb\xff\xfe", '"-__-"'),
    (bytes, b"\x00", '"AA=="'),
    (tuple[UInt8, ...], (0, 255), '"AP8="'),
    (dt.date, dt.date(2026, 1, 2), '"2026-01-02"'),
    (dt.time, dt.time(3, 4, 5), '"03:04:05"'),
    (dt.time, dt.time(3, 4, 5, 6), '"03:04:05.000006"'),
    (
        dt.datetime,
        dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
        '"2026-01-02T03:04:05Z"',
    ),
    (
        dt.datetime,
        dt.datetime(2026, 1, 2, 3, 4, 5, 6, PARIS),
        '"2026-01-02T02:04:05.000006Z"',
    ),
    (NaiveDatetime, dt.datetime(2026, 1, 2, 3, 4, 5), '"2026-01-02T03:04:05"'),
    (NaiveDatetime, dt.datetime(1, 1, 1, 0, 0, 0, 7), '"0001-01-01T00:00:00.000007"'),
    (
        dt.timedelta,
        dt.timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=5),
        '"P1DT2H3M4.000005S"',
    ),
    (dt.timedelta, dt.timedelta(days=400), '"P400D"'),
    (dt.timedelta, dt.timedelta(microseconds=-1), '"-PT0.000001S"'),
    (dt.timedelta, dt.timedelta(minutes=90), '"PT1H30M"'),
    (dt.timedelta, dt.timedelta(0), '"PT0S"'),
    (UUID, KNOWN, '"12345678-1234-5678-1234-567812345678"'),
    (Price, Decimal("-1.5"), '"-1.50"'),
    # By value, if its values are strings or ints
    (Side, Side.SELL, '"sell"'),
    (Currency, Currency.EUR, "2"),
    (Level, Level.HIGH, '"high"'),
    (int | None, None, "null"),
    (tuple[int, ...], (3, 1), "[3,1]"),
    (tuple[int, str], (1, "a"), '[1,"a"]'),
    (frozenset[int], frozenset({3, 1, 2}), "[1,2,3]"),
    (Mapping[str, int], {"b": 1, "a": 2}, '{"a":2,"b":1}'),
    # A key which is not a string is the text of what it is written as
    (Mapping[int, bool], {10: True, 9: False}, '{"9":false,"10":true}'),
    (Mapping[dt.date, int], {dt.date(2026, 1, 2): 1}, '{"2026-01-02":1}'),
    (Mapping[Currency, Side], {Currency.EUR: Side.BUY}, '{"2":"buy"}'),
    (Mapping[bool, float], {True: 1.0, False: 0.5}, '{"false":0.5,"true":1.0}'),
    (Mapping[Price, int], {Decimal(2): 1}, '{"2.00":1}'),
    (int | float | str, 1, "1"),
    (int | float | str, 1.0, "1.0"),
    (int | float | str, "1", '"1"'),
    (float | None, math.inf, '"Infinity"'),
    # Each a string, but of a form of its own
    (dt.datetime | NaiveDatetime, dt.datetime(2026, 1, 2), '"2026-01-02T00:00:00"'),
    (
        dt.datetime | NaiveDatetime,
        dt.datetime(2026, 1, 2, tzinfo=UTC),
        '"2026-01-02T00:00:00Z"',
    ),
    (UUID | dt.date, dt.date(2026, 1, 2), '"2026-01-02"'),
    (UUID | Price | dt.timedelta | float, Decimal(3), '"3.00"'),
    (UUID | Price | dt.timedelta | float, -math.inf, '"-Infinity"'),
    (DiscriminatedUnion[str, bytes], b"\x00", '{"t":"bytes","v":"AA=="}'),
    (Money, Money(1.5, Currency.EUR), '{"amount":1.5,"currency":2}'),
]


@pytest.mark.parametrize(("tp", "value", "text"), VALUES)
def test_values(tp, value, text):
    # As UTF-8
    assert to_json(value, tp) == text.encode()
    result = from_json(tp, text)
    assert result == value and type(result) is type(value)
    assert from_json(tp, text.encode()) == value
    # And what it writes is JSON
    json.loads(text)


def _order() -> Order:
    customer = Customer("ann", Address("London", ("1 High St",)), 30, ("a",))
    return Order(customer, 9.5, (customer,), customer)


def test_classes():
    kinds = Kinds(
        octets=(0, 255),
        number=1.5,
        nested=((Money(1.0, Currency.USD),), ()),
        by_name={"b": (Side.SELL,), "a": ()},
        sides=frozenset({Side.SELL, Side.BUY}),
        pair=(-1, Money(4.0, Currency.GBP)),
        container={"m": Money(1.0, Currency.USD)},
        tagged=Side.SELL,
        blobs=(b"", b"\xff"),
    )
    assert json.loads(to_json(kinds)) == {
        "octets": "AP8=",
        "number": 1.5,
        "nested": [[{"amount": 1.0, "currency": 1}], []],
        "by_name": {"a": [], "b": ["sell"]},
        "sides": ["buy", "sell"],
        "pair": [-1, {"amount": 4.0, "currency": 3}],
        "container": {"m": {"amount": 1.0, "currency": 1}},
        "tagged": {"t": "schemas.common.Side", "v": "sell"},
        "blobs": ["", "_w=="],
    }
    values = (
        kinds,
        Kinds(),
        Graded(
            Level.HIGH,
            Side.SELL,
            (Currency.EUR,),
            frozenset({Level.LOW}),
            {Side.BUY: Level.HIGH},
            3,
        ),
        Scheduled(
            dt.datetime(2026, 5, 6, 7, 8, 9, 10),
            times=(dt.datetime.min, dt.datetime.max),
            by_time={dt.datetime(2026, 1, 1): "x"},
            either=dt.datetime(2026, 1, 1, tzinfo=PARIS),
            tagged=dt.datetime(2026, 1, 1),
        ),
        Priced(
            Decimal("1.5"), Decimal("0.000001"), by_price={Decimal(2): "two"}, either=7
        ),
        _order(),
        Node("a", Node("b", Node("c"))),
        Account(Holder("ann", Party("Acme", "LEI1", 3)), Money(1.0, Currency.USD)),
    )
    for value in values:
        text = to_json(value)
        assert from_json(type(value), text) == value
        # What is written depends only on the value
        assert to_json(from_json(type(value), text)) == text
    assert to_json(values[:2], tuple[Kinds, ...])[:11] == b'[{"octets":'


def test_arrays():
    curve = Curve(
        "usd", np.array([0.0, np.nan, np.inf]), octets=np.array([0, 255], np.uint8)
    )
    assert json.loads(to_json(curve)) == {
        "name": "usd",
        "points": [0.0, "NaN", "Infinity"],
        "weights": None,
        "ids": None,
        "octets": "AP8=",
    }
    surface = Surface(np.arange(6.0).reshape(2, 3), image=np.zeros((2, 0, 5), np.uint8))
    assert json.loads(to_json(surface))["values"] == [
        [2, 3],
        [0.0, 1.0, 2.0, 3.0, 4.0, 5.0],
    ]
    assert json.loads(to_json(surface))["image"] == [[2, 0, 5], ""]
    path = Path(np.arange(3.0), np.arange(6, dtype=np.int32).reshape(2, 3))
    for value in (curve, surface, path):
        result = from_json(type(value), to_json(value))
        assert result == value
    # As what it is read into may be written to, or not
    assert from_json(Path, to_json(path)).points.flags.writeable
    assert not from_json(Curve, to_json(curve)).points.flags.writeable
    with pytest.raises(ValueError, match="Surface.values cannot be read"):
        from_json(Surface, '{"values": [[2, 2], [1.0, 2.0]]}')


def test_shared_is_written_where_held():
    party = Party("Acme", "LEI1", 3)
    holders = (Holder("ann", party), Holder("bob", party))
    text = to_json(holders, tuple[Holder, ...])
    assert text.count(b'"lei":"LEI1"') == 2
    read = from_json(tuple[Holder, ...], text)
    # Equal, but no longer the one object
    assert read == holders and read[0].party is not read[1].party
    # Of one of several classes, it says which
    fund = Fund("Fund", "Ann")
    dealt = Dealt(party, (fund, party), fund)
    assert json.loads(to_json(dealt))["others"][1] == {
        "t": "party.v1",
        "v": {"name": "Acme", "lei": "LEI1", "rating": 3},
    }
    read_dealt = from_json(Dealt, to_json(dealt))
    assert read_dealt == dealt and type(read_dealt.last) is Fund
    link = Link("a", Link("b"))
    assert to_json(link) == b'{"name":"a","next":{"name":"b","next":null}}'
    assert from_json(Link, to_json(link)) == link


def test_reading():
    # A field which is not written takes its default, and what is not a field is ignored
    assert from_json(Money, '{"amount": 2, "other": [1, {"a": null}]}') == Money(2.0)
    assert from_json(Money, ' {\n"currency" : 3 , "amount":1e2}\t') == Money(
        100.0, Currency.GBP
    )
    with pytest.raises(ValueError, match="Money cannot be read: "):
        from_json(Money, '{"currency": 3}')
    # A float from a number of either kind, but not an int from one with a fraction
    assert from_json(tuple[float, ...], '[1, -0, 2.5, 1E2, "NaN"]')[:4] == (
        1.0,
        0.0,
        2.5,
        100.0,
    )
    assert from_json(bytes, '"+//+"') == from_json(bytes, '"-__-"') == b"\xfb\xff\xfe"
    instant = dt.datetime(2026, 1, 2, 2, 4, 5, 500000, UTC)
    for text in (
        '"2026-01-02T03:04:05.5+01:00"',
        '"2026-01-02T02:04:05.500000Z"',
        '"2026-01-01T21:04:05.5-05:00"',
    ):
        result = from_json(dt.datetime, text)
        assert result == instant and result.utcoffset() == dt.timedelta(0)
    # As pydantic writes one of a year or more
    assert from_json(dt.timedelta, '"P1Y35D"') == dt.timedelta(days=400)
    assert from_json(dt.timedelta, '"-PT36H0.5S"') == -dt.timedelta(
        hours=36, seconds=0.5
    )
    assert from_json(Price, '"2"') == from_json(Price, '"2.000"') == Decimal(2)
    assert from_json(frozenset[int], "[3, 1]") == {1, 3}
    assert from_json(UUID, f'"{str(KNOWN).upper()}"') == KNOWN


@pytest.mark.parametrize(
    ("tp", "text"),
    [
        (int, "1.0"),
        (int, "1e2"),
        (int, '"1"'),
        (int, "true"),
        (int, "9223372036854775808"),
        (Int8, "128"),
        (bool, "1"),
        (float, '"1.5"'),
        (float, '"nan"'),
        (float, "true"),
        (str, "1"),
        (bytes, '"a"'),
        (bytes, '"a b="'),
        (dt.date, '"2026-1-2"'),
        (dt.date, '"2026-02-30"'),
        (dt.date, '"2026-01-02T00:00:00"'),
        (dt.time, '"03:04"'),
        (dt.time, '"03:04:05Z"'),
        (dt.datetime, '"2026-01-02T03:04:05"'),
        (dt.datetime, '"2026-01-02 03:04:05Z"'),
        (dt.datetime, '"2026-01-02T03:04:05.1234567Z"'),
        (dt.datetime, "1767323045"),
        (NaiveDatetime, '"2026-01-02T03:04:05Z"'),
        (dt.timedelta, '"P"'),
        (dt.timedelta, '"PT"'),
        (dt.timedelta, '"P1DT"'),
        (dt.timedelta, '"1D"'),
        (dt.timedelta, '"P1W"'),
        (dt.timedelta, '"PT1.5H"'),
        (dt.timedelta, "5"),
        (dt.timedelta, '"P9999999999D"'),
        (UUID, '"12345678123456781234567812345678"'),
        (UUID, '"12345678-1234-5678-1234-56781234567g"'),
        (Price, '"1.505"'),
        (Price, "1.5"),
        (Side, '"SELL"'),
        (Side, "1"),
        (Currency, '"EUR"'),
        (Currency, '"2"'),
        (Currency, "2.0"),
        (Currency, "true"),
        (int | None, '"null"'),
        (tuple[int, ...], "{}"),
        (tuple[int, str], "[1]"),
        (frozenset[int], "[1, 1]"),
        (Mapping[int, str], '{"01": "a"}'),
        (Mapping[int, str], '{"1.0": "a"}'),
        (Mapping[bool, int], '{"True": 1}'),
        (Mapping[str, int], "[]"),
        (int | float | str, "true"),
        (int | str, "1.5"),
        (dt.datetime | NaiveDatetime, '"2026-01-02"'),
        (DiscriminatedUnion[str, bytes], '"a"'),
        (DiscriminatedUnion[str, bytes], '{"t": "int", "v": 1}'),
        (DiscriminatedUnion[str, bytes], '{"t": "str", "v": "a", "w": 1}'),
        (Money, "[1.5, 2]"),
        (Money, '{"amount": "1.5"}'),
    ],
)
def test_invalid_data(tp, text):
    with pytest.raises(ValueError, match="cannot be read|The data is not a "):
        from_json(tp, text)


@pytest.mark.parametrize(
    "text", ["", "{", "[1,]", "NaN", "[Infinity]", '{"a": 1, "a": 2}', "1 2", "'a'"]
)
def test_data_which_is_not_json(text):
    with pytest.raises(ValueError, match="The data is not JSON: "):
        from_json(Mapping[str, int], text)


@pytest.mark.parametrize(
    ("tp", "value"),
    [
        (int, 1.0),
        (int, True),
        (Int8, 128),
        (float, "1.0"),
        (Float32, 1e39),
        (str, "\ud800"),
        (bytes, "a"),
        (dt.datetime, dt.datetime(2026, 1, 2)),
        (NaiveDatetime, dt.datetime(2026, 1, 2, tzinfo=UTC)),
        (dt.time, dt.time(1, tzinfo=UTC)),
        (Price, Decimal("1.505")),
        (Price, Decimal("NaN")),
        (Side, "SELL"),
        (tuple[int, ...], [1]),
        (frozenset[int], {1}),
        (Mapping[str, int], {1: 1}),
        # Which would be read as the string it is written as
        (float | str, math.nan),
        (Money, Party("Acme", "LEI1", 3)),
    ],
)
def test_invalid_values(tp, value):
    with pytest.raises(TypeError, match="cannot be "):
        to_json(value, tp)


@pytest.mark.parametrize(
    ("tp", "members"),
    [
        (str | dt.date, "Str.. and Date.."),
        (bytes | str, "Bytes.. and Str.."),
        (UUID | str, "Uuid.. and Str.."),
        (Side | dt.datetime, "EnumRef.*Side.* and DateTime.."),
        (Currency | int, "EnumRef.*Currency.* and Int"),
        (tuple[UInt8, ...] | Price, "Sequence.* and Decimal"),
        (Shared[Party | Fund], "Shared.*Party.* and Shared.*Fund"),
    ],
)
def test_unions_which_json_cannot_tell_apart(tp, members):
    with pytest.raises(
        SchemaError, match=f"cannot be written as JSON, as union members {members}"
    ):
        to_json(None, tp | None)
    # Which it says to use: of Shared classes, within Shared
    use = (
        "Shared.DiscriminatedUnion.A, B.."
        if "Shared" in members
        else "DiscriminatedUnion$"
    )
    with pytest.raises(SchemaError, match=f"cannot be told apart in it: use {use}"):
        from_json(tp, "null")
    # As is a class which has one, when it is first written or read
    for cls in (Trade, Identified):
        with pytest.raises(
            SchemaError, match=f"{cls.__name__}\\.\\w+: cannot be written as JSON"
        ):
            from_json(cls, "{}")


def test_objects_which_are_not_frozen():
    order = _order()
    text = to_json(order)
    read = from_json(Order, text)
    # An object for each time it was held
    assert read == order and read.customer is not read.others[0]
    held = Node("a", Node("b"))
    assert held.next is not None
    held.next.next = held
    with pytest.raises(ValueError, match="An object which holds itself"):
        to_json(held)
    held.next = None


# What pydantic needs to be told, to write and read bytes and floats which are not finite as this does
CONFIG = ConfigDict(
    ser_json_bytes="base64", val_json_bytes="base64", ser_json_inf_nan="strings"
)


# Which pydantic writes as its member, and as an array of numbers
NOT_AS_PYDANTIC = (DiscriminatedUnion[str, bytes], tuple[UInt8, ...], Money)
# Nor what it wrote itself: a key which is of an enum of ints
PYDANTIC_DOES_NOT_READ = (Mapping[Currency, Side],)


@pytest.mark.parametrize(
    ("tp", "value"),
    [(tp, value) for tp, value, _ in VALUES if tp not in NOT_AS_PYDANTIC],
)
def test_pydantic_reads_and_writes_values(tp, value):
    adapter = TypeAdapter(tp, config=CONFIG)
    if tp not in PYDANTIC_DOES_NOT_READ:
        assert adapter.validate_json(to_json(value, tp)) == value
    assert from_json(tp, adapter.dump_json(value)) == value


def test_pydantic_reads_and_writes_classes():
    party = Party("Acme", "LEI1", 3)
    values = (
        Money(1.5, Currency.EUR),
        Graded(
            Level.HIGH,
            Side.SELL,
            (Currency.EUR,),
            frozenset({Level.LOW}),
            {Side.BUY: Level.HIGH},
            3,
        ),
        Holder("ann", party, 7),
        Account(
            Holder("ann", party), Money(1.0, Currency.USD), 5, 0.25, ("a",), Side.SELL
        ),
        Address("London", ("1 High St",)),
    )
    for value in values:
        adapter = TypeAdapter(type(value))
        made = adapter.validate_json(to_json(value))
        assert made == value, value
        assert from_json(type(value), adapter.dump_json(value)) == value
