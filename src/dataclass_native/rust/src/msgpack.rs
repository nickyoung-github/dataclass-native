//! The generated structs as msgpack, as WIRE_FORMAT.md has it: what Python and C++ write, and read. The generated
//! code implements `Wire` for each struct, enum and union.

use crate::{
    Array, Bytes, Date, DateTime, Decimal, Indirect, Mutable, MutableArray, NaiveDateTime, Ordered, SharedMutable,
    TimeDelta, TimeOfDay, Uuid,
};
use std::any::Any;
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::fmt;
use std::sync::{Arc, RwLock};

/// What is read is not msgpack, or not the type being read, as written: or a value cannot be written
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Error(pub String);

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.0)
    }
}

impl std::error::Error for Error {}

/// Why a value was not read: it is not of its type, as written, which what is reading it says of what it is
/// reading. Or what says for itself what is wrong
#[derive(Debug)]
pub enum Fault {
    Mismatch,
    Error(String),
}

pub type Read<T> = Result<T, Fault>;

fn error<T>(message: &str) -> Read<T> {
    Err(Fault::Error(message.to_string()))
}

/// As deeply as what is read or written may be nested
const MAX_DEPTH: usize = 256;
const TIMESTAMP: i8 = -1;
const REFERENCE: i8 = 1;

/// A type which is written as msgpack, and read from it
pub trait Wire: Sized {
    /// Whether a Shared may be reached from it, however deeply: so that it is written as a bundle
    const BUNDLED: bool = false;

    /// What it is said to be, of data which is not one
    fn described() -> String {
        std::any::type_name::<Self>().to_string()
    }

    fn write(&self, writer: &mut Writer) -> Result<(), Error>;

    fn read(reader: &mut Reader<'_>) -> Read<Self>;
}

/// A struct, which may be shared: by the tag which its table has
pub trait Record: Wire + Send + Sync + 'static {
    const TAG: &'static str;
}

/// A value as msgpack
pub fn to_msgpack<T: Wire>(value: &T) -> Result<Vec<u8>, Error> {
    let mut writer = Writer::default();
    value.write(&mut writer)?;
    if !T::BUNDLED {
        return Ok(writer.out);
    }
    let root = std::mem::take(&mut writer.out);
    // Each shared object after what first met it, not within it: so however many are within one another
    let mut index = 0;
    while index < writer.shared.len() {
        let write = writer.shared[index].write.take().expect("a shared object is written once");
        writer.writing = Some(index as u32);
        write(&mut writer)?;
        let (table, row) = (writer.shared[index].table as usize, writer.shared[index].row as usize);
        writer.tables[table].1[row] = std::mem::take(&mut writer.out);
        index += 1;
    }
    if writer.may_loop && crate::looped(writer.shared.len(), &writer.holds) {
        return Err(Error("An object which holds itself cannot be written".to_string()));
    }
    let tables = std::mem::take(&mut writer.tables);
    writer.map(2);
    writer.str("root");
    writer.out.extend(root);
    writer.str("shared");
    writer.array(tables.len());
    for (tag, rows) in tables {
        writer.array(2);
        writer.str(tag);
        writer.array(rows.len());
        rows.iter().for_each(|row| writer.out.extend(row));
    }
    Ok(writer.out)
}

/// The value which msgpack is of
pub fn from_msgpack<T: Wire>(data: &[u8]) -> Result<T, Error> {
    let mut reader = Reader { data, at: 0, depth: 0, tables: Vec::new(), sharing: 0, deep: None };
    let read = if T::BUNDLED {
        reader.bundle().and_then(|root| reader.finish().and_then(|()| reader.shallowly(|reader| reader.at(root, T::read))))
    } else {
        T::read(&mut reader).and_then(|value| reader.finish().map(|()| value))
    };
    read.map_err(|fault| match fault {
        Fault::Mismatch => Error(format!("The data is not a {}, as written", T::described())),
        Fault::Error(message) => Error(message),
    })
}

/// What is written, and the objects it shares
#[derive(Default)]
pub struct Writer {
    out: Vec<u8>,
    /// By tag, in the order first used: the objects, as written
    tables: Vec<(&'static str, Vec<Vec<u8>>)>,
    /// By where a shared object is, which of the shared objects it is
    references: HashMap<usize, u32>,
    /// In the order met
    shared: Vec<Shared>,
    /// Which of them is being written, if one is: and each pair of them of which the first holds the second
    writing: Option<u32>,
    holds: Vec<(u32, u32)>,
    /// Whether any is of a class which is not frozen: as only then may one hold itself
    may_loop: bool,
    depth: usize,
}

type Write = Box<dyn FnOnce(&mut Writer) -> Result<(), Error>>;

/// A shared object, which has its row: and is written once what met it has been
struct Shared {
    table: u32,
    row: u32,
    write: Option<Write>,
}

impl Writer {
    pub fn nil(&mut self) {
        self.out.push(0xc0);
    }

