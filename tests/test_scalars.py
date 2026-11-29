"""Fields of the scalar types which came later: UUID and NaiveDatetime. Run in pure mode, and by test_bindings in strict and mixed modes"""

import datetime as dt
from typing import Annotated, Any
from uuid import UUID

import msgpack
import pyarrow as pa
import pydantic
import pytest
from schemas.scalars import Identified, Scheduled

from dataclass_native import (
    ArrowTables,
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
