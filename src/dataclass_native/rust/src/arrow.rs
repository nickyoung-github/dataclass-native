//! The generated structs as Arrow tables, as ARROW_FORMAT.md has it: which Python and C++ hold, and read. By the
//! arrays of arrow-rs, so what is made is what the rest of Rust's Arrow takes: as its Parquet. The generated code
//! says of each struct, enum and union what it is, by the macros of this crate: `arrow_struct!`, `arrow_enum!` and
//! `arrow_union!`.

use crate::msgpack::Record;
use crate::{
    Array, Bytes, Date, DateTime, Decimal, Mutable, MutableArray, NaiveDateTime, Ordered, SharedMutable, TimeDelta,
    TimeOfDay, Uuid,
};
pub use arrow_array;
use arrow_array::builder::{BinaryBuilder, BooleanBuilder, FixedSizeBinaryBuilder, PrimitiveBuilder, StringBuilder};
use arrow_array::types::{
    Date32Type, Decimal128Type, DurationMicrosecondType, Float32Type, Float64Type, Int16Type,
    Int32Type, Int64Type, Int8Type, Time64MicrosecondType, TimestampMicrosecondType, UInt16Type, UInt32Type,
    UInt64Type, UInt8Type,
};
use arrow_array::{
    Array as _, ArrayRef, BinaryArray, BooleanArray, DictionaryArray, FixedSizeBinaryArray, FixedSizeListArray,
    ListArray, MapArray, PrimitiveArray, RecordBatch, RecordBatchOptions, StringArray, StructArray,
};
pub use arrow_buffer;
use arrow_buffer::{NullBuffer, NullBufferBuilder, OffsetBuffer, ScalarBuffer};
pub use arrow_schema;
use arrow_schema::{DataType, Field, Fields, Schema, TimeUnit};
use std::any::Any;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;
use std::rc::Rc;
use std::sync::{Arc, RwLock};

/// Of a table's schema: the tag of the class its rows are of
pub const TAG: &str = "dataclass_native:tag";
/// Of a field which shares an object: the tag of the class of it
pub const SHARED: &str = "dataclass_native:shared";

/// A value cannot be held, or tables are not of the type being read
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Error(pub String);

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Error {}

/// What is read is not of its type, as held
#[derive(Debug)]
pub struct Fault;

pub type Read<T> = Result<T, Fault>;

/// A type which a column may be of
pub trait Column: Sized {
    /// Whether a Shared may be reached from it, however deeply
    const SHARES: bool = false;

    /// What gathers the values of a column
    type Builder: Default;

    /// The column of an array, as what its values are read from
    type Reader: 'static;

    fn data_type() -> DataType;

    /// A field of it: none is declared as not null
    fn field(name: &str) -> Field {
        Field::new(name, Self::data_type(), true)
    }

    /// Gives a row to each object it shares which has none, in the order met
    fn walk(&self, _writer: &mut Writer) {}

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error>;

    fn append_null(builder: &mut Self::Builder);

    fn finish(builder: Self::Builder) -> ArrayRef;

    fn reader(array: &ArrayRef) -> Read<Self::Reader>;

    fn is_null(reader: &Self::Reader, row: usize) -> bool;

    /// The value of a row: which is not null, as only what may be None is
    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self>;
}

/// A struct, whose objects are a table: by the tag of its class, and with the classes which it may share
pub trait Table: Column + 'static {
    const TAG: &'static str;

    /// Says each class which it may share, however deeply: in the order which the schema has them
    fn shared<S: Sharing>(sharing: &mut S) -> Read<()>;
}

/// What is told the classes which a table's objects may share
pub trait Sharing {
    fn class<T: Table + Record>(&mut self) -> Read<()>;
}

/// The table of some objects, and that of each class which they may share: by its tag
pub struct Tables {
    pub root: RecordBatch,
    pub shared: Vec<(String, RecordBatch)>,
}

/// Objects as Arrow tables: a row each, and a column for each field
pub fn to_arrow<'a, T: Table>(values: impl IntoIterator<Item = &'a T>) -> Result<Tables, Error> {
    let mut writer = Writer::default();
    T::shared(&mut writer).map_err(|_| Error("A class is shared which has no table".to_string()))?;
    let mut builder = T::Builder::default();
    for value in values {
        if T::SHARES {
            value.walk(&mut writer);
        }
        T::append(&mut builder, value, &writer)?;
    }
    let root = table::<T>(builder)?;
    // What each shared object shares, after what first met it, not within it: so however many are within one another
    let mut index = 0;
    while index < writer.shared.len() {
        let walk = writer.shared[index].take().expect("what a shared object shares is found once");
        writer.walking = Some(index as u32);
        walk(&mut writer);
        index += 1;
    }
    if writer.may_loop && crate::looped(writer.shared.len(), &writer.holds) {
        return Err(Error("An object which holds itself cannot be written".to_string()));
    }
    // Each after the root, as it is then known what is shared: and nothing more is met in holding them
    let mut shared = Vec::new();
    for index in 0..writer.tables.len() {
        let objects = std::mem::take(&mut writer.tables[index].objects);
        let held = (writer.tables[index].build)(&objects, &writer)?;
        shared.push((writer.tables[index].tag.to_string(), held));
    }
    Ok(Tables { root, shared })
}

/// The objects which Arrow tables hold
pub fn from_arrow<T: Table>(tables: &Tables) -> Result<Vec<T>, Error> {
    from_arrow_given(tables, &[])
}

/// As from_arrow, given by tag the objects which have been made of rows of the shared tables: each where its row is,
/// as whatever shares it holds it, or None where that is to be read. One given is the object of its row, which is
/// not read: so a table may be left out, if the object of each of its rows which is referred to is given
pub fn from_arrow_given<T: Table>(tables: &Tables, objects: &[(String, Vec<Option<Object>>)]) -> Result<Vec<T>, Error> {
    let read = || -> Read<Vec<T>> {
        let mut reading = Reading { given: &tables.shared, objects, tables: Vec::new(), sharing: 0, deep: None };
        T::shared(&mut reading)?;
        let rows: ArrayRef = Arc::new(StructArray::from(tables.root.clone()));
        let reader = T::reader(&rows)?;
        (0..tables.root.num_rows()).map(|row| reading.shallowly(|reading| T::get(&reader, row, reading))).collect()
    };
    read().map_err(|Fault| Error(format!("The tables do not hold {}, as it is held", std::any::type_name::<T>())))
}

/// The table which the rows of a struct are: of its fields, with its tag
fn table<T: Table>(builder: T::Builder) -> Result<RecordBatch, Error> {
    let rows = T::finish(builder);
    let rows = rows.as_any().downcast_ref::<StructArray>().expect("a Table is a struct");
    let metadata = HashMap::from([(TAG.to_string(), T::TAG.to_string())]);
    let schema = Arc::new(Schema::new_with_metadata(rows.fields().clone(), metadata));
    let options = RecordBatchOptions::new().with_row_count(Some(rows.len()));
    RecordBatch::try_new_with_options(schema, rows.columns().to_vec(), &options).map_err(|e| Error(e.to_string()))
}

/// A shared object, as whatever shares it holds it: an `Arc` of it, or of the `RwLock` of one which is not frozen
pub type Object = Arc<dyn Any + Send + Sync>;

