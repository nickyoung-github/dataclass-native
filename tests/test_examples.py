"""The projects of examples: built with CMake, as scikit-build-core builds them, and their demos run in each mode. And
that of Rust, built with cargo"""

import os
import re
import shutil
import subprocess
import sys
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

import pytest
from test_bindings import BUILD, PYTHON, RELEASE, TESTS, _cmake

from dataclass_native import ENV_VAR, Mode

EXAMPLES = TESTS.parent / "examples"


def _demo(example: str, installed: Path) -> dict[Mode, list[str]]:
    """The lines which an example's demo prints in each mode, after that naming the mode"""
    pytest.importorskip("nanobind")
    source, build = EXAMPLES / example, BUILD / "examples" / example
    _cmake(
        *("-S", str(source), "-B", str(build)),
        f"-DPython_EXECUTABLE={PYTHON}",
        "-DCMAKE_BUILD_TYPE=Release",
    )
    _cmake("--build", str(build), "--parallel", *RELEASE)
    # The example's package, with its extensions: as its wheel has them
    shutil.copytree(source / "src", installed, dirs_exist_ok=True)
    _cmake("--install", str(build), "--prefix", str(installed), *RELEASE)
    return _modes(source, installed)


def _modes(source: Path, installed: Path) -> dict[Mode, list[str]]:
    """The lines which an example's demo prints in each mode, with its package where it is installed"""
    lines = {}
    for mode in Mode:
        result = subprocess.run(
            [sys.executable, str(source / "demo.py")],
            env=os.environ | {ENV_VAR: mode, "PYTHONPATH": str(installed)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        assert result.stdout.startswith(f"Mode: {mode}\n")
        lines[mode] = result.stdout.splitlines()[1:]
    return lines


def test_quickstart(tmp_path):
    lines = _demo("quickstart", tmp_path)
    assert lines[Mode.STRICT] == lines[Mode.MIXED]
    assert lines[Mode.STRICT][1:] == [
        # And the customer given, which it keeps as it is held by reference
        "Stored in: ['__native__', 'customer']",
        "The customer is shared, not copied: True",
        "Shipped: Status.SHIPPED",
        "Rejected: Line.quantity cannot be 'two'",
    ]
    assert lines[Mode.PURE][0] == lines[Mode.STRICT][0]
    assert lines[Mode.PURE][-1] == "A plain dataclass does not check its fields"


def test_functions(tmp_path):
    lines = _demo("functions", tmp_path)
    # The C++ and the Python implementations agree
    assert lines[Mode.STRICT] == lines[Mode.MIXED] == lines[Mode.PURE]
    assert lines[Mode.STRICT][0] == "Total: 44.48"
    assert lines[Mode.STRICT][2] == "Still sharing the customer: True"


def test_functions_rust(tmp_path):
    """The extension in Rust which maturin builds: built here by cargo, as maturin builds it"""
    if shutil.which("cargo") is None:
        pytest.skip("No cargo")
    source = EXAMPLES / "functions-rust"
    target = BUILD / "examples" / "functions-rust"
    result = subprocess.run(
        ["cargo", "build", "--quiet"],
        cwd=source,
        # As maturin says: which Python it is for, whose its build.rs generates the Rust with, and that it is an
        # extension, so is not linked with Python
        env=os.environ
        | {
            "PYO3_PYTHON": sys.executable,
            "PYO3_BUILD_EXTENSION_MODULE": "1",
            "CARGO_TARGET_DIR": str(target),
        },
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    # The example's package, with its extension: as its wheel has them
    shutil.copytree(source / "python", tmp_path, dirs_exist_ok=True)
    (library,) = (
        path
        for name in ("lib_native.so", "lib_native.dylib", "_native.dll")
        if (path := target / "debug" / name).is_file()
    )
    shutil.copyfile(library, tmp_path / "shop" / f"_native{EXTENSION_SUFFIXES[0]}")

    lines = _modes(source, tmp_path)
    # The Rust and the Python implementations agree: and with those of C++, of the example which that is of
    assert lines[Mode.STRICT] == lines[Mode.MIXED] == lines[Mode.PURE]
    assert lines[Mode.STRICT][0] == "Total: 44.48"
    assert lines[Mode.STRICT][2] == "Still sharing the customer: True"


def test_parquet(tmp_path):
    """The C++ program which writes Parquet: built by its own CMakeLists.txt, with the Arrow C++ which pyarrow has"""
    pa = pytest.importorskip("pyarrow")
    if os.name == "nt":
        pytest.skip("pyarrow's Arrow C++ is not set up to be linked on Windows")
    libraries = Path(pa.get_library_dirs()[0])
    found = {
        name: [
            path
            for path in libraries.glob(f"lib{name}.*")
            if re.fullmatch(rf"lib{name}\.(\d+\.dylib|so\.\d+)", path.name)
        ]
        for name in ("arrow", "parquet")
    }
    if not all(found.values()):
        pytest.skip("pyarrow has no Arrow C++ libraries to link")

    # What find_package finds, of an Arrow C++ which is installed: pyarrow's has none
    for package, name, uses in (
        ("Arrow", "arrow", ""),
        ("Parquet", "parquet", "Arrow::arrow_shared"),
    ):
        (tmp_path / f"{package}Config.cmake").write_text(
            f"add_library({package}::{name}_shared SHARED IMPORTED)\n"
            f"set_target_properties({package}::{name}_shared PROPERTIES\n"
            f'  IMPORTED_LOCATION "{found[name][0].as_posix()}"\n'
            f'  INTERFACE_INCLUDE_DIRECTORIES "{Path(pa.get_include()).as_posix()}"\n'
            f'  INTERFACE_LINK_LIBRARIES "{uses}")\n'
        )

    source, build = EXAMPLES / "parquet", BUILD / "examples" / "parquet"
    _cmake(
        *("-S", str(source), "-B", str(build)),
        f"-DPython_EXECUTABLE={PYTHON}",
        "-DCMAKE_BUILD_TYPE=Release",
        f"-DArrow_DIR={tmp_path.as_posix()}",
        f"-DParquet_DIR={tmp_path.as_posix()}",
    )
    _cmake("--build", str(build), "--parallel", *RELEASE)

    orders = tmp_path / "orders"
    written = subprocess.run(
        [str(build / "orders"), str(orders)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert written.returncode == 0, written.stderr
    assert written.stdout.splitlines()[1:] == [
        "Read them back the same: true",
        "The customer is still shared: true",
    ]
    assert sorted(
        p.relative_to(orders).as_posix() for p in orders.rglob("*.parquet")
    ) == [
        "root.parquet",
        "shared/shop.model.Customer.parquet",
    ]

    # And Python reads what C++ wrote
    read = subprocess.run(
        [sys.executable, str(source / "read.py"), str(orders)],
        env=os.environ | {ENV_VAR: Mode.PURE, "PYTHONPATH": str(source / "src")},
        capture_output=True,
        text=True,
        check=False,
    )
    assert read.returncode == 0, read.stderr
    lines = read.stdout.splitlines()
    assert len(lines) == 3 and lines[0].startswith("Order(id=100, customer=Customer(")
    assert lines[2] == "The customer is still shared: True"


def test_parquet_rust(tmp_path):
    """The Rust program which writes Parquet: built by cargo, with the Parquet of arrow-rs"""
    pytest.importorskip("pyarrow")
    if shutil.which("cargo") is None:
        pytest.skip("No cargo")
    source = EXAMPLES / "parquet-rust"
    python = {ENV_VAR: Mode.PURE, "PYTHONPATH": str(source / "python")}

    def run(*arguments: str) -> list[str]:
        result = subprocess.run(
            ["cargo", "run", "--quiet", "--", *arguments],
            cwd=source,
            # Its build.rs generates the Rust of the schema with this Python: built where the tests build
            env=os.environ
            | {
                "PYTHON": sys.executable,
                "CARGO_TARGET_DIR": str(BUILD / "examples" / "parquet-rust"),
            },
            capture_output=True,
            text=True,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        return result.stdout.splitlines()

    same = ["Read them back the same: true", "The customer is still shared: true"]
    orders = tmp_path / "orders"
    assert run(str(orders))[1:] == same
    assert sorted(
        p.relative_to(orders).as_posix() for p in orders.rglob("*.parquet")
    ) == [
        "root.parquet",
        "shared/shop.model.Customer.parquet",
    ]

    # And Python reads what Rust wrote
    read = subprocess.run(
        [sys.executable, str(source / "read.py"), str(orders)],
        env=os.environ | python,
        capture_output=True,
        text=True,
        check=False,
    )
    assert read.returncode == 0, read.stderr
    lines = read.stdout.splitlines()
    assert len(lines) == 3 and lines[0].startswith("Order(id=100, customer=Customer(")
    assert lines[2] == "The customer is still shared: True"

    # And Rust what Python writes: here, of what it read
    written = tmp_path / "written"
    script = (
        "import sys; from dataclass_native import from_parquet, to_parquet; from shop.model import Order; "
        "to_parquet(from_parquet(Order, sys.argv[1]), sys.argv[2])"
    )
    subprocess.run(
        [sys.executable, "-c", script, str(orders), str(written)],
        env=os.environ | python,
        check=True,
    )
    assert run(str(written), "read") == same
