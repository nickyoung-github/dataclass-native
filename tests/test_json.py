"""
The JSON format of JSON_FORMAT.md, as written and read in Python, and as pydantic reads and writes it. Run in pure
mode, and by test_bindings in strict and mixed modes: and again by test_json_in_python, as what is held in Python is
here written and read by pydantic, which is installed where this is tested.
"""

import datetime as dt
import json
import math
import sys
import warnings
from collections.abc import Mapping
from decimal import Decimal
from types import MappingProxyType
from typing import Annotated, Any
from uuid import UUID

import numpy as np
import pytest
from pydantic import ConfigDict, TypeAdapter
from schemas.arrays import Curve, Surface
from schemas.common import Currency, Fund, Money, Party, Side
from schemas.kinds import Dealt, Graded, Kinds, Level, Link
from schemas.mutable import Address, Customer, Node, Order, Path
from schemas.scalars import Everything, Identified, Priced, Scheduled
from schemas.trades import Trade
from schemas.validated import Account, Holder

from dataclass_native import (
    DecimalPlaces,
    DiscriminatedUnion,
    Float32,
    Int8,
    Mode,
    NaiveDatetime,
    Shared,
    UInt8,
    from_json,
    mode,
    to_json,
)
from dataclass_native import _json as codec
from dataclass_native._json import read, write
from dataclass_native.schema import SchemaError


def _by_pydantic(tp: Any) -> bool:
    """Whether pydantic writes and reads the type: which is then as JSON_FORMAT.md says of it"""
    return codec._by_pydantic(tp) is not None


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
    written = to_json(value, tp)
    if tp in (float, dt.timedelta) and _by_pydantic(tp):
        # A float as its version writes one, and a timedelta of a year or more with its years
        assert read(tp, written) == value
    else:
        assert written == text.encode()
    assert write(value, tp) == text.encode()
    result = from_json(tp, text)
    assert result == value and type(result) is type(value)
    assert from_json(tp, text.encode()) == value
    # And what it writes is JSON
    json.loads(text)


def _round_trip(value: Any) -> Any:
    data = to_json(value)
    result = from_json(type(value), data)
    assert result == value
    # What is written depends only on the value
    assert to_json(result) == data
    # The implementation in Python, which that used may not be, reads the same, and what it writes is read the same
    assert read(type(value), data) == value
    assert from_json(type(value), write(value)) == value
    if not _by_pydantic(type(value)):
        # And it writes the same: as pydantic does but a float, and a timedelta of a year or more
        assert write(value) == data
    return result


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
        _round_trip(value)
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
        _round_trip(value)
    # As what it is read into may be written to, or not
    assert from_json(Path, to_json(path)).points.flags.writeable
    assert not from_json(Curve, to_json(curve)).points.flags.writeable
    with pytest.raises(
        ValueError, match="Surface.values cannot be read|The data is not a Surface"
    ):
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
    read_dealt = _round_trip(dealt)
    assert type(read_dealt.last) is Fund
    link = Link("a", Link("b"))
    assert to_json(link) == b'{"name":"a","next":{"name":"b","next":null}}'
    assert from_json(Link, to_json(link)) == link


def test_reading():
    # A field which is not written takes its default, and what is not a field is ignored
    assert from_json(Money, '{"amount": 2, "other": [1, {"a": null}]}') == Money(2.0)
    assert from_json(Money, ' {\n"currency" : 3 , "amount":1e2}\t') == Money(
        100.0, Currency.GBP
    )
    with pytest.raises(
        ValueError, match="Money cannot be read: |The data is not a Money"
    ):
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


# A key twice
TWICE = '{"a": 1, "a": 2}'