    pub fn bool(&mut self, value: bool) {
        self.out.push(if value { 0xc3 } else { 0xc2 });
    }

    /// In the shortest form which holds it
    pub fn integer(&mut self, value: i128) {
        let out = &mut self.out;
        match value {
            0..=0x7f => out.push(value as u8),
            -32..=-1 => out.push(value as i8 as u8),
            0x80..=0xff => out.extend([0xcc, value as u8]),
            0x100..=0xffff => Self::sized(out, 0xcd, &(value as u16).to_be_bytes()),
            0x1_0000..=0xffff_ffff => Self::sized(out, 0xce, &(value as u32).to_be_bytes()),
            -0x80..=-33 => out.extend([0xd0, value as i8 as u8]),
            -0x8000..=-0x81 => Self::sized(out, 0xd1, &(value as i16).to_be_bytes()),
            -0x8000_0000..=-0x8001 => Self::sized(out, 0xd2, &(value as i32).to_be_bytes()),
            _ if value < 0 => Self::sized(out, 0xd3, &(value as i64).to_be_bytes()),
            _ => Self::sized(out, 0xcf, &(value as u64).to_be_bytes()),
        }
    }

    fn sized(out: &mut Vec<u8>, form: u8, bytes: &[u8]) {
        out.push(form);
        out.extend(bytes);
    }

    /// A length, in the form of the least of three sizes which holds it
    fn length(&mut self, length: usize, forms: [Option<u8>; 3]) {
        match (length, forms) {
            (0..=0xff, [Some(form), ..]) => self.out.extend([form, length as u8]),
            (0..=0xffff, [_, Some(form), _]) => Self::sized(&mut self.out, form, &(length as u16).to_be_bytes()),
            (_, [.., Some(form)]) => Self::sized(&mut self.out, form, &(length as u32).to_be_bytes()),
            _ => unreachable!(),
        }
    }

    pub fn str(&mut self, value: &str) {
        match value.len() {
            length @ 0..=31 => self.out.push(0xa0 | length as u8),
            length => self.length(length, [Some(0xd9), Some(0xda), Some(0xdb)]),
        }
        self.out.extend(value.as_bytes());
    }

    pub fn bin(&mut self, value: &[u8]) {
        self.length(value.len(), [Some(0xc4), Some(0xc5), Some(0xc6)]);
        self.out.extend(value);
    }

    pub fn array(&mut self, length: usize) {
        match length {
            0..=15 => self.out.push(0x90 | length as u8),
            _ => self.length(length, [None, Some(0xdc), Some(0xdd)]),
        }
    }

    pub fn map(&mut self, length: usize) {
        match length {
            0..=15 => self.out.push(0x80 | length as u8),
            _ => self.length(length, [None, Some(0xde), Some(0xdf)]),
        }
    }

    fn extension(&mut self, code: i8, data: &[u8]) {
        match data.len() {
            4 => self.out.push(0xd6),
            8 => self.out.push(0xd7),
            length => self.out.extend([0xc7, length as u8]),
        }
        self.out.push(code as u8);
        self.out.extend(data);
    }

    /// A reference to a shared object, which is written if it has not been
    pub fn share<T: Record>(&mut self, shared: &Arc<T>) -> Result<(), Error> {
        self.refer(T::TAG, Arc::as_ptr(shared) as usize, false, || {
            let shared = Arc::clone(shared);
            Box::new(move |writer| T::write(&shared, writer))
        });
        Ok(())
    }

    /// As share, of one which is not frozen
    pub fn share_mutable<T: Record>(&mut self, shared: &Mutable<T>) -> Result<(), Error> {
        self.refer(T::TAG, shared.address(), true, || {
            let shared = shared.clone();
            Box::new(move |writer| shared.read().write(writer))
        });
        Ok(())
    }

