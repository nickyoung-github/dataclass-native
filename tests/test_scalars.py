"""Fields of the scalar types which came later: UUID. Run in pure mode, and by test_bindings in strict and mixed modes"""

from typing import Any
from uuid import UUID

import msgpack
import pyarrow as pa
import pytest
from schemas.scalars import Identified

from dataclass_native import (
    ArrowTables,
    Mode,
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