struct Written {
    tag: &'static str,
    objects: Vec<Object>,
    build: fn(&[Object], &Writer) -> Result<RecordBatch, Error>,
}

/// The objects which are shared by what is being written: each of which has a row of the table of its class
#[derive(Default)]
pub struct Writer {
    /// By where a shared object is, its row: and which of the shared objects it is
    rows: HashMap<usize, (u32, u32)>,
    tables: Vec<Written>,
    /// What finds the objects which each shared object shares, in the order met: once what met it has been
    shared: Vec<Option<Walk>>,
    /// Which of them is that whose own are being found, if one is: and each pair of them of which the first holds
    /// the second
    walking: Option<u32>,
    holds: Vec<(u32, u32)>,
    /// Whether any is of a class which is not frozen: as only then may one hold itself
    may_loop: bool,
}

type Walk = Box<dyn FnOnce(&mut Writer)>;

impl Sharing for Writer {
    fn class<T: Table + Record>(&mut self) -> Read<()> {
        fn build<T: Table + Record>(objects: &[Object], writer: &Writer) -> Result<RecordBatch, Error> {
            let mut builder = T::Builder::default();
            for object in objects {
                // As it is held: itself, or to be read if it is not frozen
                match object.downcast_ref::<T>() {
                    Some(object) => T::append(&mut builder, object, writer)?,
                    None => {
                        let object = object.downcast_ref::<RwLock<T>>().expect("a table is of the objects of its class");
                        let object = object.read().expect("a Mutable was being written to by what panicked");
                        T::append(&mut builder, &object, writer)?;
                    }
                }
            }
            table::<T>(builder)
        }
        self.tables.push(Written { tag: <T as Table>::TAG, objects: Vec::new(), build: build::<T> });
        Ok(())
    }
}

impl Writer {
    /// Gives a shared object a row, if it has none: those it shares are given theirs once what met it has been
    pub fn share<T: Table + Record>(&mut self, shared: &Arc<T>) {
        let held = || -> (Object, Walk) {
            let shared = shared.clone();
            (shared.clone(), Box::new(move |writer| T::walk(&shared, writer)))
        };
        self.take(<T as Table>::TAG, Arc::as_ptr(shared) as usize, false, held);
    }

    /// As share, of one which is not frozen
    pub fn share_mutable<T: Table + Record>(&mut self, shared: &Mutable<T>) {
        let held = || -> (Object, Walk) {
            let shared = shared.clone();
            (shared.0.clone(), Box::new(move |writer| shared.read().walk(writer)))
        };
        self.take(<T as Table>::TAG, shared.address(), true, held);
    }

    fn take(&mut self, tag: &'static str, address: usize, may_loop: bool, held: impl FnOnce() -> (Object, Walk)) {
        let index = match self.rows.get(&address) {
            Some(&(_, index)) => index,
            None => {
                let Some(table) = self.tables.iter_mut().find(|table| table.tag == tag) else { return };
                let index = self.shared.len() as u32;
                self.rows.insert(address, (table.objects.len() as u32, index));
                let (object, walk) = held();
                table.objects.push(object);
                self.shared.push(Some(walk));
                self.may_loop |= may_loop;
                index
            }
        };
        if let Some(walking) = self.walking {
            self.holds.push((walking, index));
        }
    }

    /// The row of a shared object
    pub fn row<T>(&self, shared: &Arc<T>) -> Result<u32, Error> {
        self.row_at(Arc::as_ptr(shared) as usize)
    }

    /// As row, of one which is not frozen
    pub fn row_mutable<T>(&self, shared: &Mutable<T>) -> Result<u32, Error> {
        self.row_at(shared.address())
    }

    fn row_at(&self, address: usize) -> Result<u32, Error> {
        let row = self.rows.get(&address).map(|&(row, _)| row);
        row.ok_or_else(|| Error("An object is shared whose class the schema does not say is".to_string()))
    }
}

enum Slot {
    Unread,
    Reading,
    Read(Object),
}

struct Held {
    tag: &'static str,
    /// The reader of its rows, as a struct: of the class it is of. None if its table is not given
    reader: Option<Rc<dyn Any>>,
    /// How many rows its table has
    held: usize,
    rows: Vec<Slot>,
}

/// The tables of the objects which are shared by what is being read, and those which have been read
pub struct Reading<'a> {
    given: &'a [(String, RecordBatch)],
    /// By tag, the objects which have been made of rows
    objects: &'a [(String, Vec<Option<Object>>)],
    tables: Vec<Held>,
    /// How many shared objects what is being read is within
    sharing: usize,
    /// A shared object which is within too many others to be read within them: so what is being read is not read
    deep: Option<Deep>,
}

/// How many shared objects one is read within, before it is read first: so that reading is not too deeply nested
const MAX_SHARING: usize = 64;

type Build = for<'r, 'a> fn(&'r mut Reading<'a>, usize, usize) -> Read<()>;

/// A shared object, by its table and row, and what reads it
#[derive(Clone, Copy)]
struct Deep {
    table: usize,
    row: usize,
    build: Build,
}

fn build_frozen<T: Table + Record>(reading: &mut Reading<'_>, table: usize, row: usize) -> Read<()> {
    reading.build(table, row, |value: T| value)
}

fn build_mutable<T: Table + Record>(reading: &mut Reading<'_>, table: usize, row: usize) -> Read<()> {
    reading.build(table, row, RwLock::<T>::new)
}

impl Sharing for Reading<'_> {
    fn class<T: Table + Record>(&mut self) -> Read<()> {
        let tag = <T as Table>::TAG;
        let rows = self.given.iter().find(|(held, _)| held == tag).map(|(_, rows)| rows);
        let objects = self.objects.iter().find(|(held, _)| held == tag).map(|(_, objects)| objects.as_slice());
        // One of which nothing is given is not referred to, or what refers to it is not read
        if rows.is_none() && objects.is_none() {
            return Ok(());
        }
        let reader = match rows {
            Some(rows) => {
                let array: ArrayRef = Arc::new(StructArray::from(rows.clone()));
                Some(Rc::new(T::reader(&array)?) as Rc<dyn Any>)
            }
            None => None,
        };
        let held = rows.map_or(0, RecordBatch::num_rows);
        let objects = objects.unwrap_or_default();
        let slots = (0..held.max(objects.len()))
            .map(|row| match objects.get(row) {
                Some(Some(object)) => Slot::Read(Arc::clone(object)),
                _ => Slot::Unread,
            })
            .collect();
        self.tables.push(Held { tag, reader, held, rows: slots });
        Ok(())
    }
}