    /// A reference to the object at an address, of the class of a tag: which what write gives writes, itself and not
    /// a reference to it
    fn refer(&mut self, tag: &'static str, address: usize, may_loop: bool, write: impl FnOnce() -> Write) {
        let index = match self.references.get(&address) {
            Some(&index) => index,
            None => {
                let table = match self.tables.iter().position(|(held, _)| *held == tag) {
                    Some(table) => table,
                    None => {
                        self.tables.push((tag, Vec::new()));
                        self.tables.len() - 1
                    }
                };
                // Its row is taken now, and it is written once what met it has been
                let row = self.tables[table].1.len();
                self.tables[table].1.push(Vec::new());
                let index = self.shared.len() as u32;
                self.references.insert(address, index);
                self.shared.push(Shared { table: table as u32, row: row as u32, write: Some(write()) });
                self.may_loop |= may_loop;
                index
            }
        };
        if let Some(writing) = self.writing {
            self.holds.push((writing, index));
        }
        let mut reference = [0; 8];
        reference[..4].copy_from_slice(&self.shared[index as usize].table.to_be_bytes());
        reference[4..].copy_from_slice(&self.shared[index as usize].row.to_be_bytes());
        self.extension(REFERENCE, &reference);
    }

    /// Writes what is within an object which is not frozen: which may hold itself, and so never end
    pub fn nested(&mut self, write: impl FnOnce(&mut Self) -> Result<(), Error>) -> Result<(), Error> {
        if self.depth == MAX_DEPTH {
            return Err(Error("An object which holds itself, or is too deeply nested, cannot be written".to_string()));
        }
        self.depth += 1;
        let written = write(self);
        self.depth -= 1;
        written
    }
}

/// Which kind of msgpack value is next: by which the member of a union is told
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Nil,
    Bool,
    Int,
    Float,
    Str,
    Bin,
    Array,
    Map,
    Timestamp,
    Reference,
    Extension,
}

enum Slot {
    Unread,
    Reading,
    Read(Arc<dyn Any + Send + Sync>),
}

struct Table<'a> {
    tag: &'a str,
    /// Where each row is, and the object read from it
    rows: Vec<(usize, Slot)>,
}

/// What is read, and the objects it shares
pub struct Reader<'a> {
    data: &'a [u8],
    at: usize,
    depth: usize,
    tables: Vec<Table<'a>>,
    /// How many shared objects what is being read is within
    sharing: usize,
    /// A shared object which is within too many others to be read within them: so what is being read is not read
    deep: Option<Deep>,
}

/// How many shared objects one is read within, before it is read first: so that reading is not too deeply nested
const MAX_SHARING: usize = 64;

type Build = for<'r, 'a> fn(&'r mut Reader<'a>, usize, usize) -> Read<()>;

/// A shared object, by its table and row, and what reads it
#[derive(Clone, Copy)]
struct Deep {
    table: usize,
    row: usize,
    build: Build,
}

fn build_frozen<T: Record>(reader: &mut Reader<'_>, table: usize, row: usize) -> Read<()> {
    reader.build(table, row, |value: T| value)
}

fn build_mutable<T: Record>(reader: &mut Reader<'_>, table: usize, row: usize) -> Read<()> {
    reader.build(table, row, RwLock::<T>::new)
}