@pytest.mark.parametrize(
    "text", ["", "{", "[1,]", "NaN", "[Infinity]", TWICE, "1 2", "'a'"]
)
def test_data_which_is_not_json(text):
    tp = Mapping[str, int]
    with pytest.raises(ValueError, match="The data is not JSON: "):
        read(tp, text)
    if text == TWICE and _by_pydantic(tp):
        # Of which pydantic reads the last
        assert from_json(tp, text) == {"a": 2}
    else:
        with pytest.raises(ValueError, match="The data is not JSON: "):
            from_json(tp, text)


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
        # Which pydantic would write: as null, or as what it takes them for
        (str, None),
        (float, None),
        (bool, None),
        (dt.date, None),
        (dt.timedelta, None),
        (UUID, None),
        (Side, None),
        (int | str, None),
        (tuple[str, ...], ("a", None)),
        (tuple[float, ...], None),
        (frozenset[str], frozenset({None})),
        (Mapping[str, str], {"a": None}),
        (Mapping[str, Money], {"a": None}),
        (float, True),
        (float, Decimal("1.5")),
        (float, np.float64(1.5)),
        (tuple[float, ...], (1.5, False)),
        (bool, 1),
        (str, Level.HIGH),
        (dt.date, dt.datetime(2026, 1, 2)),
        (tuple[int, str], (1, "a", 2)),
        (int | str, 1.5),
        (DiscriminatedUnion[str, bytes], 1),
    ],
)
def test_invalid_values(tp, value):
    with warnings.catch_warnings(record=True) as warned:
        warnings.simplefilter("always")
        with pytest.raises(TypeError, match="cannot be "):
            to_json(value, tp)
    # As pydantic does, of a value which it wrote as whatever it is
    assert not warned


def test_values_which_are_not_of_the_type_exactly():
    # An int is written as the float it is: and as an int, where it may be either
    assert to_json(1, float) == to_json(1, float | str) == b"1.0"
    assert to_json((1, 2.5), tuple[float, ...]) == b"[1.0,2.5]"
    assert to_json(1, float | int) == b"1" and to_json(1.0, float | int) == b"1.0"
    # An enum's member may be given as its value, and a mapping be of any kind
    assert to_json(2, Currency) == b"2"
    assert to_json(MappingProxyType({"b": 1, "a": 2}), Mapping[str, int]) == (
        b'{"a":2,"b":1}'
    )
    # A datetime is written in UTC, and read as in it, whatever its offset
    there = dt.datetime(2026, 1, 2, 3, 4, 5, tzinfo=PARIS)
    assert to_json((there,), tuple[dt.datetime, ...]) == b'["2026-01-02T02:04:05Z"]'
    read_ = from_json(dt.datetime, '"2026-01-02T03:04:05+01:00"')
    assert read_ == there and read_.tzinfo is UTC


def test_pydantic_need_not_be_installed(monkeypatch):
    # As an import of it then fails
    monkeypatch.setitem(sys.modules, "dataclass_native._pydantic", None)
    monkeypatch.setattr(codec, "_by_pydantic", codec._pydantic_codec())
    assert not _by_pydantic(int)
    assert to_json((1, 2), tuple[int, ...]) == b"[1,2]"
    assert from_json(tuple[int, ...], "[1,2]") == (1, 2)


def test_pydantic_writes_and_reads_what_is_held_in_python(make_module):
    """Where it may: which test_json_in_python has it not, so each of these is also of the Python alone"""
    from dataclass_native._pydantic import codec as by_pydantic

    # A type of no class, in any mode
    assert by_pydantic(tuple[int, ...]) and by_pydantic(Mapping[str, float] | None)
    # Not what cannot be written, which the Python says: nor a type which has no hash, if any is given
    assert by_pydantic(Trade) is None and by_pydantic([int]) is None
    if mode() is not Mode.PURE:
        return
    # A class held in Python, but one which validates what it is made from
    assert by_pydantic(Order) and by_pydantic(Everything)
    assert by_pydantic(Account) is None and by_pydantic(tuple[Holder, ...]) is None

    module = make_module("""
        from dataclasses import dataclass, field
        from dataclass_native import native
        from schemas.mutable import Address

        @native
        @dataclass
        class Counted:
            name: str
            tags: tuple[str, ...] = field(default_factory=tuple)
            where: Address = Address("London")

            def __post_init__(self):
                self.made = True

        @native
        @dataclass(frozen=True)
        class Sized:
            name: str
            size: int = field(default=3, init=False)

        class Flat(Address):
            pass
    """)
    # One is made as Python makes it: with its defaults, and what it does once made
    counted = from_json(module.Counted, '{"name": "a", "other": 1}')
    assert counted == module.Counted("a") and counted.made and counted.tags == ()
    assert counted.where is module.Counted.where
    # Which pydantic does not, of a class with a field that it is not made from
    assert by_pydantic(module.Counted) and by_pydantic(module.Sized) is None
    sized = module.Sized("a")
    assert from_json(module.Sized, to_json(sized)[:11] + b"}") == sized
    # A subclass is another class
    for value, tp in (
        (module.Flat("x"), Address),
        (Customer("ann", module.Flat("x")), Customer),
        (module.Counted("a", where=module.Flat("x")), None),
    ):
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
    result = _round_trip(order)
    # An object for each time it was held
    assert result.customer is not result.others[0]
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


