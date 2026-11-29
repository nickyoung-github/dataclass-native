"""Fields of the scalar types which came later: UUID, NaiveDatetime and Decimal. Run in pure mode, and by test_bindings in strict and mixed modes"""

import datetime as dt
import decimal
from decimal import Decimal
from typing import Annotated, Any
from uuid import UUID

import msgpack
import pyarrow as pa
import pydantic
import pytest
from schemas.scalars import Identified, Priced, Scheduled

from dataclass_native import (
    ArrowTables,
    DecimalPlaces,
    Mode,
    NaiveDatetime,
    from_arrow,
    from_msgpack,
    from_parquet,
    mode,
    to_arrow,
    to_msgpack,
    to_parquet,
)
from dataclass_native import schema as s
from dataclass_native._arrow import read as read_arrow
from dataclass_native._arrow import write as write_arrow
from dataclass_native._msgpack import unpack
from dataclass_native._wire import read, write
from dataclass_native.introspect import describe, resolve
from dataclass_native.schema import SchemaError
from dataclass_native.types import NAIVE

BOUND = mode() is not Mode.PURE
bound_only = pytest.mark.skipif(not BOUND, reason="Plain dataclasses in pure mode")

LOW, HIGH = UUID(int=1), UUID(int=1 << 127)
KNOWN = UUID("12345678-1234-5678-1234-567812345678")


class _Other(UUID):
    pass


def _identified() -> Identified:
    return Identified(
        LOW,
        HIGH,
        others=(HIGH, LOW),
        seen=frozenset({HIGH, LOW}),
        names={HIGH: "high", LOW: "low"},
        either=HIGH,
        tagged=LOW,
        pair=(LOW, 1),
    )


def _packed(plain: Any) -> bytes:
    packed = msgpack.packb(plain, use_bin_type=True)
    assert packed is not None
    return packed


def test_schema():
    struct = describe(Identified)
    assert isinstance(struct, s.Struct)
    assert [f.type for f in struct.fields[:6]] == [
        s.Uuid(),
        s.Optional(s.Uuid()),
        s.Uuid(),
        s.Sequence(s.Uuid()),
        s.Set(s.Uuid()),
        s.Map(s.Uuid(), s.Str()),
    ]
    # Both are written as bytes
    with pytest.raises(SchemaError, match="Uuid.. and Bytes.. cannot be told apart"):
        resolve(UUID | bytes, "x")


def test_uuids_are_held():
    identified = _identified()
    assert identified.id == LOW and type(identified.id) is UUID
    assert identified.parent == HIGH and Identified(LOW).parent is None
    # Its default, which is that of the native struct
    assert identified.known == KNOWN
    assert identified.others == (HIGH, LOW) and identified.seen == {LOW, HIGH}
    assert identified.names == {LOW: "low", HIGH: "high"}
    assert identified.either == HIGH and identified.tagged == LOW
    assert identified.pair == (LOW, 1)
    assert identified == _identified()
    assert identified != Identified(HIGH)
    if BOUND:
        assert list(vars(identified)) == ["__native__"]


@bound_only
@pytest.mark.parametrize("value", [str(LOW), LOW.bytes, LOW.int, None, _Other(int=1)])
def test_invalid_values(value):
    with pytest.raises(TypeError, match="Identified.id cannot be "):
        Identified(value)
    with pytest.raises(TypeError, match="Identified.others cannot be "):
        Identified(LOW, others=(value,))


def test_msgpack():
    identified = _identified()
    data = to_msgpack(identified)
    # As its 16 bytes, and in the order of them
    assert unpack(data) == {
        "id": LOW.bytes,
        "parent": HIGH.bytes,
        "known": KNOWN.bytes,
        "others": [HIGH.bytes, LOW.bytes],
        "seen": [LOW.bytes, HIGH.bytes],
        "names": {LOW.bytes: "low", HIGH.bytes: "high"},
        "either": HIGH.bytes,
        "tagged": {"t": "uuid", "v": LOW.bytes},
        "pair": [LOW.bytes, 1],
    }
    assert list(unpack(data)["names"]) == [LOW.bytes, HIGH.bytes]
    assert write(identified) == data
    for reading in (from_msgpack, read):
        assert reading(Identified, data) == identified
        assert reading(Identified, to_msgpack(Identified(HIGH))) == Identified(HIGH)

    for invalid in (LOW.bytes[:15], LOW.bytes + b"\0", str(LOW), LOW.int, None):
        with pytest.raises(ValueError, match="Identified.id cannot be read"):
            from_msgpack(Identified, _packed({"id": invalid}))