impl<'a> Reader<'a> {
    fn take(&mut self, count: usize) -> Read<&'a [u8]> {
        let data = self.data;
        match self.at.checked_add(count).and_then(|end| data.get(self.at..end)) {
            Some(taken) => {
                self.at += count;
                Ok(taken)
            }
            None => error("msgpack data is truncated"),
        }
    }

    fn byte(&mut self) -> Read<u8> {
        Ok(self.take(1)?[0])
    }

    fn peek(&self, ahead: usize) -> Read<u8> {
        match self.data.get(self.at + ahead) {
            Some(byte) => Ok(*byte),
            None => error("msgpack data is truncated"),
        }
    }

    fn unsigned(&mut self, bytes: usize) -> Read<u64> {
        Ok(self.take(bytes)?.iter().fold(0, |value, byte| value << 8 | u64::from(*byte)))
    }

    fn finish(&self) -> Read<()> {
        if self.at == self.data.len() {
            Ok(())
        } else {
            error("msgpack data has more than one value")
        }
    }

    /// Reads from somewhere else in the data, then goes on from where it was
    fn at<T>(&mut self, position: usize, read: impl FnOnce(&mut Self) -> Read<T>) -> Read<T> {
        let after = std::mem::replace(&mut self.at, position);
        let value = read(self);
        self.at = after;
        value
    }

    pub fn kind(&self) -> Read<Kind> {
        let extension = |ahead| {
            Ok(match self.peek(ahead)? as i8 {
                TIMESTAMP => Kind::Timestamp,
                REFERENCE => Kind::Reference,
                _ => Kind::Extension,
            })
        };
        match self.peek(0)? {
            0x00..=0x7f | 0xe0..=0xff | 0xcc..=0xd3 => Ok(Kind::Int),
            0x80..=0x8f | 0xde | 0xdf => Ok(Kind::Map),
            0x90..=0x9f | 0xdc | 0xdd => Ok(Kind::Array),
            0xa0..=0xbf | 0xd9..=0xdb => Ok(Kind::Str),
            0xc0 => Ok(Kind::Nil),
            0xc1 => error("msgpack data has the unused byte 0xc1"),
            0xc2 | 0xc3 => Ok(Kind::Bool),
            0xc4..=0xc6 => Ok(Kind::Bin),
            0xca | 0xcb => Ok(Kind::Float),
            0xd4..=0xd8 => extension(1),
            0xc7 => extension(2),
            0xc8 => extension(3),
            0xc9 => extension(5),
        }
    }

    fn expect(&self, kind: Kind) -> Read<()> {
        if self.kind()? == kind {
            Ok(())
        } else {
            Err(Fault::Mismatch)
        }
    }

    /// Whether nil is next, which is then read
    pub fn nil(&mut self) -> Read<bool> {
        let nil = self.kind()? == Kind::Nil;
        self.at += usize::from(nil);
        Ok(nil)
    }

    pub fn bool(&mut self) -> Read<bool> {
        self.expect(Kind::Bool)?;
        Ok(self.byte()? == 0xc3)
    }

    pub fn integer(&mut self) -> Read<i128> {
        self.expect(Kind::Int)?;
        Ok(match self.byte()? {
            byte @ 0x00..=0x7f => i128::from(byte),
            byte @ 0xe0..=0xff => i128::from(byte as i8),
            0xcc => i128::from(self.unsigned(1)?),
            0xcd => i128::from(self.unsigned(2)?),
            0xce => i128::from(self.unsigned(4)?),
            0xcf => i128::from(self.unsigned(8)?),
            0xd0 => i128::from(self.unsigned(1)? as i8),
            0xd1 => i128::from(self.unsigned(2)? as i16),
            0xd2 => i128::from(self.unsigned(4)? as i32),
            _ => i128::from(self.unsigned(8)? as i64),
        })
    }

    /// Of either size
    pub fn float(&mut self) -> Read<f64> {
        self.expect(Kind::Float)?;
        Ok(match self.byte()? {
            0xca => f64::from(f32::from_bits(self.unsigned(4)? as u32)),
            _ => f64::from_bits(self.unsigned(8)?),
        })
    }

    /// A length, of a form which is of one of three sizes
    fn length(&mut self, short: u8, forms: [u8; 3]) -> Read<usize> {
        let form = self.byte()?;
        let bytes = match forms.iter().position(|sized| *sized == form) {
            Some(index) => 1 << index,
            None => return Ok(usize::from(form & short)),
        };
        Ok(self.unsigned(bytes)? as usize)
    }

    pub fn str(&mut self) -> Read<&'a str> {
        self.expect(Kind::Str)?;
        let length = self.length(0x1f, [0xd9, 0xda, 0xdb])?;
        match std::str::from_utf8(self.take(length)?) {
            Ok(text) => Ok(text),
            Err(_) => error("msgpack data has a str which is not UTF-8"),
        }
    }

    pub fn bin(&mut self) -> Read<&'a [u8]> {
        self.expect(Kind::Bin)?;
        let length = self.length(0, [0xc4, 0xc5, 0xc6])?;
        self.take(length)
    }

    pub fn array(&mut self) -> Read<usize> {
        self.expect(Kind::Array)?;
        self.length(0x0f, [0, 0xdc, 0xdd])
    }

    pub fn map(&mut self) -> Read<usize> {
        self.expect(Kind::Map)?;
        self.length(0x0f, [0, 0xde, 0xdf])
    }

    fn extension(&mut self) -> Read<(i8, &'a [u8])> {
        let length = match self.byte()? {
            form @ 0xd4..=0xd8 => 1 << (form - 0xd4),
            form @ 0xc7..=0xc9 => self.unsigned(1 << (form - 0xc7))? as usize,
            _ => return Err(Fault::Mismatch),
        };
        let code = self.byte()? as i8;
        Ok((code, self.take(length)?))
    }

    /// Reads past a value, of whatever kind
    pub fn skip(&mut self) -> Read<()> {
        match self.kind()? {
            Kind::Nil | Kind::Bool => self.at += 1,
            Kind::Int => drop(self.integer()?),
            Kind::Float => drop(self.float()?),
            Kind::Str => drop(self.str()?),
            Kind::Bin => drop(self.bin()?),
            kind @ (Kind::Array | Kind::Map) => {
                let values = if kind == Kind::Map { 2 * self.map()? } else { self.array()? };
                self.nested(|reader| (0..values).try_for_each(|_| reader.skip()))?;
            }
            Kind::Timestamp | Kind::Reference | Kind::Extension => drop(self.extension()?),
        }
        Ok(())
    }

    /// Reads what is within another value: which may be within more than is read
    pub fn nested<T>(&mut self, read: impl FnOnce(&mut Self) -> Read<T>) -> Read<T> {
        if self.depth == MAX_DEPTH {
            return error("msgpack data is too deeply nested");
        }
        self.depth += 1;
        let value = read(self);
        self.depth -= 1;
        value
    }

    /// The key of an entry of a struct's map: or None, of one which is not a str, so not a field's
    pub fn key(&mut self) -> Read<Option<&'a str>> {
        if self.kind()? == Kind::Str {
            self.str().map(Some)
        } else {
            self.skip().map(|()| None)
        }
    }

    /// Reads a field of a struct, which says what is wrong with it if it is not of its type
    pub fn field<T: Wire>(&mut self, of: &str, name: &str, held: &mut Option<T>) -> Read<()> {
        if held.is_some() {
            return Err(Fault::Error(format!("{of}.{name} is written twice")));
        }
        match T::read(self) {
            Ok(value) => {
                *held = Some(value);
                Ok(())
            }
            Err(Fault::Mismatch) => {
                Err(Fault::Error(format!("{of}.{name} cannot be read: it is not of its type, as written")))
            }
            Err(fault) => Err(fault),
        }
    }

    /// A field which was read: or if not, which has no default, so must be
    pub fn required<T>(of: &str, name: &str, held: Option<T>) -> Read<T> {
        held.ok_or_else(|| Fault::Error(format!("{of} cannot be read: no {name}")))
    }

    /// Reads a discriminated union: by what reads the member of a tag
    pub fn tagged<T>(&mut self, read: impl FnOnce(&mut Self, &str) -> Read<T>) -> Read<T> {
        if self.map()? != 2 {
            return Err(Fault::Mismatch);
        }
        // In either order
        let (mut tag, mut value) = (None, None);
        for _ in 0..2 {
            match self.str()? {
                "t" if tag.is_none() => tag = Some(self.str()?),
                "v" if value.is_none() => {
                    value = Some(self.at);
                    self.skip()?;
                }
                _ => return Err(Fault::Mismatch),
            }
        }
        match (tag, value) {
            (Some(tag), Some(value)) => self.at(value, |reader| read(reader, tag)),
            _ => Err(Fault::Mismatch),
        }
    }

    /// Reads the bundle which what shares objects is written as, giving where its root is
    fn bundle(&mut self) -> Read<usize> {
        let (mut root, mut shared) = (None, false);
        for _ in 0..self.map()? {
            match self.key()? {
                Some("root") => {
                    root = Some(self.at);
                    self.skip()?;
                }
                Some("shared") => {
                    shared = true;
                    for _ in 0..self.array()? {
                        if self.array()? != 2 {
                            return Err(Fault::Mismatch);
                        }
                        let tag = self.str()?;
                        let mut rows = Vec::new();
                        for _ in 0..self.array()? {
                            rows.push((self.at, Slot::Unread));
                            self.skip()?;
                        }
                        self.tables.push(Table { tag, rows });
                    }
                }
                _ => self.skip()?,
            }
        }
        root.filter(|_| shared).ok_or(Fault::Mismatch)
    }

    /// The table and row which a reference is to, if there is such a row: and the tag of its table
    fn reference(&self) -> Read<(usize, usize, &'a str)> {
        let (code, data) = Reader { data: self.data, at: self.at, depth: 0, tables: Vec::new(), sharing: 0, deep: None }.extension()?;
        if code != REFERENCE || data.len() != 8 {
            return Err(Fault::Mismatch);
        }
        let index = |bytes: &[u8]| bytes.iter().fold(0, |value, byte| value << 8 | usize::from(*byte));
        let (table, row) = (index(&data[..4]), index(&data[4..]));
        match self.tables.get(table) {
            Some(found) if row < found.rows.len() => Ok((table, row, found.tag)),
            _ => Err(Fault::Mismatch),
        }
    }

    /// The tag of the shared object which a reference is to: by which the member of a union is told
    pub fn referred(&self) -> Read<&'a str> {
        self.reference().map(|(_, _, tag)| tag)
    }

    /// The shared object which a reference is to, which is read if it has not been
    pub fn shared<T: Record>(&mut self) -> Read<Arc<T>> {
        self.object(|value: T| value, build_frozen::<T>)
    }

    /// As shared, of one which is not frozen
    pub fn shared_mutable<T: Record>(&mut self) -> Read<Mutable<T>> {
        self.object(RwLock::<T>::new, build_mutable::<T>).map(Mutable)
    }

    /// What is made of the shared object, of class T, which a reference is to: once, however many refer to it
    fn object<T: Record, O: Any + Send + Sync>(&mut self, make: fn(T) -> O, build: Build) -> Read<Arc<O>> {
        let (table, row, tag) = self.reference()?;
        if tag != T::TAG {
            return Err(Fault::Mismatch);
        }
        self.extension()?;
        if let Slot::Unread = self.tables[table].rows[row].1 {
            if self.sharing == MAX_SHARING {
                // Within too many others to be read within them: it is read first
                self.deep = Some(Deep { table, row, build });
                return Err(Fault::Mismatch);
            }
            self.build(table, row, make)?;
        }
        match &self.tables[table].rows[row].1 {
            Slot::Read(object) => Arc::clone(object).downcast().map_err(|_| Fault::Mismatch),
            // It shares itself, which no object written could
            _ => Err(Fault::Mismatch),
        }
    }

    /// Reads the shared object of a row, if it has not been, leaving the reader where it was
    fn build<T: Record, O: Any + Send + Sync>(&mut self, table: usize, row: usize, make: fn(T) -> O) -> Read<()> {
        let position = match self.tables[table].rows[row] {
            (position, Slot::Unread) => position,
            (_, Slot::Read(_)) => return Ok(()),
            (_, Slot::Reading) => return Err(Fault::Mismatch),
        };
        self.tables[table].rows[row].1 = Slot::Reading;
        // It is nested in nothing
        let depth = std::mem::take(&mut self.depth);
        self.sharing += 1;
        let read = self.at(position, T::read);
        self.sharing -= 1;
        self.depth = depth;
        match read {
            Ok(value) => {
                self.tables[table].rows[row].1 = Slot::Read(Arc::new(make(value)));
                Ok(())
            }
            Err(fault) => {
                // Not read, e.g. as what it shares is to be read first
                self.tables[table].rows[row].1 = Slot::Unread;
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
                // Met again in reading itself: it shares itself, which no object written could
                if first.iter().any(|other| (other.table, other.row) == (deep.table, deep.row)) {
                    return Err(Fault::Mismatch);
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

impl Wire for bool {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.bool(*self);
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.bool()
    }
}

macro_rules! integer {
    ($($int:ty),*) => {$(
        impl Wire for $int {
            fn write(&self, writer: &mut Writer) -> Result<(), Error> {
                writer.integer(i128::from(*self));
                Ok(())
            }

            fn read(reader: &mut Reader<'_>) -> Read<Self> {
                Self::try_from(reader.integer()?).map_err(|_| Fault::Mismatch)
            }
        }
    )*};
}

integer!(i8, i16, i32, i64, u8, u16, u32, u64);

impl Wire for f64 {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        Writer::sized(&mut writer.out, 0xcb, &self.to_be_bytes());
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.float()
    }
}

impl Wire for f32 {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        Writer::sized(&mut writer.out, 0xca, &self.to_be_bytes());
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        Ok(reader.float()? as f32)
    }
}

impl Wire for String {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.str(self);
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.str().map(str::to_string)
    }
}