# Which pydantic writes as an array of numbers, and by the number of its currency's name
NOT_AS_PYDANTIC = (tuple[UInt8, ...], Money)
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


def test_tags_are_those_pydantic_addons_gives():
    """By which pydantic writes a DiscriminatedUnion as this does: of a size of number, and of a class given one"""
    from pydantic_addons import tag

    from dataclass_native import Float64, Int64, UInt64
    from dataclass_native.introspect import _tag, resolve

    scalars = (bool, int, Int8, Int64, UInt8, UInt64, float, Float32, Float64, str)
    others = (bytes, dt.date, dt.time, dt.datetime, NaiveDatetime, dt.timedelta, UUID)
    for tp in (*scalars, *others, Price, Side, Currency, Money, Party, Shared[Party]):
        assert tag(tp) == _tag(resolve(tp, "here")), tp
    assert tag(Party) == "party.v1" and tag(UInt8) == "uint8"
    adapter = TypeAdapter(DiscriminatedUnion[Int8, Float32, str])
    for value, text in ((5, '{"t":"int8","v":5}'), (0.5, '{"t":"float32","v":0.5}')):
        assert to_json(value, DiscriminatedUnion[Int8, Float32, str]) == text.encode()
        assert adapter.dump_json(value) == text.encode()
        assert adapter.validate_json(text) == value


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
        # With a DiscriminatedUnion, which pydantic-addons tells pydantic to write as this does: of a class, of
        # an int, and of classes which are Shared, one of them of a tag of its own
        _order(),
        Order(Customer("ann", Address("London")), 1.0, (), 7),
        Dealt(party, (Fund("F", "L2", 1, "Ann"), party)),
        Scheduled(dt.datetime(2026, 5, 6), tagged=dt.datetime(2026, 1, 1)),
        Priced(Decimal("1.50"), Decimal("0.000001"), tagged=Decimal("8.25")),
    )
    for value in values:
        adapter = TypeAdapter(type(value))
        made = adapter.validate_json(to_json(value))
        assert made == value, value
        assert from_json(type(value), adapter.dump_json(value)) == value


def _everything() -> Everything:
    day, at = dt.date(2026, 1, 2), dt.time(3, 4, 5, 6)
    instant = dt.datetime(2026, 1, 2, 3, 4, 5, 6, PARIS)
    local = dt.datetime(2026, 1, 2, 3, 4, 5)
    length = dt.timedelta(days=1, hours=2, minutes=3, seconds=4, microseconds=5)
    return Everything(
        True,
        -128,
        2**64 - 1,
        1e22,
        0.5,
        'é"\n\x01😀',
        b"\xfb\xff\xfe",
        day,
        at,
        instant,
        local,
        -length,
        KNOWN,
        Decimal("-1.5"),
        Side.SELL,
        Currency.GBP,
        by_whole={10: True, -9: False},
        by_flag={True: 1.0, False: 0.5},
        by_real={1.5: 1, -0.25: 2, 1e22: 3, math.inf: 4, -math.inf: 5},
        by_text={"b": "x", 'a"': "y", "é": ""},
        by_data={b"\x00": 1, b"": 2},
        by_day={day: at, dt.date.min: dt.time.max},
        by_at={at: 1, dt.time(): 2},
        by_instant={
            instant: length,
            dt.datetime(1970, 1, 1, tzinfo=UTC): dt.timedelta(),
        },
        by_local={local: 1, dt.datetime.max: 2},
        by_length={length: 1, -length: 2, dt.timedelta(): 3},
        by_id={KNOWN: "known", UUID(int=0): ""},
        by_price={Decimal(2): 1, Decimal("-0.01"): 2},
        by_side={Side.SELL: Currency.EUR, Side.BUY: Currency.USD},
        by_currency={Currency.GBP: Side.SELL, Currency.USD: Side.BUY},
        lengths=frozenset({length, -length, dt.timedelta(minutes=90)}),
        reals=(
            1.0,
            math.inf,
            -0.0,
            5e-324,
            123456789012345680.0,
            1e15,
            1e16,
            1e-4,
            1e-5,
        ),
        either=local,
        pair=(KNOWN, Decimal(2)),
    )