def test_arrow(tmp_path):
    values = (_identified(), Identified(HIGH))
    tables = to_arrow(values)
    tables.root.validate(full=True)
    schema = tables.root.schema
    # As Arrow's own type for one, which pyarrow reads as a UUID
    assert schema.field("id").type.equals(pa.uuid())
    assert schema.field("others").type.equals(pa.list_(pa.uuid()))
    names = pa.map_(pa.uuid(), pa.string(), keys_sorted=True)
    assert schema.field("names").type.equals(names)
    row = tables.root.to_pylist()[0]
    assert row["id"] == LOW and row["seen"] == [LOW, HIGH]
    assert row["names"] == [(LOW, "low"), (HIGH, "high")]
    assert row["either"] == {"uuid": HIGH, "str": None, "int": None}
    assert tables.root.to_pylist()[1]["parent"] is None
    reference = write_arrow(values)
    assert reference.root.schema.equals(schema, check_metadata=True)
    assert reference.root.equals(tables.root)

    for reading in (from_arrow, read_arrow):
        assert reading(Identified, tables) == values
        assert reading(Identified, reference) == values
        assert reading(Identified, ArrowTables(tables.root.slice(1), {})) == values[1:]
        # Of its bytes, not named as a UUID
        for binary in (pa.binary(16), pa.binary()):
            plain = pa.table({"id": pa.array([LOW.bytes], binary)})
            assert reading(Identified, ArrowTables(plain, {})) == (Identified(LOW),)

    for column in (
        pa.array([LOW.bytes[:15]], pa.binary(15)),
        pa.array([LOW.bytes + b"\0"], pa.binary()),
        pa.array([str(LOW)]),
        pa.array([None], pa.uuid()),
    ):
        with pytest.raises(ValueError, match="Identified.id cannot be read"):
            from_arrow(Identified, ArrowTables(pa.table({"id": column}), {}))

    to_parquet(values, tmp_path / "identified")
    assert from_parquet(Identified, tmp_path / "identified") == values


EARLY = dt.datetime(1969, 12, 31, 23, 59, 59, 999999)
LATE = dt.datetime(2026, 5, 6, 7, 8, 9, 10)
AWARE = dt.datetime(2026, 5, 6, 7, 8, 9, 10, dt.UTC)
PARIS = dt.timezone(dt.timedelta(hours=1))


def _scheduled() -> Scheduled:
    return Scheduled(
        LATE,
        EARLY,
        times=(LATE, EARLY),
        by_time={LATE: "late", EARLY: "early"},
        either=LATE,
        tagged=EARLY,
    )


def test_naive_schema():
    struct = describe(Scheduled)
    assert isinstance(struct, s.Struct)
    assert [f.type for f in struct.fields[:2]] == [
        s.NaiveDateTime(),
        s.Optional(s.NaiveDateTime()),
    ]
    assert resolve(dt.datetime, "x") == s.DateTime()
    # pydantic's say the same
    assert resolve(pydantic.NaiveDatetime, "x") == s.NaiveDateTime()
    assert resolve(pydantic.AwareDatetime, "x") == s.DateTime()
    with pytest.raises(SchemaError, match="x: Naive applies only to datetime"):
        resolve(Annotated[dt.date, NAIVE], "x")
    # Both are written as integers
    with pytest.raises(SchemaError, match="cannot be told apart"):
        resolve(NaiveDatetime | int, "x")


def test_naive_datetimes_are_held():
    scheduled = _scheduled()
    assert scheduled.at == LATE and scheduled.at.tzinfo is None
    assert type(scheduled.at) is dt.datetime and scheduled.until == EARLY
    # Its default, which is that of the native struct
    assert scheduled.start == dt.datetime(2026, 1, 2, 3, 4, 5, 6)
    assert scheduled.times == (LATE, EARLY) and scheduled.tagged == EARLY
    assert scheduled.by_time == {EARLY: "early", LATE: "late"}
    # Either kind, each as it was given
    naive = scheduled.either
    assert naive == LATE and naive is not None and naive.tzinfo is None
    aware = Scheduled(EARLY, either=AWARE.astimezone(PARIS)).either
    assert aware == AWARE and aware is not None and aware.tzinfo is not None
    for extreme in (dt.datetime.min, dt.datetime.max):
        assert Scheduled(extreme).at == extreme
        assert Scheduled(
            EARLY, either=extreme.replace(tzinfo=dt.UTC)
        ).either == extreme.replace(tzinfo=dt.UTC)
    assert scheduled == _scheduled() and scheduled != Scheduled(EARLY)


@bound_only
@pytest.mark.parametrize(
    "value", [AWARE, AWARE.astimezone(PARIS), LATE.date(), 0, None]
)
def test_invalid_naive_values(value):
    with pytest.raises(TypeError, match="Scheduled.at cannot be "):
        Scheduled(value)