impl Wire for Bytes {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.bin(&self.0);
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        Ok(Bytes(reader.bin()?.to_vec()))
    }
}

/// As days since 1970-01-01
impl Wire for Date {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        self.0.write(writer)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        Wire::read(reader).map(Date)
    }
}

const DAY: i64 = 86_400_000_000;

/// As microseconds since midnight
impl Wire for TimeOfDay {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        if !(0..DAY).contains(&self.0) {
            return Err(Error("A time which is not within a day cannot be written".to_string()));
        }
        self.0.write(writer)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        Some(i64::read(reader)?).filter(|micros| (0..DAY).contains(micros)).map(TimeOfDay).ok_or(Fault::Mismatch)
    }
}

macro_rules! microseconds {
    ($($of:ident),*) => {$(
        impl Wire for $of {
            fn write(&self, writer: &mut Writer) -> Result<(), Error> {
                self.0.write(writer)
            }

            fn read(reader: &mut Reader<'_>) -> Read<Self> {
                Wire::read(reader).map($of)
            }
        }
    )*};
}

microseconds!(TimeDelta, NaiveDateTime);

/// As msgpack's timestamp: in the shortest of its three forms which holds the instant
impl Wire for DateTime {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        let (seconds, nanoseconds) = (self.0.div_euclid(1_000_000), self.0.rem_euclid(1_000_000) as u64 * 1000);
        if !(0..1 << 34).contains(&seconds) {
            let mut data = [0; 12];
            data[..4].copy_from_slice(&(nanoseconds as u32).to_be_bytes());
            data[4..].copy_from_slice(&seconds.to_be_bytes());
            writer.extension(TIMESTAMP, &data);
        } else if nanoseconds != 0 || seconds >= 1 << 32 {
            writer.extension(TIMESTAMP, &(nanoseconds << 34 | seconds as u64).to_be_bytes());
        } else {
            writer.extension(TIMESTAMP, &(seconds as u32).to_be_bytes());
        }
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.expect(Kind::Timestamp)?;
        let (_, data) = reader.extension()?;
        let number = |bytes: &[u8]| bytes.iter().fold(0u64, |value, byte| value << 8 | u64::from(*byte));
        let (nanoseconds, seconds) = match data.len() {
            4 => (0, number(data) as i64),
            8 => (number(data) >> 34, (number(data) & ((1 << 34) - 1)) as i64),
            12 => (number(&data[..4]), number(&data[4..]) as i64),
            _ => return Err(Fault::Mismatch),
        };
        // A whole number of microseconds, as that is what a datetime holds
        if nanoseconds >= 1_000_000_000 || nanoseconds % 1000 != 0 {
            return Err(Fault::Mismatch);
        }
        seconds
            .checked_mul(1_000_000)
            .and_then(|micros| micros.checked_add(nanoseconds as i64 / 1000))
            .map(DateTime)
            .ok_or(Fault::Mismatch)
    }
}

