"""The Python extension generated in Rust for a package: built with cargo, then the tests which are for every mode are run with it"""

import os
import shutil
import subprocess
import sys
import textwrap
from importlib.machinery import EXTENSION_SUFFIXES
from pathlib import Path

import pytest
from test_bindings import (
    _AS_DESCRIBED,
    _DESCRIPTORS,
    _OTHER_DEFAULT,
    _OWN_DEFAULT,
    _run,
)

from dataclass_native import ENV_VAR, Mode, rust_dir
from dataclass_native.backends import pyo3
from dataclass_native.cli import main
from dataclass_native.introspect import build_schema

TESTS = Path(__file__).parent
BUILD = TESTS.parent / "build" / "tests" / "rust"
MODULES = [
    "schemas.trades",
    "schemas.tree",
    "schemas.sub.inner",
    "schemas.kinds",
    "schemas.validated",
    "schemas.arrays",
    "schemas.scalars",
    "schemas.mutable",
]
# What serde reads otherwise than Python and C++ do, of JSON which none of them writes: -0, which is not an int
# to it, and is the float -0.0, and a key which is a number with spaces about it
OTHERWISE = [
    "test_json.py::test_both_read_the_same[whole--0]",
    "test_json.py::test_both_read_the_same[big--0]",
    "test_json.py::test_both_read_the_same[real--0]",
    'test_json.py::test_both_read_the_same[by_whole-{"-0": true}]',
    'test_json.py::test_both_read_the_same[by_real-{"1.5": 1, "1": 2, "1e2": 3, "Infinity": 4, " 2.0 ": 5, "-0": 6}]',
]

_MANIFEST = """\
[package]
name = "schemas_native"
version = "0.0.0"
edition = "2021"

[lib]
name = "_native"
crate-type = ["cdylib"]

# Which the classes of the extension are held in Arrow with: else Python holds them
[features]
arrow = ["dataclass_native/arrow"]

[dependencies]
pyo3 = "0.30"
dataclass_native = {{ path = "{runtime}", features = ["python"] }}

[build-dependencies]
pyo3-build-config = "0.30"
"""

_LIBRARY = """\
#![deny(warnings)]
use pyo3::prelude::*;

mod functions;
#[allow(dead_code)]
mod schemas;
mod schemas_native;

#[pymodule(name = "_native")]
fn init(extension: &Bound<'_, PyModule>) -> PyResult<()> {
    schemas_native::register(extension)?;
    functions::register(extension)
}
"""

# What links an extension, on macOS: as maturin does itself
_BUILD = """\
fn main() {
    pyo3_build_config::add_extension_module_link_args();
}
"""


@pytest.fixture(scope="module")
def sources() -> dict[str, str]:
    return pyo3.generate(build_schema(MODULES))


def test_a_file_for_the_package(sources):
    assert "schemas_native.rs" in sources and "schemas/common.rs" in sources
    assert [path for path in sources if "/" not in path] == ["schemas_native.rs"]


def test_classes(sources):
    source = sources["schemas_native.rs"]
    for text in (
        # A frozen class shares its struct, and one which is not is held by reference
        """\
        #[pyclass(name = "Money", module = "schemas._native.common")]
        pub struct schemas__common__Money(pub Held<crate::schemas::common::Money>);
        """,
        """\
        #[pyclass(name = "Customer", module = "schemas._native.mutable")]
        pub struct schemas__mutable__Customer(pub Mutable<crate::schemas::mutable::Customer>);
        """,
        """\
            #[getter(amount)]
            fn get_amount<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                self.0.amount.to_native(py)
            }

            #[setter(amount)]
            fn set_amount(&mut self, value: &Bound<'_, PyAny>) -> PyResult<()> {
                let value = Native::from_native(value)?;
                self.0.make_mut().amount = value;
                Ok(())
            }
        """,
        # An enum's members are named as Python's are
        """\
        #[pyclass(name = "Currency", module = "schemas._native.common", eq, eq_int, hash, frozen)]
        #[derive(Clone, Copy, PartialEq, Eq, Hash)]
        pub enum schemas__common__Currency {
            #[pyo3(name = "USD")]
            USD = 1,
        """,
        # A module within a package is within that of the package
        """\
                module = match module.getattr("sub") {
        """,
        """\
                module.add_class::<schemas__sub__inner__Order>()?;
        """,
        # What reads and sets each field without Python: where it is, if it is a struct which is not set
        """\
                fields.frozen::<crate::schemas::common::Money, _>("amount", |held| &held.amount, |held| &mut held.amount)?;
        """,
        """\
                fields.within::<crate::schemas::trades::Cash, _>("money", |held| &held.money, |held| &mut held.money)?;
        """,
        """\
                fields.changing::<crate::schemas::mutable::Customer, _>("name", |held| &held.name, |held| &mut held.name)?;
        """,
        """\
                module.add("__maker__", maker(py)?)?;
        """,
        # A struct which is a field is read where it is, if neither may be set
        """\
            fn get_money<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                <crate::schemas::common::Money as Frozen>::wrap(py, self.0.member(|held| &held.money))
            }
        """,
        """\
            fn get_address<'py>(&self, py: Python<'py>) -> PyResult<Bound<'py, PyAny>> {
                self.0.read().address.to_native(py)
            }
        """,
    ):
        text = textwrap.dedent(text)
        # At whichever depth it is
        assert any(
            textwrap.indent(text, " " * depth) in source for depth in (0, 4, 8)
        ), text