def test_naive_msgpack():
    scheduled = _scheduled()
    data = to_msgpack(scheduled)
    late = 1778051289000010
    # As microseconds since 1970-01-01T00:00, wherever it is
    assert unpack(data) == {
        "at": late,
        "until": -1,
        "start": 1767323045000006,
        "times": [late, -1],
        "by_time": {-1: "early", late: "late"},
        "either": late,
        "tagged": {"t": "naivedatetime", "v": -1},
    }
    assert write(scheduled) == data
    other = Scheduled(dt.datetime.max, either=AWARE)
    for reading in (from_msgpack, read):
        assert reading(Scheduled, data) == scheduled
        result = reading(Scheduled, to_msgpack(other))
        either = result.either
        assert result == other and either is not None and either.tzinfo is not None

    for invalid in ("2026-05-06", 1.5, None):
        with pytest.raises(ValueError, match="Scheduled.at cannot be read"):
            from_msgpack(Scheduled, _packed({"at": invalid}))


def test_naive_arrow(tmp_path):
    values = (_scheduled(), Scheduled(EARLY, either=AWARE))
    tables = to_arrow(values)
    tables.root.validate(full=True)
    schema = tables.root.schema
    # A timestamp of no timezone
    assert schema.field("at").type.equals(pa.timestamp("us"))
    assert schema.field("times").type.equals(pa.list_(pa.timestamp("us")))
    either = pa.struct(
        [
            ("datetime", pa.timestamp("us", "UTC")),
            ("naivedatetime", pa.timestamp("us")),
        ]
    )
    assert schema.field("either").type.equals(either)
    rows = tables.root.to_pylist()
    assert rows[0]["at"] == LATE and rows[0]["at"].tzinfo is None
    assert rows[0]["by_time"] == [(EARLY, "early"), (LATE, "late")]
    assert rows[1]["either"] == {"datetime": AWARE, "naivedatetime": None}
    reference = write_arrow(values)
    assert reference.root.schema.equals(schema, check_metadata=True)
    assert reference.root.equals(tables.root)

    for reading in (from_arrow, read_arrow):
        assert reading(Scheduled, tables) == values
        assert reading(Scheduled, reference) == values

    for column in (
        pa.array([AWARE], pa.timestamp("us", "UTC")),
        pa.array([LATE.date()]),
        pa.array([None], pa.timestamp("us")),
    ):
        with pytest.raises(ValueError, match="Scheduled.at cannot be read"):
            from_arrow(Scheduled, ArrowTables(pa.table({"at": column}), {}))

    to_parquet(values, tmp_path / "scheduled")
    assert from_parquet(Scheduled, tmp_path / "scheduled") == values


MOST = Decimal("9999999999999999.99")


def _priced() -> Priced:
    return Priced(
        Decimal("1.5"),
        Decimal("0.000001"),
        Decimal(3),
        prices=(Decimal("-0.05"), Decimal("1E+2")),
        by_price={Decimal(2): "two", Decimal("1.10"): "one"},
        either=Decimal(7),
        tagged=Decimal("0.5"),
    )


def test_decimal_schema():
    struct = describe(Priced)
    assert isinstance(struct, s.Struct)
    assert [f.type for f in struct.fields[:3]] == [
        s.Decimal(2),
        # As pydantic says it
        s.Optional(s.Decimal(6)),
        s.Decimal(0),
    ]
    assert resolve(pydantic.condecimal(decimal_places=4), "x") == s.Decimal(4)
    for annotation in (
        Decimal,
        Annotated[Decimal, "two"],
        Annotated[Decimal, DecimalPlaces(19)],
        Annotated[Decimal, DecimalPlaces(-1)],
        Annotated[Decimal, pydantic.Field(max_digits=4)],
    ):
        with pytest.raises(SchemaError, match="x: a Decimal needs its number of"):
            resolve(annotation, "x")
    # Both are written as text
    with pytest.raises(SchemaError, match="cannot be told apart"):
        resolve(Annotated[Decimal, DecimalPlaces(2)] | str, "x")


def test_decimals_are_held():
    priced = _priced()
    assert priced.price == Decimal("1.5") and type(priced.price) is Decimal
    assert priced.rate == Decimal("0.000001") and Priced(Decimal(1)).rate is None
    # Its defaults, which are those of the native struct
    assert Priced(Decimal(1)).units == 1 and priced.fee == Decimal("-0.05")
    assert priced.prices == (Decimal("-0.05"), Decimal(100))
    assert priced.by_price == {Decimal("1.1"): "one", Decimal(2): "two"}
    assert priced.either == 7 and type(priced.either) is Decimal
    assert Priced(Decimal(1), either=7).either == 7
    assert type(Priced(Decimal(1), either=7).either) is int
    assert priced.tagged == Decimal("0.5") and priced == _priced()
    for extreme in (MOST, -MOST, Decimal("-0.00"), Decimal("0E+30"), Decimal("0E-30")):
        assert Priced(extreme).price == extreme
    if BOUND:
        # Of its places, whatever those of what it was given
        assert str(priced.price) == "1.50" and str(priced.prices[1]) == "100.00"
        assert str(Priced(Decimal("-0.0")).price) == "0.00"
        # Whatever the context: one of fewer digits does not round it
        with decimal.localcontext() as context:
            context.prec = 3
            assert Priced(MOST).price == MOST