/// As its 16 bytes
impl Wire for Uuid {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.bin(&self.0);
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        <[u8; 16]>::try_from(reader.bin()?).map(Uuid).map_err(|_| Fault::Mismatch)
    }
}

/// As a string, of its digits
impl<const PLACES: u32> Wire for Decimal<PLACES> {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        if !self.fits() {
            return Err(Error("A Decimal of more than 18 digits cannot be written".to_string()));
        }
        writer.str(&self.to_string());
        Ok(())
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        Self::parse(reader.str()?).ok_or(Fault::Mismatch)
    }
}

impl<T: Wire> Wire for Option<T> {
    const BUNDLED: bool = T::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        match self {
            Some(value) => value.write(writer),
            None => {
                writer.nil();
                Ok(())
            }
        }
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        if reader.nil()? {
            Ok(None)
        } else {
            T::read(reader).map(Some)
        }
    }
}

impl<T: Wire> Wire for Vec<T> {
    const BUNDLED: bool = T::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.array(self.len());
        self.iter().try_for_each(|item| item.write(writer))
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        (0..reader.array()?).map(|_| T::read(reader)).collect()
    }
}

/// In ascending order: and read whatever their order
impl<T: Wire + Ord> Wire for BTreeSet<T> {
    const BUNDLED: bool = T::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.array(self.len());
        self.iter().try_for_each(|item| item.write(writer))
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        (0..reader.array()?).map(|_| T::read(reader)).collect()
    }
}

