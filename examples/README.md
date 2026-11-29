# Examples

Each is a project of its own, built by [scikit-build-core](https://scikit-build-core.readthedocs.io) from its
`CMakeLists.txt`, and using the `dataclass-native` of this repository.

- [quickstart](quickstart): a schema of customers and orders, stored in the C++ structs generated from it.
- [functions](functions): the same schema, with C++ functions which take and return its structs, called from
  Python as functions of its dataclasses.
- [parquet](parquet): a C++ program, with no Python in it, which writes the same schema's structs as Parquet files
  and reads them back. See below.

To build and run one, with a C++20 compiler installed:

```shell
cd examples/quickstart
uv sync             # Generates the C++, compiles it and installs the package
uv run demo.py
DATACLASS_NATIVE_MODE=pure uv run demo.py   # As plain dataclasses
```

After changing a schema module or the C++, build again with `uv sync --reinstall-package shop`.

## Parquet from C++

dataclass-native builds Arrow tables in C++ with no Arrow library, but a Parquet file is written by one. The
[parquet](parquet) example links Arrow C++ itself, which you install: `brew install apache-arrow`,
`apt install libparquet-dev` from [Apache's repository](https://arrow.apache.org/install/), or
`vcpkg install arrow[parquet]`.

- [parquet.hpp](parquet/parquet.hpp) has `to_parquet` and `from_parquet`, to copy into a project of your own. They
  give dataclass-native's tables to Arrow C++, and take them from it, as the structs of Arrow's C data interface:
  nothing is copied.
- [main.cpp](parquet/main.cpp) writes two orders which share a customer, and reads them back.
- The files are those which Python's `to_parquet` writes, so each reads what the other wrote.

From the root of this repository, whose environment has dataclass-native and CMake:

```shell
uv run cmake -S examples/parquet -B build/parquet   # Python generates shop/model.hpp from src/shop/model.py
uv run cmake --build build/parquet
build/parquet/orders orders                         # Writes orders/, and reads it back
PYTHONPATH=examples/parquet/src DATACLASS_NATIVE_MODE=pure uv run examples/parquet/read.py orders
```

`read.py` is run in `pure` mode as this example builds no extension for Python.