@bound_only
@pytest.mark.parametrize(
    "value",
    [
        Decimal("1.234"),
        Decimal("1E-3"),
        Decimal("1E+16"),
        MOST + 1,
        Decimal("1E+999999999"),
        Decimal("1E-999999999"),
        Decimal("NaN"),
        Decimal("-Infinity"),
        1.5,
        1,
        "1.50",
        None,
    ],
)
def test_invalid_decimals(value):
    with pytest.raises(TypeError, match="Priced.price cannot be "):
        Priced(value)


def test_decimal_msgpack():
    priced = _priced()
    data = to_msgpack(priced)
    # As its digits, of all of its places
    assert unpack(data) == {
        "price": "1.50",
        "rate": "0.000001",
        "units": "3",
        "fee": "-0.05",
        "prices": ["-0.05", "100.00"],
        "by_price": {"1.10": "one", "2.00": "two"},
        "either": "7.00",
        "tagged": {"t": "decimal", "v": "0.50"},
    }
    assert list(unpack(data)["by_price"]) == ["1.10", "2.00"]
    assert write(priced) == data
    for value in (priced, Priced(-MOST, either=7), Priced(Decimal("0.00"))):
        packed = to_msgpack(value)
        assert write(value) == packed
        for reading in (from_msgpack, read):
            assert reading(Priced, packed) == value

    # Of other places, if no digit is lost: as what was written by a class which had them
    for text, price in (("2", 2), ("002.5", "2.5"), ("-2.5000", "-2.5"), ("0.0", 0)):
        result = from_msgpack(Priced, _packed({"price": text}))
        assert result.price == Decimal(price)
        assert read(Priced, _packed({"price": text})) == result
    for invalid in (
        "2.505",
        "1e2",
        "+1",
        " 1",
        "1.",
        ".5",
        "-",
        "",
        "NaN",
        "٣",
        "10000000000000000",
        "9" * 40,
        150,
        1.5,
        None,
    ):
        for reading in (from_msgpack, read):
            with pytest.raises(ValueError, match="Priced.price cannot be read"):
                reading(Priced, _packed({"price": invalid}))


def test_decimal_arrow(tmp_path):
    values = (_priced(), Priced(-MOST), Priced(Decimal(0), either=7))
    tables = to_arrow(values)
    tables.root.validate(full=True)
    schema = tables.root.schema
    assert schema.field("price").type.equals(pa.decimal128(18, 2))
    assert schema.field("rate").type.equals(pa.decimal128(18, 6))
    assert schema.field("units").type.equals(pa.decimal128(18, 0))
    rows = tables.root.to_pylist()
    assert str(rows[0]["price"]) == "1.50" and rows[1]["price"] == -MOST
    assert rows[0]["by_price"] == [(Decimal("1.1"), "one"), (Decimal(2), "two")]
    assert rows[2]["either"] == {"decimal": None, "int": 7}
    reference = write_arrow(values)
    assert reference.root.schema.equals(schema, check_metadata=True)
    assert reference.root.equals(tables.root)

    for reading in (from_arrow, read_arrow):
        assert reading(Priced, tables) == values
        assert reading(Priced, reference) == values
        # Of more digits, or of other places if no digit is lost
        for typ in (pa.decimal128(38, 2), pa.decimal128(10, 1), pa.decimal256(40, 4)):
            table = pa.table({"price": pa.array([Decimal("-2.5")], typ)})
            assert reading(Priced, ArrowTables(table, {})) == (Priced(Decimal("-2.5")),)

    for column in (
        pa.array([Decimal("2.505")], pa.decimal128(18, 3)),
        pa.array([MOST + 1], pa.decimal128(38, 2)),
        pa.array([1.5]),
        pa.array(["1.50"]),
        pa.array([None], pa.decimal128(18, 2)),
    ):
        with pytest.raises(ValueError, match="Priced.price cannot be read"):
            from_arrow(Priced, ArrowTables(pa.table({"price": column}), {}))

    to_parquet(values, tmp_path / "priced")
    assert from_parquet(Priced, tmp_path / "priced") == values