impl Reading<'_> {
    /// The shared object which is a row of the table of its class, which is read if it has not been
    pub fn shared<T: Table + Record>(&mut self, row: u32) -> Read<Arc<T>> {
        self.object(row, |value: T| value, build_frozen::<T>)
    }

    /// As shared, of one which is not frozen
    pub fn shared_mutable<T: Table + Record>(&mut self, row: u32) -> Read<Mutable<T>> {
        self.object(row, RwLock::<T>::new, build_mutable::<T>).map(Mutable)
    }

    /// What is made of the shared object which is a row of the table of class T: once, however many refer to it
    fn object<T: Table + Record, O: Any + Send + Sync>(
        &mut self,
        row: u32,
        make: fn(T) -> O,
        build: Build,
    ) -> Read<Arc<O>> {
        let row = row as usize;
        let table = self.tables.iter().position(|table| table.tag == <T as Table>::TAG).ok_or(Fault)?;
        if let Slot::Unread = self.tables[table].rows.get(row).ok_or(Fault)? {
            if self.sharing == MAX_SHARING {
                // Within too many others to be read within them: it is read first
                self.deep = Some(Deep { table, row, build });
                return Err(Fault);
            }
            self.build(table, row, make)?;
        }
        match &self.tables[table].rows[row] {
            Slot::Read(object) => Arc::clone(object).downcast().map_err(|_| Fault),
            // It shares itself, which no object held could
            _ => Err(Fault),
        }
    }

    /// Reads the shared object of a row, if it has not been
    fn build<T: Table + Record, O: Any + Send + Sync>(&mut self, table: usize, row: usize, make: fn(T) -> O) -> Read<()> {
        match self.tables[table].rows[row] {
            Slot::Unread => {}
            Slot::Read(_) => return Ok(()),
            Slot::Reading => return Err(Fault),
        }
        // One of no table, or which is not of it, is read only if it is given
        if row >= self.tables[table].held {
            return Err(Fault);
        }
        let reader = Rc::clone(self.tables[table].reader.as_ref().ok_or(Fault)?);
        let reader = reader.downcast_ref::<T::Reader>().ok_or(Fault)?;
        self.tables[table].rows[row] = Slot::Reading;
        self.sharing += 1;
        let read = T::get(reader, row, self);
        self.sharing -= 1;
        match read {
            Ok(value) => {
                self.tables[table].rows[row] = Slot::Read(Arc::new(make(value)));
                Ok(())
            }
            Err(fault) => {
                // Not read, e.g. as what it shares is to be read first
                self.tables[table].rows[row] = Slot::Unread;
                Err(fault)
            }
        }
    }

    /// What read gives, however many shared objects are within one another: each which is within too many is read
    /// first, and then what was reading it again
    fn shallowly<T>(&mut self, mut read: impl FnMut(&mut Self) -> Read<T>) -> Read<T> {
        let mut first: Vec<Deep> = Vec::new();
        loop {
            let read = match first.last().copied() {
                None => read(self).map(Some),
                Some(deep) => (deep.build)(self, deep.table, deep.row).map(|()| None),
            };
            if let Some(deep) = self.deep.take() {
                // Met again in reading itself: it shares itself, which no object held could
                if first.iter().any(|other| (other.table, other.row) == (deep.table, deep.row)) {
                    return Err(Fault);
                }
                first.push(deep);
                continue;
            }
            match read? {
                Some(value) => return Ok(value),
                None => {
                    first.pop();
                }
            }
        }
    }
}

/// The array which an array of some type is, if it is one
pub fn cast<A: Clone + 'static>(array: &ArrayRef) -> Read<A> {
    array.as_any().downcast_ref::<A>().cloned().ok_or(Fault)
}

impl Column for bool {
    type Builder = BooleanBuilder;
    type Reader = BooleanArray;

    fn data_type() -> DataType {
        DataType::Boolean
    }

    fn append(builder: &mut Self::Builder, value: &Self, _: &Writer) -> Result<(), Error> {
        builder.append_value(*value);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
        (!reader.is_null(row)).then(|| reader.value(row)).ok_or(Fault)
    }
}

/// A type which is held as a number of Arrow's: by how it is one, and how it is made of one
macro_rules! primitive {
    ($([$($generics:tt)*] $of:ty: $arrow:ty, $data:expr, |$value:ident| $native:expr, |$read:ident| $made:expr;)*) => {$(
        impl<$($generics)*> Column for $of {
            type Builder = PrimitiveBuilder<$arrow>;
            type Reader = PrimitiveArray<$arrow>;

            fn data_type() -> DataType {
                $data
            }

            fn append(builder: &mut Self::Builder, $value: &Self, _: &Writer) -> Result<(), Error> {
                builder.append_value($native);
                Ok(())
            }

            fn append_null(builder: &mut Self::Builder) {
                builder.append_null();
            }

            fn finish(mut builder: Self::Builder) -> ArrayRef {
                Arc::new(builder.finish().with_data_type(<Self as Column>::data_type()))
            }

            fn reader(array: &ArrayRef) -> Read<Self::Reader> {
                let reader: Self::Reader = cast(array)?;
                // Of its unit, and its places: and of a timezone, whatever that is, if it is to have one
                let same = match (reader.data_type(), &<Self as Column>::data_type()) {
                    (DataType::Timestamp(unit, zone), DataType::Timestamp(of, zoned)) => {
                        unit == of && zone.is_some() == zoned.is_some()
                    }
                    (DataType::Decimal128(_, scale), DataType::Decimal128(_, of)) => scale == of,
                    (held, of) => held == of,
                };
                same.then_some(reader).ok_or(Fault)
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
                if reader.is_null(row) {
                    return Err(Fault);
                }
                let $read = reader.value(row);
                $made
            }
        }
    )*};
}

fn microseconds(zone: Option<&str>) -> DataType {
    DataType::Timestamp(TimeUnit::Microsecond, zone.map(Arc::from))
}

primitive! {
    [] i8: Int8Type, DataType::Int8, |value| *value, |read| Ok(read);
    [] i16: Int16Type, DataType::Int16, |value| *value, |read| Ok(read);
    [] i32: Int32Type, DataType::Int32, |value| *value, |read| Ok(read);
    [] i64: Int64Type, DataType::Int64, |value| *value, |read| Ok(read);
    [] u8: UInt8Type, DataType::UInt8, |value| *value, |read| Ok(read);
    [] u16: UInt16Type, DataType::UInt16, |value| *value, |read| Ok(read);
    [] u32: UInt32Type, DataType::UInt32, |value| *value, |read| Ok(read);
    [] u64: UInt64Type, DataType::UInt64, |value| *value, |read| Ok(read);
    [] f32: Float32Type, DataType::Float32, |value| *value, |read| Ok(read);
    [] f64: Float64Type, DataType::Float64, |value| *value, |read| Ok(read);
    [] Date: Date32Type, DataType::Date32, |value| value.0, |read| Ok(Date(read));
    [] TimeOfDay: Time64MicrosecondType, DataType::Time64(TimeUnit::Microsecond), |value| value.0,
        |read| Ok(TimeOfDay(read));
    [] DateTime: TimestampMicrosecondType, microseconds(Some("UTC")), |value| value.0, |read| Ok(DateTime(read));
    [] NaiveDateTime: TimestampMicrosecondType, microseconds(None), |value| value.0, |read| Ok(NaiveDateTime(read));
    [] TimeDelta: DurationMicrosecondType, DataType::Duration(TimeUnit::Microsecond), |value| value.0,
        |read| Ok(TimeDelta(read));
    [const PLACES: u32] Decimal<PLACES>: Decimal128Type, DataType::Decimal128(18, PLACES as i8),
        |value| i128::from(value.0),
        |read| i64::try_from(read).ok().map(Decimal).filter(Decimal::fits).ok_or(Fault);
}

impl Column for String {
    type Builder = StringBuilder;
    type Reader = StringArray;

    fn data_type() -> DataType {
        DataType::Utf8
    }