def test_every_scalar():
    value = _everything()
    made = json.loads(to_json(value))
    assert made["text"] == value.text and made["by_text"] == {
        'a"': "y",
        "b": "x",
        "é": "",
    }
    assert list(made["by_real"]) == ["-Infinity", "-0.25", "1.5", "1e+22", "Infinity"]
    assert list(made["by_flag"]) == ["false", "true"] and list(made["by_whole"]) == [
        "-9",
        "10",
    ]
    assert made["by_currency"] == {"1": "buy", "3": "sell"} and made["currency"] == 3
    # As Python writes a float: but by pydantic, which writes one as its version does
    written = write(value) if _by_pydantic(Everything) else to_json(value)
    assert written.count(b'[1.0,"Infinity",-0.0,5e-324,1.2345678901234568e+17,') == 1
    assert b"1000000000000000.0,1e+16,0.0001,1e-05]" in written
    _round_trip(value)
    _round_trip(Everything())
    for either in (dt.datetime(2026, 1, 2, tzinfo=UTC), 2.5, math.inf, None):
        _round_trip(Everything(either=either))
    # Which is not equal to itself, so is told by what it is written as
    nan = Everything(
        real=math.nan, reals=(math.nan,), by_real={math.nan: 1}, either=math.nan
    )
    assert to_json(from_json(Everything, to_json(nan))) == to_json(nan) == write(nan)
    assert json.loads(to_json(nan))["by_real"] == {"NaN": 1}


