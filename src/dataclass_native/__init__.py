"""Python dataclasses as a data description language, stored in generated native structs"""

from ._arrow import ArrowTables, from_arrow, from_parquet, to_arrow, to_parquet
from ._json import from_json, to_json
from ._mode import ENV_VAR, Mode, mode, set_mode
from ._native import NativeBindingError, is_native, native, native_function
from ._wire import from_msgpack, to_msgpack
from .cli import cmake_dir, include_dir, rust_dir
from .types import (
    DecimalPlaces,
    DiscriminatedUnion,
    Float32,
    Float64,
    Int8,
    Int16,
    Int32,
    Int64,
    NaiveDatetime,
    Shared,
    UInt8,
    UInt16,
    UInt32,
    UInt64,
)

__all__ = (
    "ENV_VAR",
    "ArrowTables",
    "DecimalPlaces",
    "DiscriminatedUnion",
    "Float32",
    "Float64",
    "Int8",
    "Int16",
    "Int32",
    "Int64",
    "Mode",
    "NaiveDatetime",
    "NativeBindingError",
    "Shared",
    "UInt8",
    "UInt16",
    "UInt32",
    "UInt64",
    "cmake_dir",
    "from_arrow",
    "from_json",
    "from_msgpack",
    "from_parquet",
    "include_dir",
    "is_native",
    "mode",
    "native",
    "native_function",
    "rust_dir",
    "set_mode",
    "to_arrow",
    "to_json",
    "to_msgpack",
    "to_parquet",
)