    fn append(builder: &mut Self::Builder, value: &Self, _: &Writer) -> Result<(), Error> {
        builder.append_value(value);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
        (!reader.is_null(row)).then(|| reader.value(row).to_string()).ok_or(Fault)
    }
}

impl Column for Bytes {
    type Builder = BinaryBuilder;
    type Reader = BinaryArray;

    fn data_type() -> DataType {
        DataType::Binary
    }

    fn append(builder: &mut Self::Builder, value: &Self, _: &Writer) -> Result<(), Error> {
        builder.append_value(&value.0);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
        (!reader.is_null(row)).then(|| Bytes(reader.value(row).to_vec())).ok_or(Fault)
    }
}

/// Of the 16 bytes of each UUID
pub struct Uuids(FixedSizeBinaryBuilder);

impl Default for Uuids {
    fn default() -> Self {
        Self(FixedSizeBinaryBuilder::new(16))
    }
}

/// As Arrow's own UUID, `arrow.uuid`: which is held as its 16 bytes
impl Column for Uuid {
    type Builder = Uuids;
    type Reader = FixedSizeBinaryArray;

    fn data_type() -> DataType {
        DataType::FixedSizeBinary(16)
    }

    fn field(name: &str) -> Field {
        let extension = [("ARROW:extension:name", "arrow.uuid"), ("ARROW:extension:metadata", "")];
        let metadata = extension.into_iter().map(|(key, value)| (key.to_string(), value.to_string()));
        Field::new(name, Self::data_type(), true).with_metadata(metadata.collect())
    }

    fn append(builder: &mut Self::Builder, value: &Self, _: &Writer) -> Result<(), Error> {
        builder.0.append_value(value.0).map_err(|error| Error(error.to_string()))
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.0.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.0.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast::<FixedSizeBinaryArray>(array).ok().filter(|reader| reader.value_length() == 16).ok_or(Fault)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
        if reader.is_null(row) {
            return Err(Fault);
        }
        <[u8; 16]>::try_from(reader.value(row)).map(Uuid).map_err(|_| Fault)
    }
}

/// An enum: by the names of its members, in their order, which its dictionary is of
pub trait Member: Copy + PartialEq + 'static {
    const MEMBERS: &'static [(Self, &'static str)];
}

/// The dictionary of an enum which was read, as the member each of its names is of: and the place in it of each row
pub struct Members<E> {
    of: Vec<Option<E>>,
    keys: PrimitiveArray<Int32Type>,
}

/// What an enum is held as: used by `arrow_enum!`
pub mod members {
    use super::*;

    pub fn data_type() -> DataType {
        DataType::Dictionary(Box::new(DataType::Int32), Box::new(DataType::Utf8))
    }

    pub fn append<E: Member>(builder: &mut PrimitiveBuilder<Int32Type>, value: &E) -> Result<(), Error> {
        let place = E::MEMBERS.iter().position(|(member, _)| member == value);
        builder.append_value(place.ok_or_else(|| Error("A value which is not a member".to_string()))? as i32);
        Ok(())
    }

    pub fn finish<E: Member>(mut builder: PrimitiveBuilder<Int32Type>) -> ArrayRef {
        let names: StringArray = E::MEMBERS.iter().map(|(_, name)| Some(*name)).collect();
        Arc::new(DictionaryArray::new(builder.finish(), Arc::new(names)))
    }

    pub fn reader<E: Member>(array: &ArrayRef) -> Read<Members<E>> {
        let held: DictionaryArray<Int32Type> = cast(array)?;
        let names: StringArray = cast(held.values())?;
        let member = |name: Option<&str>| E::MEMBERS.iter().find(|(_, of)| Some(*of) == name).map(|(member, _)| *member);
        Ok(Members { of: names.iter().map(member).collect(), keys: held.keys().clone() })
    }

    pub fn is_null<E>(reader: &Members<E>, row: usize) -> bool {
        reader.keys.is_null(row)
    }

    pub fn get<E: Member>(reader: &Members<E>, row: usize) -> Read<E> {
        if reader.keys.is_null(row) {
            return Err(Fault);
        }
        reader.of.get(reader.keys.value(row) as usize).copied().flatten().ok_or(Fault)
    }
}

/// null for None, else as its T
impl<T: Column> Column for Option<T> {
    const SHARES: bool = T::SHARES;
    type Builder = T::Builder;
    type Reader = T::Reader;

    fn data_type() -> DataType {
        T::data_type()
    }

    fn field(name: &str) -> Field {
        T::field(name)
    }

    fn walk(&self, writer: &mut Writer) {
        if let Some(value) = self {
            value.walk(writer);
        }
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        match value {
            Some(value) => T::append(builder, value, writer),
            None => {
                T::append_null(builder);
                Ok(())
            }
        }
    }

    fn append_null(builder: &mut Self::Builder) {
        T::append_null(builder);
    }

    fn finish(builder: Self::Builder) -> ArrayRef {
        T::finish(builder)
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        T::reader(array)
    }

    fn is_null(_: &Self::Reader, _: usize) -> bool {
        false
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        if T::is_null(reader, row) {
            Ok(None)
        } else {
            T::get(reader, row, tables).map(Some)
        }
    }
}

/// As its float
impl<F: Column> Column for Ordered<F> {
    type Builder = F::Builder;
    type Reader = F::Reader;

    fn data_type() -> DataType {
        F::data_type()
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        F::append(builder, &value.0, writer)
    }

    fn append_null(builder: &mut Self::Builder) {
        F::append_null(builder);
    }

    fn finish(builder: Self::Builder) -> ArrayRef {
        F::finish(builder)
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        F::reader(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        F::is_null(reader, row)
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        F::get(reader, row, tables).map(Ordered)
    }
}

/// The rows of a list, or of a map: where the values of each end, among those of them all
pub struct Lists<B> {
    ends: Vec<i32>,
    count: i32,
    values: B,
    nulls: NullBufferBuilder,
}

impl<B: Default> Default for Lists<B> {
    fn default() -> Self {
        Self { ends: vec![0], count: 0, values: B::default(), nulls: NullBufferBuilder::new(0) }
    }
}

impl<B> Lists<B> {
    fn end(&mut self, added: usize, valid: bool) {
        self.count += added as i32;
        self.ends.push(self.count);
        self.nulls.append(valid);
    }

    fn offsets(&mut self) -> (OffsetBuffer<i32>, Option<NullBuffer>) {
        (OffsetBuffer::new(ScalarBuffer::from(std::mem::take(&mut self.ends))), self.nulls.finish())
    }
}

/// A list which was read: the values of them all, and where those of each row are among them
pub struct Listed<R> {
    offsets: OffsetBuffer<i32>,
    nulls: Option<NullBuffer>,
    values: R,
}

impl<R> Listed<R> {
    fn is_null(&self, row: usize) -> bool {
        self.nulls.as_ref().is_some_and(|nulls| nulls.is_null(row))
    }