# Of a field of Everything, JSON which it may or may not be read from
FRAGMENTS: dict[str, list[str]] = {
    "flag": ["true", "false", "1", '"true"', "null", "tru"],
    "whole": [
        "5",
        "-128",
        "127",
        "128",
        "-129",
        "1.0",
        "1e0",
        '"1"',
        "true",
        "-0",
        "01",
        "+1",
        "- 1",
    ],
    "big": ["18446744073709551615", "18446744073709551616", "-1", "-0", "0"],
    "real": [
        "1",
        "-0",
        "2.5",
        "1E2",
        "1e+2",
        "1e400",
        "-1e400",
        "1e-400",
        '"NaN"',
        '"Infinity"',
        '"-Infinity"',
        '"nan"',
        '"1.5"',
        "true",
        "123456789012345678901234567890",
        "1.",
        ".5",
        "1e",
        "0x10",
        "NaN",
        "Infinity",
    ],
    "single": [
        "0.5",
        "1e39",
        "-1e39",
        "1e-50",
        '"Infinity"',
        "3.4028234664e38",
        "3.5e38",
        "3.4028235677973362e38",
        "3.4028235677973366e38",
    ],
    "text": [
        '"a"',
        '"\\u00e9\\ud83d\\ude00\\n\\/\\b\\f\\r\\t\\\\\\""',
        '"\\ud800"',
        '"\\ude00\\ud83d"',
        '"\\ud83dx"',
        "1",
        '"a\tb"',
        '"\\x41"',
        '"\\u12"',
        '"abc',
        '"\\u00zz"',
    ],
    "data": [
        '"-__-"',
        '"+//+"',
        '"-_/+"',
        '"AA=="',
        '"AA="',
        '"A"',
        '"AA==AA=="',
        '"a b="',
        '""',
        '"===="',
        '"A==="',
        "1",
    ],
    "day": [
        '"2026-01-02"',
        '"2026-1-2"',
        '"2026-02-30"',
        '"2024-02-29"',
        '"0000-01-01"',
        '"0001-01-01"',
        '"2026-01-02T00:00:00"',
        '"9999-12-31"',
        "20260102",
        '"2026-13-01"',
        '"2026/01/02"',
    ],
    "at": [
        '"03:04:05"',
        '"03:04:05.5"',
        '"03:04:05.123456"',
        '"03:04:05.1234567"',
        '"24:00:00"',
        '"23:59:59"',
        '"03:04"',
        '"03:04:05Z"',
        '"03:04:60"',
        '"03:60:00"',
        '"03:04:05."',
        '"3:04:05"',
    ],
    "instant": [
        '"2026-01-02T03:04:05Z"',
        '"2026-01-02T03:04:05.5+01:00"',
        '"2026-01-02T03:04:05-23:59"',
        '"2026-01-02T03:04:05+24:00"',
        '"2026-01-02T03:04:05+00:60"',
        '"2026-01-02T03:04:05"',
        '"2026-01-02 03:04:05Z"',
        '"2026-01-02T03:04:05z"',
        '"0001-01-01T00:00:00+01:00"',
        '"0001-01-01T00:00:00-01:00"',
        '"9999-12-31T23:59:59-01:00"',
        '"9999-12-31T23:59:59.999999Z"',
        '"2026-01-02T24:00:00Z"',
        "1767323045",
        '"2026-01-02T03:04:05+0100"',
    ],
    "local": [
        '"2026-01-02T03:04:05"',
        '"2026-01-02T03:04:05.000007"',
        '"2026-01-02T03:04:05Z"',
        '"2026-01-02"',
        '"2026-01-02T03:04"',
        '"0001-01-01T00:00:00"',
        '"9999-12-31T23:59:59.999999"',
    ],
    "length": [
        '"P1DT2H3M4.000005S"',
        '"-PT0.000001S"',
        '"PT0S"',
        '"P1Y35D"',
        '"PT36H"',
        '"P"',
        '"PT"',
        '"P1DT"',
        '"1D"',
        '"P1W"',
        '"PT1.5H"',
        '"PT1.5S"',
        '"PT1.1234567S"',
        '"PT1.S"',
        '"PT.5S"',
        '"P9999999999D"',
        '"P1D1Y"',
        '"PT1S1M"',
        '"P1H"',
        '"PT1D"',
        '"--P1D"',
        '"P-1D"',
        '"P0D"',
        '"PT1M2S"',
        '"P1DT1H1H"',
        '"PT1HT1M"',
        '"p1d"',
        '"P1D "',
        "5",
        '"P106751990DT23H59M59.999999S"',
    ],
    "id": [
        '"12345678-1234-5678-1234-567812345678"',
        '"12345678-1234-5678-1234-567812345678"'.upper(),
        '"12345678123456781234567812345678"',
        '"12345678-1234-5678-1234-56781234567g"',
        '""',
        '"12345678-1234-5678-1234-5678123456789"',
        '"12345678-1234-5678-12345-67812345678"',
    ],
    "price": [
        '"2"',
        '"2.000"',
        '"-1.50"',
        '"1.505"',
        '"1e2"',
        '"+1"',
        '"."',
        '"1."',
        '".5"',
        '"10000000000000000"',
        '"9999999999999999.99"',
        '"0002"',
        '"-0"',
        "1.5",
        '""',
        '"-"',
        '"1,5"',
    ],
    "side": ['"sell"', '"SELL"', "1", '"buy "', "null"],
    "currency": ["2", '"2"', "2.0", "4", '"EUR"', "true", "-0", "02"],
    "by_whole": [
        '{"1": true, "-2": false}',
        '{"01": true}',
        '{"1.0": true}',
        '{" 1": true}',
        '{"+1": true}',
        '{"1": 1}',
        '{"-0": true}',
    ],
    "by_flag": ['{"true": 1, "false": 2.5}', '{"True": 1}', '{"1": 1}'],
    "by_real": [
        '{"1.5": 1, "1": 2, "1e2": 3, "Infinity": 4, " 2.0 ": 5, "-0": 6}',
        '{"NaN": 1}',
        '{"1.0": 1, "1": 2}',
        '{"x": 1}',
        '{"1e400": 1}',
        '{"0x10": 1}',
        '{"": 1}',
        '{"1 2": 1}',
    ],
    "by_text": [
        '{"a": "b", "": "c"}',
        '{"a": 1}',
        '{"a": "b", "a": "c"}',
        '{"\\u0061": "b", "a": "c"}',
        "{1: 2}",
        '{"a" "b"}',
        '{"a": "b",}',
    ],
    "by_data": ['{"AA==": 1, "": 2}', '{"A": 1}'],
    "by_day": [
        '{"2026-01-02": "03:04:05"}',
        '{"2026-01-02": "3:04:05"}',
        '{"2026-1-2": "03:04:05"}',
    ],
    "by_at": [
        '{"03:04:05": 1, "03:04:05.000000": 2}',
        '{"03:04:05": 1, "03:04:06": 2}',
    ],
    "by_instant": [
        '{"2026-01-02T03:04:05+01:00": "PT1S"}',
        '{"2026-01-02T03:04:05": "PT1S"}',
    ],
    "by_local": ['{"2026-01-02T03:04:05": 1}', '{"2026-01-02T03:04:05Z": 1}'],
    "by_length": ['{"PT1S": 1, "-PT1S": 2}', '{"PT60S": 1, "PT1M": 2}', '{"1": 1}'],
    "by_id": ['{"12345678-1234-5678-1234-567812345678": ""}', '{"x": ""}'],
    "by_price": ['{"2": 1, "2.5": 2}', '{"2": 1, "2.00": 2}', '{"2.505": 1}'],
    "by_side": ['{"sell": 2}', '{"SELL": 2}', '{"sell": "2"}'],
    "by_currency": ['{"2": "buy"}', '{"EUR": "buy"}', '{"2": "BUY"}', '{"2.0": "buy"}'],
    "lengths": ['["PT1S", "PT2S"]', '["PT1S", "PT1.0S"]', "{}", '["PT1S" "PT2S"]'],
    "reals": [
        '[1, 2.5, "NaN", -0.0]',
        "[1,]",
        "[,1]",
        "[1 2]",
        "[",
        "[1",
        '["1"]',
        "[[1]]",
    ],
    "either": [
        '"2026-01-02T03:04:05Z"',
        '"2026-01-02T03:04:05"',
        "1.5",
        "2",
        '"NaN"',
        '"Infinity"',
        '"2026-01-02"',
        "true",
        "null",
        '"x"',
        "[]",
    ],
    "pair": [
        '["12345678-1234-5678-1234-567812345678", "2.5"]',
        '["12345678-1234-5678-1234-567812345678"]',
        '["12345678-1234-5678-1234-567812345678", "2.5", 1]',
        "null",
        "{}",
        "[]",
    ],
}


