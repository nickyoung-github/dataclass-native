//! Generates the Rust of the schema, src/shop, from python/shop: as `dataclass-native generate rust` does. By the
//! Python which PYTHON names, or python3, which is to have dataclass-native installed.

use std::process::Command;

fn main() {
    println!("cargo:rerun-if-changed=python/shop");
    println!("cargo:rerun-if-env-changed=PYTHON");
    let python = std::env::var("PYTHON").unwrap_or_else(|_| "python3".to_string());
    let generated = Command::new(&python)
        .args(["-m", "dataclass_native", "generate", "rust", "--package", "shop", "--out", "src"])
        .env("PYTHONPATH", "python")
        .status()
        .unwrap_or_else(|error| panic!("{python} could not be run, to generate the Rust of the schema: {error}"));
    assert!(generated.success(), "dataclass-native did not generate the Rust of the schema");
}