    /// Which of the values are of a row: which is not null
    fn of(&self, row: usize) -> Read<std::ops::Range<usize>> {
        if self.is_null(row) {
            return Err(Fault);
        }
        Ok(self.offsets[row] as usize..self.offsets[row + 1] as usize)
    }
}

fn list_type<T: Column>() -> DataType {
    DataType::List(Arc::new(T::field("item")))
}

fn list_append<'a, T: Column + 'a>(
    builder: &mut Lists<T::Builder>,
    items: impl ExactSizeIterator<Item = &'a T>,
    writer: &Writer,
) -> Result<(), Error> {
    let count = items.len();
    for item in items {
        T::append(&mut builder.values, item, writer)?;
    }
    builder.end(count, true);
    Ok(())
}

fn list_finish<T: Column>(mut builder: Lists<T::Builder>) -> ArrayRef {
    let (offsets, nulls) = builder.offsets();
    Arc::new(ListArray::new(Arc::new(T::field("item")), offsets, T::finish(builder.values), nulls))
}

fn list_reader<T: Column>(array: &ArrayRef) -> Read<Listed<T::Reader>> {
    let list: ListArray = cast(array)?;
    Ok(Listed { offsets: list.offsets().clone(), nulls: list.nulls().cloned(), values: T::reader(list.values())? })
}

macro_rules! list {
    ($($of:ident $(: $bound:ident)?),*) => {$(
        impl<T: Column $(+ $bound)?> Column for $of<T> {
            const SHARES: bool = T::SHARES;
            type Builder = Lists<T::Builder>;
            type Reader = Listed<T::Reader>;

            fn data_type() -> DataType {
                list_type::<T>()
            }

            fn walk(&self, writer: &mut Writer) {
                if T::SHARES {
                    self.iter().for_each(|item| item.walk(writer));
                }
            }

            fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
                list_append(builder, value.iter(), writer)
            }

            fn append_null(builder: &mut Self::Builder) {
                builder.end(0, false);
            }

            fn finish(builder: Self::Builder) -> ArrayRef {
                list_finish::<T>(builder)
            }

            fn reader(array: &ArrayRef) -> Read<Self::Reader> {
                list_reader::<T>(array)
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
                reader.of(row)?.map(|at| T::get(&reader.values, at, tables)).collect()
            }
        }
    )*};
}

// A frozenset is a list in ascending order: read whatever its order
list!(Vec, BTreeSet: Ord);

/// The keys and the values of the rows of a map
#[derive(Default)]
pub struct Entries<K, V> {
    keys: K,
    values: V,
}

fn entries<K: Column, V: Column>() -> Fields {
    Fields::from(vec![K::field("key").with_nullable(false), V::field("value")])
}

/// A map, in ascending order of key: read whatever its order
impl<K: Column + Ord, V: Column> Column for BTreeMap<K, V> {
    const SHARES: bool = V::SHARES;
    type Builder = Lists<Entries<K::Builder, V::Builder>>;
    type Reader = Listed<Entries<K::Reader, V::Reader>>;

    fn data_type() -> DataType {
        DataType::Map(Arc::new(Field::new("entries", DataType::Struct(entries::<K, V>()), false)), true)
    }

    fn walk(&self, writer: &mut Writer) {
        if V::SHARES {
            self.values().for_each(|value| value.walk(writer));
        }
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        for (key, held) in value {
            K::append(&mut builder.values.keys, key, writer)?;
            V::append(&mut builder.values.values, held, writer)?;
        }
        builder.end(value.len(), true);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.end(0, false);
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        let (offsets, nulls) = builder.offsets();
        let held = vec![K::finish(builder.values.keys), V::finish(builder.values.values)];
        let held = StructArray::new(entries::<K, V>(), held, None);
        let DataType::Map(field, sorted) = Self::data_type() else { unreachable!() };
        Arc::new(MapArray::new(field, offsets, held, nulls, sorted))
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        let map: MapArray = cast(array)?;
        let values = Entries { keys: K::reader(map.keys())?, values: V::reader(map.values())? };
        Ok(Listed { offsets: map.offsets().clone(), nulls: map.nulls().cloned(), values })
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        let Entries { keys, values } = &reader.values;
        reader.of(row)?.map(|at| Ok((K::get(keys, at, tables)?, V::get(values, at, tables)?))).collect()
    }
}

/// The rows of a struct: the builder of each of its fields, and which rows are null
pub struct Rows<B> {
    pub fields: B,
    pub nulls: NullBufferBuilder,
    pub len: usize,
}

/// The builders of a struct's fields, new: which a tuple of so many as a struct may have is not, by Default
pub trait Fresh {
    fn fresh() -> Self;
}

macro_rules! fresh {
    () => {
        impl Fresh for () {
            fn fresh() -> Self {}
        }
    };
    ($first:ident $($rest:ident)*) => {
        impl<$first: Default, $($rest: Default),*> Fresh for ($first, $($rest,)*) {
            fn fresh() -> Self {
                ($first::default(), $($rest::default(),)*)
            }
        }

        fresh!($($rest)*);
    };
}

// Of as many fields as a struct may have: 120
#[rustfmt::skip]
fresh!(
    A0 A1 A2 A3 A4 A5 A6 A7 A8 A9 A10 A11 A12 A13 A14 A15 A16 A17 A18 A19
    A20 A21 A22 A23 A24 A25 A26 A27 A28 A29 A30 A31 A32 A33 A34 A35 A36 A37 A38 A39
    A40 A41 A42 A43 A44 A45 A46 A47 A48 A49 A50 A51 A52 A53 A54 A55 A56 A57 A58 A59
    A60 A61 A62 A63 A64 A65 A66 A67 A68 A69 A70 A71 A72 A73 A74 A75 A76 A77 A78 A79
    A80 A81 A82 A83 A84 A85 A86 A87 A88 A89 A90 A91 A92 A93 A94 A95 A96 A97 A98 A99
    A100 A101 A102 A103 A104 A105 A106 A107 A108 A109 A110 A111 A112 A113 A114 A115 A116 A117 A118 A119
);

impl<B: Fresh> Default for Rows<B> {
    fn default() -> Self {
        Self { fields: B::fresh(), nulls: NullBufferBuilder::new(0), len: 0 }
    }
}

impl<B> Rows<B> {
    pub fn end(&mut self, valid: bool) {
        self.nulls.append(valid);
        self.len += 1;
    }
}

/// The struct of the arrays of its fields: of so many rows, some of which may be null
pub fn rows(fields: Vec<Field>, arrays: Vec<ArrayRef>, mut nulls: NullBufferBuilder, len: usize) -> ArrayRef {
    let nulls = nulls.finish();
    Arc::new(if fields.is_empty() {
        StructArray::new_empty_fields(len, nulls)
    } else {
        StructArray::new(Fields::from(fields), arrays, nulls)
    })
}

/// A struct which was read: the reader of each of its fields which has a column, and which rows are null
pub struct Struct<R> {
    pub fields: R,
    pub nulls: Option<NullBuffer>,
    pub held: StructArray,
}

impl<R> Struct<R> {
    pub fn is_null(&self, row: usize) -> bool {
        self.nulls.as_ref().is_some_and(|nulls| nulls.is_null(row))
    }
}

/// The struct which an array is, and its column of a name: if it has one
pub fn column<T: Column>(held: &StructArray, name: &str) -> Read<Option<T::Reader>> {
    held.column_by_name(name).map(T::reader).transpose()
}