/// In ascending order of key: and read whatever their order
impl<K: Wire + Ord, V: Wire> Wire for BTreeMap<K, V> {
    const BUNDLED: bool = K::BUNDLED || V::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.map(self.len());
        self.iter().try_for_each(|(key, value)| key.write(writer).and_then(|()| value.write(writer)))
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        let mut read = BTreeMap::new();
        for _ in 0..reader.map()? {
            if read.insert(K::read(reader)?, V::read(reader)?).is_some() {
                return error("msgpack data has a map with a key twice");
            }
        }
        Ok(read)
    }
}

macro_rules! ordered {
    ($($float:ty),*) => {$(
        impl Wire for Ordered<$float> {
            fn write(&self, writer: &mut Writer) -> Result<(), Error> {
                self.0.write(writer)
            }

            fn read(reader: &mut Reader<'_>) -> Read<Self> {
                Wire::read(reader).map(Ordered)
            }
        }
    )*};
}

ordered!(f64, f32);

macro_rules! tuple {
    ($count:literal: $($name:ident $index:tt),+) => {
        impl<$($name: Wire),+> Wire for ($($name,)+) {
            const BUNDLED: bool = $($name::BUNDLED)||+;

            fn write(&self, writer: &mut Writer) -> Result<(), Error> {
                writer.array($count);
                $(self.$index.write(writer)?;)+
                Ok(())
            }

            fn read(reader: &mut Reader<'_>) -> Read<Self> {
                if reader.array()? != $count {
                    return Err(Fault::Mismatch);
                }
                Ok(($($name::read(reader)?,)+))
            }
        }
    };
}