def test_cli(tmp_path, capsys):
    arguments = ["--module", "schemas.common", "--out", str(tmp_path)]
    assert main(["generate", "pyo3", *arguments]) == 0
    written = sorted(
        Path(p).relative_to(tmp_path).as_posix()
        for p in capsys.readouterr().out.split()
    )
    assert written == ["schemas/common.rs", "schemas/mod.rs", "schemas_native.rs"]


@pytest.fixture(scope="module")
def built(sources) -> Path:
    """Where to import the schemas package from, with its extension: a copy of it, with schemas._native"""
    if shutil.which("cargo") is None:
        pytest.skip("No cargo")
    # Kept between runs, so that only what has changed is built
    crate = BUILD / "extension"
    shutil.rmtree(crate / "src", ignore_errors=True)
    for path, source in sources.items():
        file = crate / "src" / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(source, encoding="utf-8")
    (crate / "src" / "lib.rs").write_text(_LIBRARY, encoding="utf-8")
    shutil.copyfile(TESTS / "rust" / "functions.rs", crate / "src" / "functions.rs")
    (crate / "build.rs").write_text(_BUILD, encoding="utf-8")
    (crate / "Cargo.toml").write_text(
        _MANIFEST.format(runtime=rust_dir().as_posix()), encoding="utf-8"
    )
    result = subprocess.run(
        ["cargo", "build", "--quiet", "--features", "arrow"],
        cwd=crate,
        # An extension is not linked with Python, which the interpreter loading it is
        env=os.environ
        | {"PYO3_BUILD_EXTENSION_MODULE": "1", "PYO3_PYTHON": sys.executable},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr

    root = BUILD / "root"
    ignore = shutil.ignore_patterns("__pycache__")
    shutil.copytree(
        TESTS / "schemas", root / "schemas", dirs_exist_ok=True, ignore=ignore
    )
    (library,) = (
        path
        for name in ("lib_native.so", "lib_native.dylib", "_native.dll")
        if (path := crate / "target" / "debug" / name).is_file()
    )
    shutil.copyfile(library, root / "schemas" / f"_native{EXTENSION_SUFFIXES[0]}")
    # The functions of tests/schemas/functions.py are of schemas._functions, as C++ has them in an extension of their
    # own. Those of Rust are in the one which has its classes, so this gives them as that
    (root / "schemas" / "_functions.py").write_text("from ._native import *\n")
    return root


@pytest.mark.parametrize("mode", [Mode.STRICT, Mode.MIXED])
def test_runtime_with_the_extension(built, mode):
    files = (
        "test_runtime.py",
        "test_msgpack.py",
        "test_arrow.py",
        "test_arrays.py",
        "test_scalars.py",
        "test_mutable.py",
        "test_json.py",
    )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "--no-cov", "-p", "no:cacheprovider"]
        + [f"tests/{file}" for file in files]
        + [f"--deselect=tests/{test}" for test in OTHERWISE]
        # Not prepending tests to the path, where the schemas have no extension
        + ["--import-mode=importlib", "-o", f"pythonpath={built.as_posix()}"],
        cwd=TESTS.parent,
        env=os.environ | {ENV_VAR: mode},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert " skipped" not in result.stdout, result.stdout


def test_the_extension_holds_them(built):
    """Not a plain dataclass, as mixed mode leaves what an extension is without"""
    script = """
        from schemas.common import Money
        from schemas.sub.inner import Order
        from schemas.mutable import Customer, Path
        for cls in Money, Order, Customer, Path:
            print(type(vars(cls.__new__(cls)).get("__native__")).__module__)
    """
    assert _run(built, Mode.MIXED, script).split() == [
        "schemas._native.common",
        "schemas._native.sub.inner",
        "schemas._native.mutable",
        "schemas._native.mutable",
    ]


def test_functions(built):
    """Of the extension itself, as a project's are: which take a struct where it is, and whose errors are raised"""
    script = """
        from dataclass_native import native_function
        from schemas.common import Currency, Money

        @native_function("schemas._native")
        def total(amounts: tuple[Money, ...], currency: Currency = Currency.USD) -> Money: ...

        @native_function("schemas._native")
        def amount(money: Money) -> float: ...

        @native_function("schemas._native")
        def halved(whole: int) -> int: ...

        print(total((Money(1.0), Money(2.5), Money(4.0, Currency.EUR))).amount, amount(Money(1.5)), halved(4))
        for wrong in 3, 2**70:
            try:
                halved(wrong)
            except (ValueError, TypeError) as e:
                print(type(e).__name__, e)
    """
    done, odd, great = _run(built, Mode.STRICT, script).splitlines()
    assert (done, odd) == ("3.5 1.5 2", "ValueError 3 is odd")
    # Then what Python says of it, which is not the same everywhere
    assert great.startswith("TypeError incompatible function arguments: argument 1: ")


@pytest.mark.parametrize(
    ("before", "types"),
    [
        ("", "Field builtin_function_or_method"),
        # As one built before it had them, which is used as it was
        ("del extension.__fields__, extension.__maker__", "_Field function"),
    ],
)
def test_fields(built, before, types):
    """Each field of a bound class is a descriptor of the extension, and its objects are made by it: as of C++"""
    script = _DESCRIPTORS.replace(
        "import schemas._common_native as extension",
        "from schemas._native import common as extension",
    )
    lines = _run(built, Mode.STRICT, script.format(before=before)).splitlines()
    assert lines == [types, *_AS_DESCRIBED]


def test_default_other_than_the_extensions(built):
    """Which is the class's own: as of C++"""
    assert _run(built, Mode.STRICT, _OTHER_DEFAULT).split() == _OWN_DEFAULT