macro_rules! tuple {
    ($($name:ident $index:tt),+) => {
        /// A struct, of a field for each: named for its place
        impl<$($name: Column),+> Column for ($($name,)+) {
            const SHARES: bool = $($name::SHARES)||+;
            type Builder = Rows<($($name::Builder,)+)>;
            type Reader = Struct<($($name::Reader,)+)>;

            fn data_type() -> DataType {
                DataType::Struct(Fields::from(vec![$($name::field(stringify!($index))),+]))
            }

            fn walk(&self, writer: &mut Writer) {
                $(if $name::SHARES {
                    self.$index.walk(writer);
                })+
            }

            fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
                $($name::append(&mut builder.fields.$index, &value.$index, writer)?;)+
                builder.end(true);
                Ok(())
            }

            fn append_null(builder: &mut Self::Builder) {
                $($name::append_null(&mut builder.fields.$index);)+
                builder.end(false);
            }

            fn finish(builder: Self::Builder) -> ArrayRef {
                let Rows { fields, nulls, len } = builder;
                let arrays = vec![$($name::finish(fields.$index)),+];
                rows(vec![$($name::field(stringify!($index))),+], arrays, nulls, len)
            }

            fn reader(array: &ArrayRef) -> Read<Self::Reader> {
                let held: StructArray = cast(array)?;
                let fields = ($(column::<$name>(&held, stringify!($index))?.ok_or(Fault)?,)+);
                Ok(Struct { fields, nulls: held.nulls().cloned(), held })
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
                if reader.is_null(row) {
                    return Err(Fault);
                }
                Ok(($($name::get(&reader.fields.$index, row, tables)?,)+))
            }
        }
    };
}

tuple!(A 0);
tuple!(A 0, B 1);
tuple!(A 0, B 1, C 2);
tuple!(A 0, B 1, C 2, D 3);
tuple!(A 0, B 1, C 2, D 3, E 4);
tuple!(A 0, B 1, C 2, D 3, E 4, F 5);
tuple!(A 0, B 1, C 2, D 3, E 4, F 5, G 6);
tuple!(A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7);

/// The row, in the table of its class, of the object it shares
impl<T: Table + Record> Column for Arc<T> {
    const SHARES: bool = true;
    type Builder = PrimitiveBuilder<UInt32Type>;
    type Reader = PrimitiveArray<UInt32Type>;

    fn data_type() -> DataType {
        DataType::UInt32
    }

    fn field(name: &str) -> Field {
        let metadata = HashMap::from([(SHARED.to_string(), <T as Table>::TAG.to_string())]);
        Field::new(name, DataType::UInt32, true).with_metadata(metadata)
    }

    fn walk(&self, writer: &mut Writer) {
        writer.share(self);
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        builder.append_value(writer.row(value)?);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        if reader.is_null(row) {
            return Err(Fault);
        }
        tables.shared(reader.value(row))
    }
}

/// One which is not frozen, likewise
impl<T: Table + Record> Column for SharedMutable<T> {
    const SHARES: bool = true;
    type Builder = PrimitiveBuilder<UInt32Type>;
    type Reader = PrimitiveArray<UInt32Type>;

    fn data_type() -> DataType {
        DataType::UInt32
    }

    fn field(name: &str) -> Field {
        <Arc<T> as Column>::field(name)
    }

    fn walk(&self, writer: &mut Writer) {
        writer.share_mutable(self);
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        builder.append_value(writer.row_mutable(value)?);
        Ok(())
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        if reader.is_null(row) {
            return Err(Fault);
        }
        tables.shared_mutable(reader.value(row)).map(SharedMutable::from)
    }
}

/// As its T
impl<T: Column> Column for Mutable<T> {
    const SHARES: bool = T::SHARES;
    type Builder = T::Builder;
    type Reader = T::Reader;

    fn data_type() -> DataType {
        T::data_type()
    }

    fn field(name: &str) -> Field {
        T::field(name)
    }

    fn walk(&self, writer: &mut Writer) {
        self.read().walk(writer);
    }

    fn append(builder: &mut Self::Builder, value: &Self, writer: &Writer) -> Result<(), Error> {
        T::append(builder, &value.read(), writer)
    }

    fn append_null(builder: &mut Self::Builder) {
        T::append_null(builder);
    }

    fn finish(builder: Self::Builder) -> ArrayRef {
        T::finish(builder)
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        T::reader(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        T::is_null(reader, row)
    }

    fn get(reader: &Self::Reader, row: usize, tables: &mut Reading) -> Read<Self> {
        T::get(reader, row, tables).map(Mutable::new)
    }
}

/// What an array may be of: its numbers are held as a tuple of them is, which is binary if they are bytes
pub trait Numbers: Copy + 'static {
    type Builder: Default;
    type Reader: 'static;

    fn data_type() -> DataType;

    fn append(builder: &mut Self::Builder, numbers: &[Self]);

    fn append_null(builder: &mut Self::Builder);

    fn finish(builder: Self::Builder) -> ArrayRef;

    fn reader(array: &ArrayRef) -> Read<Self::Reader>;

    fn is_null(reader: &Self::Reader, row: usize) -> bool;

    fn get(reader: &Self::Reader, row: usize) -> Read<Vec<Self>>;
}

impl Numbers for u8 {
    type Builder = BinaryBuilder;
    type Reader = BinaryArray;

    fn data_type() -> DataType {
        DataType::Binary
    }

    fn append(builder: &mut Self::Builder, numbers: &[Self]) {
        builder.append_value(numbers);
    }

    fn append_null(builder: &mut Self::Builder) {
        builder.append_null();
    }

    fn finish(mut builder: Self::Builder) -> ArrayRef {
        Arc::new(builder.finish())
    }

    fn reader(array: &ArrayRef) -> Read<Self::Reader> {
        cast(array)
    }

    fn is_null(reader: &Self::Reader, row: usize) -> bool {
        reader.is_null(row)
    }

    fn get(reader: &Self::Reader, row: usize) -> Read<Vec<Self>> {
        (!reader.is_null(row)).then(|| reader.value(row).to_vec()).ok_or(Fault)
    }
}