# Those of by_text with a key twice
KEY_TWICE = ('{"a": "b", "a": "c"}', '{"\\u0061": "b", "a": "c"}')


def _outcome(reading: Any, text: str | bytes) -> bytes | None:
    """What was read, as it is written: or None if it was not read"""
    try:
        return write(reading(Everything, text))
    except ValueError:
        return None


@pytest.mark.parametrize(
    ("name", "fragment"), [(n, f) for n, fs in FRAGMENTS.items() for f in fs]
)
def test_both_read_the_same(name, fragment):
    # Within what is ignored, and of any spacing
    text = f' {{"other": [{{"a": null}}, 1e5], "{name}" :\n{fragment} }}'
    if fragment in KEY_TWICE and _by_pydantic(Everything):
        # Which the Python does not read: of which pydantic reads the last
        assert from_json(Everything, text).by_text == {"a": "c"}
        assert _outcome(read, text) is None
        return
    # The implementation in Python, which that used may not be, reads the same or neither does
    assert _outcome(from_json, text) == _outcome(read, text)
    assert _outcome(from_json, text.encode()) == _outcome(read, text)


def test_what_is_read_and_what_is_not():
    """That of test_both_read_the_same which is read: so that neither reading is not what it tests"""
    valid = {
        name: [f for f in fragments if _outcome(read, f'{{"{name}": {f}}}') is not None]
        for name, fragments in FRAGMENTS.items()
    }
    assert {name: len(fragments) for name, fragments in valid.items()} == {
        "flag": 2, "whole": 4, "big": 3, "real": 10, "single": 5, "text": 2, "data": 5, "day": 4, "at": 4,
        "instant": 5, "local": 4, "length": 9, "id": 2, "price": 6, "side": 1, "currency": 1, "by_whole": 2,
        "by_flag": 1, "by_real": 2, "by_text": 1, "by_data": 1, "by_day": 1, "by_at": 1, "by_instant": 1,
        "by_local": 1, "by_length": 1, "by_id": 1, "by_price": 1, "by_side": 1, "by_currency": 1, "lengths": 1,
        "reals": 1, "either": 7, "pair": 2,
    }  # fmt: skip


@pytest.mark.parametrize("length", ["P106751991DT4H0M54.775808S", "P200000000D"])
def test_durations_which_only_python_holds(length):
    # Of more microseconds than 64 bits hold, which a timedelta may be but what is stored natively may not
    text = f'{{"length": "{length}"}}'
    if mode() is Mode.PURE:
        assert from_json(Everything, text).length > dt.timedelta(days=106751991)
    else:
        for reading in (from_json, read):
            with pytest.raises(ValueError, match="Everything"):
                reading(Everything, text)