tuple!(1: A 0);
tuple!(2: A 0, B 1);
tuple!(3: A 0, B 1, C 2);
tuple!(4: A 0, B 1, C 2, D 3);
tuple!(5: A 0, B 1, C 2, D 3, E 4);
tuple!(6: A 0, B 1, C 2, D 3, E 4, F 5);
tuple!(7: A 0, B 1, C 2, D 3, E 4, F 5, G 6);
tuple!(8: A 0, B 1, C 2, D 3, E 4, F 5, G 6, H 7);

/// What an array may be of: its numbers are written as a tuple of them is, which is binary if they are bytes
pub trait Element: Wire + Copy {
    fn write_all(numbers: &[Self], writer: &mut Writer) -> Result<(), Error> {
        writer.array(numbers.len());
        numbers.iter().try_for_each(|number| number.write(writer))
    }

    fn read_all(reader: &mut Reader<'_>) -> Read<Vec<Self>> {
        Wire::read(reader)
    }
}

impl Element for u8 {
    fn write_all(numbers: &[Self], writer: &mut Writer) -> Result<(), Error> {
        writer.bin(numbers);
        Ok(())
    }

    fn read_all(reader: &mut Reader<'_>) -> Read<Vec<Self>> {
        reader.bin().map(<[u8]>::to_vec)
    }
}

macro_rules! element {
    ($($number:ty),*) => {$(impl Element for $number {})*};
}

element!(i8, i16, i32, i64, u16, u32, u64, f32, f64);

/// The numbers of an array, after its shape if it is of more than one dimension
fn write_array<T: Element, const N: usize>(
    shape: &[usize; N],
    numbers: &[T],
    writer: &mut Writer,
) -> Result<(), Error> {
    if N > 1 {
        writer.array(2);
        writer.array(N);
        shape.iter().for_each(|size| writer.integer(*size as i128));
    }
    T::write_all(numbers, writer)
}

fn read_array<T: Element, const N: usize>(reader: &mut Reader<'_>) -> Read<([usize; N], Vec<T>)> {
    if N == 1 {
        let numbers = T::read_all(reader)?;
        return Ok(([numbers.len(); N], numbers));
    }
    if reader.array()? != 2 {
        return Err(Fault::Mismatch);
    }
    let shape: Vec<usize> = Vec::<u64>::read(reader)?.into_iter().map(|size| size as usize).collect();
    Ok((<[usize; N]>::try_from(shape).map_err(|_| Fault::Mismatch)?, T::read_all(reader)?))
}

impl<T: Element, const N: usize> Wire for Array<T, N> {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        write_array(self.shape(), self.as_slice(), writer)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        let (shape, numbers) = read_array(reader)?;
        Array::new(numbers, shape).ok_or(Fault::Mismatch)
    }
}

impl<T: Element, const N: usize> Wire for MutableArray<T, N> {
    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        write_array(self.shape(), &self.read(), writer)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        let (shape, numbers) = read_array(reader)?;
        MutableArray::new(numbers, shape).ok_or(Fault::Mismatch)
    }
}

/// As its T
impl<T: Wire> Wire for Indirect<T> {
    const BUNDLED: bool = T::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        match self.get() {
            Some(value) => value.write(writer),
            None => Err(Error("An empty Indirect cannot be written".to_string())),
        }
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        T::read(reader).map(Indirect::new)
    }
}

/// A reference to it, which is written once however many share it
impl<T: Record> Wire for Arc<T> {
    const BUNDLED: bool = true;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.share(self)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.shared()
    }
}

/// One which is not frozen, likewise
impl<T: Record> Wire for SharedMutable<T> {
    const BUNDLED: bool = true;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.share_mutable(self)
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        reader.shared_mutable().map(SharedMutable::from)
    }
}

/// As its T: which may hold itself, so is not written if it is within too much
impl<T: Wire> Wire for Mutable<T> {
    const BUNDLED: bool = T::BUNDLED;

    fn write(&self, writer: &mut Writer) -> Result<(), Error> {
        writer.nested(|writer| self.read().write(writer))
    }

    fn read(reader: &mut Reader<'_>) -> Read<Self> {
        T::read(reader).map(Mutable::new)
    }
}