macro_rules! numbers {
    ($($number:ty: $arrow:ty),*) => {$(
        impl Numbers for $number {
            type Builder = Lists<PrimitiveBuilder<$arrow>>;
            type Reader = Listed<PrimitiveArray<$arrow>>;

            fn data_type() -> DataType {
                list_type::<$number>()
            }

            fn append(builder: &mut Self::Builder, numbers: &[Self]) {
                builder.values.append_slice(numbers);
                builder.end(numbers.len(), true);
            }

            fn append_null(builder: &mut Self::Builder) {
                builder.end(0, false);
            }

            fn finish(builder: Self::Builder) -> ArrayRef {
                list_finish::<$number>(builder)
            }

            fn reader(array: &ArrayRef) -> Read<Self::Reader> {
                list_reader::<$number>(array)
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            fn get(reader: &Self::Reader, row: usize) -> Read<Vec<Self>> {
                let of = reader.of(row)?;
                // Of numbers alone, none of which is null
                if reader.values.null_count() != 0 {
                    return Err(Fault);
                }
                Ok(reader.values.values()[of].to_vec())
            }
        }
    )*};
}

numbers!(i8: Int8Type, i16: Int16Type, i32: Int32Type, i64: Int64Type, u16: UInt16Type, u32: UInt32Type,
         u64: UInt64Type, f32: Float32Type, f64: Float64Type);

/// The rows of an array of numbers: its numbers, and its shape if it is of more than one dimension
pub struct Shaped<T: Numbers> {
    data: T::Builder,
    shape: PrimitiveBuilder<Int32Type>,
    shapes: NullBufferBuilder,
    nulls: NullBufferBuilder,
    len: usize,
}

impl<T: Numbers> Default for Shaped<T> {
    fn default() -> Self {
        let nulls = || NullBufferBuilder::new(0);
        Self { data: T::Builder::default(), shape: PrimitiveBuilder::new(), shapes: nulls(), nulls: nulls(), len: 0 }
    }
}

/// An array of numbers which was read
pub struct ShapedReader<T: Numbers> {
    data: T::Reader,
    /// Of one of more than one dimension: its shapes, and which rows are null
    shape: Option<(PrimitiveArray<Int32Type>, Option<NullBuffer>)>,
    /// Where the shape of its first row is, among them
    at: usize,
}

fn shape_field<const N: usize>() -> Field {
    let sizes = DataType::FixedSizeList(Arc::new(Field::new("item", DataType::Int32, true)), N as i32);
    Field::new("shape", sizes, true)
}

fn array_type<T: Numbers, const N: usize>() -> DataType {
    if N == 1 {
        return T::data_type();
    }
    // As Arrow's arrow.variable_shape_tensor is stored
    DataType::Struct(Fields::from(vec![Field::new("data", T::data_type(), true), shape_field::<N>()]))
}

fn array_append<T: Numbers, const N: usize>(builder: &mut Shaped<T>, shape: &[usize; N], numbers: &[T]) {
    T::append(&mut builder.data, numbers);
    if N > 1 {
        shape.iter().for_each(|size| builder.shape.append_value(*size as i32));
        builder.shapes.append_non_null();
        builder.nulls.append_non_null();
        builder.len += 1;
    }
}

fn array_append_null<T: Numbers, const N: usize>(builder: &mut Shaped<T>) {
    T::append_null(&mut builder.data);
    if N > 1 {
        (0..N).for_each(|_| builder.shape.append_null());
        builder.shapes.append_null();
        builder.nulls.append_null();
        builder.len += 1;
    }
}

fn array_finish<T: Numbers, const N: usize>(mut builder: Shaped<T>) -> ArrayRef {
    let data = T::finish(builder.data);
    if N == 1 {
        return data;
    }
    let DataType::FixedSizeList(item, size) = shape_field::<N>().data_type().clone() else { unreachable!() };
    let shape = FixedSizeListArray::new(item, size, Arc::new(builder.shape.finish()), builder.shapes.finish());
    let fields = vec![Field::new("data", T::data_type(), true), shape_field::<N>()];
    rows(fields, vec![data, Arc::new(shape)], builder.nulls, builder.len)
}

fn array_reader<T: Numbers, const N: usize>(array: &ArrayRef) -> Read<ShapedReader<T>> {
    if N == 1 {
        return Ok(ShapedReader { data: T::reader(array)?, shape: None, at: 0 });
    }
    let held: StructArray = cast(array)?;
    let shape: FixedSizeListArray = cast(held.column_by_name("shape").ok_or(Fault)?)?;
    if shape.value_length() != N as i32 {
        return Err(Fault);
    }
    let sizes: PrimitiveArray<Int32Type> = cast(shape.values())?;
    let data = T::reader(held.column_by_name("data").ok_or(Fault)?)?;
    let at = shape.value_offset(0) as usize;
    Ok(ShapedReader { data, shape: Some((sizes, held.nulls().cloned())), at })
}

fn array_is_null<T: Numbers>(reader: &ShapedReader<T>, row: usize) -> bool {
    match &reader.shape {
        Some((_, nulls)) => nulls.as_ref().is_some_and(|nulls| nulls.is_null(row)),
        None => T::is_null(&reader.data, row),
    }
}

fn array_get<T: Numbers, const N: usize>(reader: &ShapedReader<T>, row: usize) -> Read<([usize; N], Vec<T>)> {
    if array_is_null(reader, row) {
        return Err(Fault);
    }
    let numbers = T::get(&reader.data, row)?;
    let mut shape = [numbers.len(); N];
    if let Some((sizes, _)) = &reader.shape {
        for (place, size) in shape.iter_mut().enumerate() {
            let at = reader.at + row * N + place;
            *size = usize::try_from(sizes.value(at)).ok().filter(|_| !sizes.is_null(at)).ok_or(Fault)?;
        }
    }
    Ok((shape, numbers))
}

macro_rules! array {
    ($($of:ident, |$value:ident| $numbers:expr;)*) => {$(
        impl<T: Numbers, const N: usize> Column for $of<T, N> {
            type Builder = Shaped<T>;
            type Reader = ShapedReader<T>;

            fn data_type() -> DataType {
                array_type::<T, N>()
            }

            fn append(builder: &mut Self::Builder, $value: &Self, _: &Writer) -> Result<(), Error> {
                array_append(builder, $value.shape(), $numbers);
                Ok(())
            }

            fn append_null(builder: &mut Self::Builder) {
                array_append_null::<T, N>(builder);
            }

            fn finish(builder: Self::Builder) -> ArrayRef {
                array_finish::<T, N>(builder)
            }

            fn reader(array: &ArrayRef) -> Read<Self::Reader> {
                array_reader::<T, N>(array)
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                array_is_null(reader, row)
            }

            fn get(reader: &Self::Reader, row: usize, _: &mut Reading) -> Read<Self> {
                let (shape, numbers) = array_get::<T, N>(reader, row)?;
                $of::new(numbers, shape).ok_or(Fault)
            }
        }
    )*};
}

array! {
    Array, |value| value.as_slice();
    MutableArray, |value| &value.read();
}

/// An enum, as the names of its members: `arrow_enum!(Currency { USD = "USD", EUR = "EUR" })`
#[macro_export]
macro_rules! arrow_enum {
    ($of:ident { $($member:ident = $name:literal),* $(,)? }) => {
        impl $crate::arrow::Member for $of {
            const MEMBERS: &'static [(Self, &'static str)] = &[$(($of::$member, $name)),*];
        }

        impl $crate::arrow::Column for $of {
            type Builder = $crate::arrow::arrow_array::builder::Int32Builder;
            type Reader = $crate::arrow::Members<$of>;

            fn data_type() -> $crate::arrow::arrow_schema::DataType {
                $crate::arrow::members::data_type()
            }

            fn append(
                builder: &mut Self::Builder,
                value: &Self,
                _: &$crate::arrow::Writer,
            ) -> Result<(), $crate::arrow::Error> {
                $crate::arrow::members::append(builder, value)
            }

            fn append_null(builder: &mut Self::Builder) {
                builder.append_null();
            }

            fn finish(builder: Self::Builder) -> $crate::arrow::arrow_array::ArrayRef {
                $crate::arrow::members::finish::<$of>(builder)
            }

            fn reader(array: &$crate::arrow::arrow_array::ArrayRef) -> $crate::arrow::Read<Self::Reader> {
                $crate::arrow::members::reader(array)
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                $crate::arrow::members::is_null(reader, row)
            }

            fn get(reader: &Self::Reader, row: usize, _: &mut $crate::arrow::Reading) -> $crate::arrow::Read<Self> {
                $crate::arrow::members::get(reader, row)
            }
        }
    };
}

