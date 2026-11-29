//! Generates the Rust of the package, src/shop and src/shop_native.rs, from python/shop: as
//! `dataclass-native generate pyo3` does. By the Python which the extension is built for, which is to have
//! dataclass-native installed: as that which builds it has, by pyproject.toml's build-system.

use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=python/shop");
    println!("cargo:rerun-if-env-changed=PYO3_PYTHON");
    // Which maturin says: or python3, of cargo alone
    let python = std::env::var("PYO3_PYTHON").unwrap_or_else(|_| "python3".to_string());
    let generated = Command::new(&python)
        .args(["-m", "dataclass_native", "generate", "pyo3", "--package", "shop", "--out", "src"])
        .env("PYTHONPATH", "python")
        // Which would else be in the wheel, with the package
        .env("PYTHONDONTWRITEBYTECODE", "1")
        .status()
        .unwrap_or_else(|error| panic!("{python} could not be run, to generate the Rust of the package: {error}"));
    assert!(generated.success(), "dataclass-native did not generate the Rust of the package");

    // What links an extension, where cargo alone builds it: maturin does so itself
    pyo3_build_config::add_extension_module_link_args();
}
