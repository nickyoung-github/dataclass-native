//! Parquet files of the structs which dataclass-native generates, written and read with arrow-rs's parquet: as
//! Python's to_parquet and from_parquet write and read them. To copy from: dataclass-native has no need of
//! Parquet, so has none of this.

use arrow_select::concat::concat_batches;
use dataclass_native::arrow::arrow_array::RecordBatch;
use dataclass_native::arrow::{from_arrow, to_arrow, Table, Tables, TAG};
use parquet::arrow::arrow_reader::ParquetRecordBatchReaderBuilder;
use parquet::arrow::ArrowWriter;
use std::error::Error;
use std::fs::{self, File};
use std::path::Path;

type Result<T> = std::result::Result<T, Box<dyn Error>>;

/// A table as a file: with its Arrow schema, so that it is read back as the table it was
fn write(table: &RecordBatch, path: &Path) -> Result<()> {
    let mut writer = ArrowWriter::try_new(File::create(path)?, table.schema(), None)?;
    writer.write(table)?;
    writer.close()?;
    Ok(())
}

fn read(path: &Path) -> Result<RecordBatch> {
    let reader = ParquetRecordBatchReaderBuilder::try_new(File::open(path)?)?;
    let schema = reader.schema().clone();
    let batches = reader.build()?.collect::<std::result::Result<Vec<_>, _>>()?;
    Ok(concat_batches(&schema, &batches)?)
}

/// The file of the table of a shared class: named by its tag, percent-encoded but for letters, digits and `-._~`
fn file_name(tag: &str) -> String {
    let encoded = |byte: u8| match byte {
        b'-' | b'.' | b'_' | b'~' => char::from(byte).to_string(),
        byte if byte.is_ascii_alphanumeric() => char::from(byte).to_string(),
        byte => format!("%{byte:02X}"),
    };
    tag.bytes().map(encoded).collect::<String>() + ".parquet"
}

/// Writes objects as Parquet: root.parquet, and a file in shared/ for each class they may share
pub fn to_parquet<'a, T: Table>(values: impl IntoIterator<Item = &'a T>, directory: &Path) -> Result<()> {
    let tables = to_arrow(values)?;
    fs::create_dir_all(directory)?;
    write(&tables.root, &directory.join("root.parquet"))?;
    for (tag, table) in &tables.shared {
        fs::create_dir_all(directory.join("shared"))?;
        write(table, &directory.join("shared").join(file_name(tag)))?;
    }
    Ok(())
}

/// The objects which to_parquet wrote: here, or in Python or C++
pub fn from_parquet<T: Table>(directory: &Path) -> Result<Vec<T>> {
    let root = read(&directory.join("root.parquet"))?;
    let mut shared = Vec::new();
    if let Ok(files) = fs::read_dir(directory.join("shared")) {
        for file in files {
            let table = read(&file?.path())?;
            // Each says which class it is of, as well as its name does
            let tag = table.schema().metadata().get(TAG).ok_or("A shared table does not say which class it is of")?.clone();
            shared.push((tag, table));
        }
    }
    Ok(from_arrow(&Tables { root, shared })?)
}