/// A struct, as a struct of a field for each of its own: and as the table which its objects are. Each field is given
/// as its place, its name in Rust, its type, its name in Python and whether it has a default:
/// `arrow_struct!(Money, "schemas.common.Money", false, [], { 0: amount: f64 = "amount", false; })`
#[macro_export]
macro_rules! arrow_struct {
    ($of:ident, $tag:literal, $shares:literal, [$($shared:ty),*],
     { $($index:tt: $field:ident: $type:ty = $name:literal, $default:literal;)* }) => {
        impl $crate::arrow::Column for $of {
            const SHARES: bool = $shares;
            type Builder = $crate::arrow::Rows<($(<$type as $crate::arrow::Column>::Builder,)*)>;
            type Reader = $crate::arrow::Struct<($(Option<<$type as $crate::arrow::Column>::Reader>,)*)>;

            fn data_type() -> $crate::arrow::arrow_schema::DataType {
                $crate::arrow::arrow_schema::DataType::Struct($crate::arrow::arrow_schema::Fields::from(vec![
                    $(<$type as $crate::arrow::Column>::field($name)),*
                ]))
            }

            #[allow(unused_variables)]
            fn walk(&self, writer: &mut $crate::arrow::Writer) {
                $(if <$type as $crate::arrow::Column>::SHARES {
                    $crate::arrow::Column::walk(&self.$field, writer);
                })*
            }

            #[allow(unused_variables)]
            fn append(
                builder: &mut Self::Builder,
                value: &Self,
                writer: &$crate::arrow::Writer,
            ) -> Result<(), $crate::arrow::Error> {
                $(<$type as $crate::arrow::Column>::append(&mut builder.fields.$index, &value.$field, writer)?;)*
                builder.end(true);
                Ok(())
            }

            fn append_null(builder: &mut Self::Builder) {
                $(<$type as $crate::arrow::Column>::append_null(&mut builder.fields.$index);)*
                builder.end(false);
            }

            #[allow(unused_variables)]
            fn finish(builder: Self::Builder) -> $crate::arrow::arrow_array::ArrayRef {
                let $crate::arrow::Rows { fields, nulls, len } = builder;
                let arrays = vec![$(<$type as $crate::arrow::Column>::finish(fields.$index)),*];
                $crate::arrow::rows(vec![$(<$type as $crate::arrow::Column>::field($name)),*], arrays, nulls, len)
            }

            fn reader(array: &$crate::arrow::arrow_array::ArrayRef) -> $crate::arrow::Read<Self::Reader> {
                let held: $crate::arrow::arrow_array::StructArray = $crate::arrow::cast(array)?;
                // Of each which is a column: one which is not takes its default
                let fields = ($($crate::arrow::column::<$type>(&held, $name)?,)*);
                Ok($crate::arrow::Struct { fields, nulls: $crate::arrow::arrow_array::Array::nulls(&held).cloned(), held })
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            #[allow(unused_variables)]
            fn get(reader: &Self::Reader, row: usize, tables: &mut $crate::arrow::Reading) -> $crate::arrow::Read<Self> {
                if reader.is_null(row) {
                    return Err($crate::arrow::Fault);
                }
                Ok($of {
                    $($field: match &reader.fields.$index {
                        Some(column) => <$type as $crate::arrow::Column>::get(column, row, tables)?,
                        None if $default => <$of>::default().$field,
                        None => return Err($crate::arrow::Fault),
                    },)*
                })
            }
        }

        impl $crate::arrow::Table for $of {
            const TAG: &'static str = $tag;

            #[allow(unused_variables)]
            fn shared<S: $crate::arrow::Sharing>(sharing: &mut S) -> $crate::arrow::Read<()> {
                $(sharing.class::<$shared>()?;)*
                Ok(())
            }
        }
    };
}

/// A union, as a struct of a field for each of its members, one of which is not null. Each member is given as its
/// place, its name in Rust, its type and the name of its field:
/// `arrow_union!(KindsNumber, false, { 0: Int(i64) = "int"; 1: Str(String) = "str"; })`
#[macro_export]
macro_rules! arrow_union {
    ($of:ident, $shares:literal, { $($index:tt: $member:ident($type:ty) = $name:literal;)* }) => {
        impl $crate::arrow::Column for $of {
            const SHARES: bool = $shares;
            type Builder = $crate::arrow::Rows<($(<$type as $crate::arrow::Column>::Builder,)*)>;
            type Reader = $crate::arrow::Struct<($(Option<<$type as $crate::arrow::Column>::Reader>,)*)>;

            fn data_type() -> $crate::arrow::arrow_schema::DataType {
                $crate::arrow::arrow_schema::DataType::Struct($crate::arrow::arrow_schema::Fields::from(vec![
                    $(<$type as $crate::arrow::Column>::field($name)),*
                ]))
            }

            fn walk(&self, writer: &mut $crate::arrow::Writer) {
                match self {
                    $($of::$member(held) => $crate::arrow::Column::walk(held, writer),)*
                }
            }

            fn append(
                builder: &mut Self::Builder,
                value: &Self,
                writer: &$crate::arrow::Writer,
            ) -> Result<(), $crate::arrow::Error> {
                $(match value {
                    $of::$member(held) => <$type as $crate::arrow::Column>::append(&mut builder.fields.$index, held, writer)?,
                    #[allow(unreachable_patterns)]
                    _ => <$type as $crate::arrow::Column>::append_null(&mut builder.fields.$index),
                })*
                builder.end(true);
                Ok(())
            }

            fn append_null(builder: &mut Self::Builder) {
                $(<$type as $crate::arrow::Column>::append_null(&mut builder.fields.$index);)*
                builder.end(false);
            }

            fn finish(builder: Self::Builder) -> $crate::arrow::arrow_array::ArrayRef {
                let $crate::arrow::Rows { fields, nulls, len } = builder;
                let arrays = vec![$(<$type as $crate::arrow::Column>::finish(fields.$index)),*];
                $crate::arrow::rows(vec![$(<$type as $crate::arrow::Column>::field($name)),*], arrays, nulls, len)
            }

            fn reader(array: &$crate::arrow::arrow_array::ArrayRef) -> $crate::arrow::Read<Self::Reader> {
                let held: $crate::arrow::arrow_array::StructArray = $crate::arrow::cast(array)?;
                let fields = ($($crate::arrow::column::<$type>(&held, $name)?,)*);
                Ok($crate::arrow::Struct { fields, nulls: $crate::arrow::arrow_array::Array::nulls(&held).cloned(), held })
            }

            fn is_null(reader: &Self::Reader, row: usize) -> bool {
                reader.is_null(row)
            }

            fn get(reader: &Self::Reader, row: usize, tables: &mut $crate::arrow::Reading) -> $crate::arrow::Read<Self> {
                if reader.is_null(row) {
                    return Err($crate::arrow::Fault);
                }
                // The one which is not null: and no other is
                let mut read = None;
                $(if let Some(column) = &reader.fields.$index {
                    if !<$type as $crate::arrow::Column>::is_null(column, row) {
                        if read.is_some() {
                            return Err($crate::arrow::Fault);
                        }
                        read = Some($of::$member(<$type as $crate::arrow::Column>::get(column, row, tables)?));
                    }
                })*
                read.ok_or($crate::arrow::Fault)
            }
        }
    };
}
