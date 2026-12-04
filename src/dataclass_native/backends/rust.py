"""
Generates Rust from a Schema: a file per schema module, in directories as its packages are, each of which has a mod.rs
naming what is in it. So `mod pkg;` in a crate, where the output directory is its src, is the whole of a package.

- pkg/sub/mod.py -> pkg/sub/mod.rs, the module pkg::sub::mod_ (a name which is a keyword of Rust has _ after it)
- A @native class is a struct, and an Enum an enum, of the same names: as are their fields and members
- A union is an enum of its own, named for the class and field it is of: Order.price is OrderPrice
- The generated code uses the crate dataclass_native, which `dataclass-native rust-dir` prints the directory of
"""

import datetime as dt
import json
import math
from typing import Any

from .. import schema as s
from .._arrow import _member_names
from .._wire import _reaches
from ..introspect import _tag
from ..schema import SchemaError
from .cpp import in_arrow, in_json, shared_structs

RUNTIME = "dataclass_native"

# Which may not be raw identifiers either, so all are given _
KEYWORDS = frozenset(
    [
        "as",
        "async",
        "await",
        "break",
        "const",
        "continue",
        "crate",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "fn",
        "for",
        "gen",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "match",
        "mod",
        "move",
        "mut",
        "pub",
        "ref",
        "return",
        "self",
        "Self",
        "static",
        "struct",
        "super",
        "trait",
        "true",
        "type",
        "unsafe",
        "use",
        "where",
        "while",
        "abstract",
        "become",
        "box",
        "do",
        "final",
        "macro",
        "override",
        "priv",
        "try",
        "typeof",
        "unsized",
        "virtual",
        "yield",
        "union",
    ]
)

_EPOCH = dt.datetime(1970, 1, 1, tzinfo=dt.UTC)
_EPOCH_DATE = dt.date(1970, 1, 1)
_MICROSECOND = dt.timedelta(microseconds=1)


def identifier(name: str) -> str:
    return f"{name}_" if name in KEYWORDS else name


WIRE = f"{RUNTIME}::msgpack"
_WRITE = f"    fn write(&self, writer: &mut {WIRE}::Writer) -> Result<(), {WIRE}::Error> {{\n"
_READ = f"    fn read(reader: &mut {WIRE}::Reader<'_>) -> {WIRE}::Read<Self> {{\n"
# Of a union's member, by how it is written: what tells it, of what is next to be read
_KINDS = {
    "bool": "Bool",
    "int": "Int",
    "float": "Float",
    "str": "Str",
    "bin": "Bin",
    "timestamp": "Timestamp",
    "map": "Map",
    "array": "Array",
    "ref": "Reference",
}


def _bool(value: bool) -> str:
    return "true" if value else "false"


def _described(name: str) -> str:
    """What data which is not one is said not to be: as Python names it"""
    return (
        "    fn described() -> String {\n"
        f"        {_string(name)}.to_string()\n"
        "    }\n\n"
    )


JSON = f"{RUNTIME}::json"
_SER = f"    fn ser<S: {JSON}::serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {{\n"
_DE = f"    fn de<'de, D: {JSON}::serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {{\n"
_DE_ERROR = f"{JSON}::serde::de::Error"
_VALUE = f"{JSON}::serde::de::value"


def _json(name: str, items: str) -> str:
    """What is of serde, and so of JSON: which is there only if the crate has its feature json"""
    body = "".join(f"    {line}\n" if line else "\n" for line in items.splitlines())
    return (
        f"{RUNTIME}::json! {{\n{body}\n    {RUNTIME}::serde_by_form!([] {name});\n}}\n"
    )


def _expecting(what: str) -> str:
    return (
        "            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {\n"
        f"                formatter.write_str({_string(what)})\n"
        "            }\n\n"
    )


def _json_enum(enum: s.Enum, name: str) -> str:
    """How an enum is written as JSON, and read: as each member's value, or its name, which the schema tells"""
    members = [(identifier(m.name), m) for m in enum.members]
    written = "".join(
        f"            Self::{member} => serializer.serialize_str({_string(m.text)}),\n"
        if m.quoted
        else f"            Self::{member} => serializer.serialize_i64({m.text}),\n"
        for member, m in members
    )
    # One which is written as a number is read from its text only as a key, which is always a string
    by_text = "".join(
        f"            {_string(m.text)}{'' if m.quoted else ' if self.0'} => Ok({name}::{member}),\n"
        for member, m in members
    )
    by_value = "".join(
        f"            {m.text} => Ok({name}::{member}),\n"
        for member, m in members
        if not m.quoted
    )
    unexpected = f"{JSON}::serde::de::Unexpected"
    numbered = (
        (
            f"\n    fn visit_i64<E: {_DE_ERROR}>(self, value: i64) -> Result<{name}, E> {{\n"
            "        match value {\n"
            f"{by_value}"
            f"            _ => Err(E::invalid_value({unexpected}::Signed(value), &self)),\n"
            "        }\n"
            "    }\n\n"
            f"    fn visit_u64<E: {_DE_ERROR}>(self, value: u64) -> Result<{name}, E> {{\n"
            "        match i64::try_from(value) {\n"
            f"            Ok(value) => {JSON}::serde::de::Visitor::visit_i64(self, value),\n"
            f"            Err(_) => Err(E::invalid_value({unexpected}::Unsigned(value), &self)),\n"
            "        }\n"
            "    }\n"
        )
        if by_value
        else ""
    )
    return _json(
        name,
        f"impl {JSON}::Form for {name} {{\n"
        f"{_SER}"
        f"        match self {{\n{written}        }}\n"
        "    }\n\n"
        f"{_DE}"
        f"        deserializer.deserialize_any({name}Member(false))\n"
        "    }\n\n"
        f"    fn de_key<'de, D: {JSON}::serde::Deserializer<'de>>(deserializer: D) -> Result<Self, D::Error> {{\n"
        f"        deserializer.deserialize_any({name}Member(true))\n"
        "    }\n"
        "}\n\n"
        "/// Reads a member: as a key, if it is one\n"
        f"struct {name}Member(bool);\n\n"
        f"impl {JSON}::serde::de::Visitor<'_> for {name}Member {{\n"
        f"    type Value = {name};\n\n"
        "    fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {\n"
        f"        formatter.write_str({_string('a ' + enum.name)})\n"
        "    }\n\n"
        f"    fn visit_str<E: {_DE_ERROR}>(self, text: &str) -> Result<{name}, E> {{\n"
        "        match text {\n"
        f"{by_text}"
        f"            _ => Err(E::invalid_value({unexpected}::Str(text), &self)),\n"
        "        }\n"
        "    }\n"
        f"{numbered}"
        "}\n",
    )


def _json_struct(struct: s.Struct, name: str) -> str:
    """How a struct is written as JSON, and read: as an object of its fields"""
    keys = [_string(f.name) for f in struct.fields]
    written = "".join(
        f"        map.serialize_entry({key}, &{JSON}::Ser(&self.{identifier(f.name)}))?;\n"
        for key, f in zip(keys, struct.fields, strict=True)
    )
    held = "".join(
        f"                let mut field{index} = None;\n" for index in range(len(keys))
    )
    taken = "".join(
        f"                        Some({index}) => {JSON}::field(&mut map, {key}, &mut field{index})?,\n"
        for index, key in enumerate(keys)
    )
    made = "".join(
        f"                    {identifier(f.name)}: match field{index} {{\n"
        "                        Some(read) => read,\n"
        f"                        None => {name}::default().{identifier(f.name)},\n"
        "                    },\n"
        if f.has_default
        else f"                    {identifier(f.name)}: {JSON}::required({key}, field{index})?,\n"
        for index, (key, f) in enumerate(zip(keys, struct.fields, strict=True))
    )
    return _json(
        name,
        f"impl {JSON}::Form for {name} {{\n"
        f"{_SER}"
        f"        use {JSON}::serde::ser::SerializeMap;\n"
        f"        let mut map = serializer.serialize_map(Some({len(keys)}))?;\n"
        f"{written}"
        "        map.end()\n"
        "    }\n\n"
        f"{_DE}"
        "        struct Fields;\n\n"
        f"        impl<'de> {JSON}::serde::de::Visitor<'de> for Fields {{\n"
        f"            type Value = {name};\n\n"
        f"{_expecting('a ' + struct.name)}"
        f"            fn visit_map<A: {JSON}::serde::de::MapAccess<'de>>(self, mut map: A) -> Result<{name}, A::Error> {{\n"
        f"{held}"
        f"                while let Some(key) = map.next_key_seed({JSON}::Named(&[{', '.join(keys)}]))? {{\n"
        "                    match key {\n"
        f"{taken}"
        f"                        _ => {JSON}::ignored(&mut map)?,\n"
        "                    }\n"
        "                }\n"
        f"                Ok({name} {{\n{made}                }})\n"
        "            }\n"
        "        }\n\n"
        "        deserializer.deserialize_map(Fields)\n"
        "    }\n"
        "}\n",
    )


def _json_union(
    t: s.Union, members: tuple[s.Type, ...], name: str, variants: list[str]
) -> str:
    """How a union is written as JSON, and read: as its member, which is told by its tag, or by the kind of value
    and the form of string it is written as"""
    written = "".join(
        f"            Self::{variant}(value) => {JSON}::Form::ser(value, serializer),\n"
        for variant in variants
    )
    if t.discriminated:
        tags = [_string(_member_tag(member)) for member in members]
        tagged = "".join(
            f"            Self::{variant}(_) => {tag},\n"
            for variant, tag in zip(variants, tags, strict=True)
        )
        by_tag = "".join(
            f"            {tag} => Ok(Self::{variant}({JSON}::Form::de(deserializer)?)),\n"
            for variant, tag in zip(variants, tags, strict=True)
        )
        return _json(
            name,
            f"impl {JSON}::Tagged for {name} {{\n"
            "    fn tag(&self) -> &'static str {\n"
            f"        match self {{\n{tagged}        }}\n"
            "    }\n\n"
            f"    fn value<S: {JSON}::serde::Serializer>(&self, serializer: S) -> Result<S::Ok, S::Error> {{\n"
            f"        match self {{\n{written}        }}\n"
            "    }\n\n"
            f"    fn member<'de, D: {JSON}::serde::Deserializer<'de>>(tag: &str, deserializer: D) -> Result<Self, D::Error> {{\n"
            "        match tag {\n"
            f"{by_tag}"
            f'            _ => Err({_DE_ERROR}::custom("not the tag of a member of the union")),\n'
            "        }\n"
            "    }\n"
            "}\n\n"
            f"impl {JSON}::Form for {name} {{\n"
            f"{_SER}"
            f"        {JSON}::ser_tagged(self, serializer)\n"
            "    }\n\n"
            f"{_DE}"
            f"        {JSON}::de_tagged(deserializer)\n"
            "    }\n"
            "}\n",
        )

    kinds = [s.json_kinds(member) for member in members]

    def of(kind: str) -> str | None:
        return next(
            (v for v, k in zip(variants, kinds, strict=True) if kind in k), None
        )

    def given(method: str, typ: str, source: str, variant: str | None) -> str:
        """What is read of a value of a kind, as the member which is written as it"""
        if variant is None:
            return ""
        return (
            f"            fn {method}<E: {_DE_ERROR}>(self, value: {typ}) -> Result<{name}, E> {{\n"
            f"                Ok({name}::{variant}({JSON}::Form::de({_VALUE}::{source}::<E>::new(value))?))\n"
            "            }\n\n"
        )

    # A whole number is of the int, if there is one: else of the float, which may be written as one by another
    whole = of("int") or of("float")
    # Each which is a string of a form of its own, then the one which may be any string: then a float, which is
    # one if it is not finite
    texts = [
        v
        for v, k in zip(variants, kinds, strict=True)
        if any(kind.startswith("str:") for kind in k)
    ]
    texts += [v for v in (of("str") or of("float"),) if v]
    by_text = "".join(
        f"                if let Ok(value) = {JSON}::Form::de({_VALUE}::StrDeserializer::<{_VALUE}::Error>::new(text)) {{\n"
        f"                    return Ok({name}::{variant}(value));\n"
        "                }\n"
        for variant in texts
    )
    text = (
        (
            f"            fn visit_str<E: {_DE_ERROR}>(self, text: &str) -> Result<{name}, E> {{\n"
            f"{by_text}"
            f"                Err(E::invalid_value({JSON}::serde::de::Unexpected::Str(text), &self))\n"
            "            }\n\n"
        )
        if texts
        else ""
    )

    def held(method: str, access: str, source: str, variant: str | None) -> str:
        if variant is None:
            return ""
        return (
            f"            fn {method}<A: {JSON}::serde::de::{access}<'de>>(self, held: A) -> Result<{name}, A::Error> {{\n"
            f"                Ok({name}::{variant}({JSON}::Form::de({_VALUE}::{source}::new(held))?))\n"
            "            }\n\n"
        )

    return _json(
        name,
        f"impl {JSON}::Form for {name} {{\n"
        f"{_SER}"
        f"        match self {{\n{written}        }}\n"
        "    }\n\n"
        f"{_DE}"
        "        struct Member;\n\n"
        f"        impl<'de> {JSON}::serde::de::Visitor<'de> for Member {{\n"
        f"            type Value = {name};\n\n"
        f"{_expecting('a member of the union')}"
        f"{given('visit_bool', 'bool', 'BoolDeserializer', of('bool'))}"
        f"{given('visit_i64', 'i64', 'I64Deserializer', whole)}"
        f"{given('visit_u64', 'u64', 'U64Deserializer', whole)}"
        f"{given('visit_f64', 'f64', 'F64Deserializer', of('float'))}"
        f"{text}"
        f"{held('visit_seq', 'SeqAccess', 'SeqAccessDeserializer', of('array'))}"
        f"{held('visit_map', 'MapAccess', 'MapAccessDeserializer', of('object'))}"
        "        }\n\n"
        "        deserializer.deserialize_any(Member)\n"
        "    }\n"
        "}\n",
    )


def _member_tag(member: s.Type) -> str:
    """The tag of a union's member: that of what it is, if it is held out of line"""
    return _tag(member.target if isinstance(member, s.Indirect) else member) or ""


def _wire_union(
    t: s.Union, members: tuple[s.Type, ...], name: str, variants: list[str]
) -> str:
    """How a union is written as msgpack, and read: as its member, which is told by its tag or by its kind"""
    read = f"{WIRE}::Wire::read(reader)?"
    mismatch = f"Err({WIRE}::Fault::Mismatch)"
    if t.discriminated:
        written = "".join(
            f"            Self::{variant}(value) => {{\n"
            "                writer.map(2);\n"
            '                writer.str("t");\n'
            f"                writer.str({_string(_member_tag(member))});\n"
            '                writer.str("v");\n'
            f"                {WIRE}::Wire::write(value, writer)\n"
            "            }\n"
            for variant, member in zip(variants, members, strict=True)
        )
        by_tag = "".join(
            f"            {_string(_member_tag(member))} => Ok(Self::{variant}({read})),\n"
            for variant, member in zip(variants, members, strict=True)
        )
        reading = (
            "        reader.tagged(|reader, tag| match tag {\n"
            f"{by_tag}"
            f"            _ => {mismatch},\n"
            "        })\n"
        )
    else:
        written = "".join(
            f"            Self::{variant}(value) => {WIRE}::Wire::write(value, writer),\n"
            for variant in variants
        )
        # No two are written as the same kind of value, but those which are shared: which are told by their tags
        by_kind = "".join(
            f"            {WIRE}::Kind::{_KINDS[s.wire_kind(member)[0]]} => Ok(Self::{variant}({read})),\n"
            for variant, member in zip(variants, members, strict=True)
            if not isinstance(member, s.Shared)
        )
        by_tag = "".join(
            f"                {_string(_member_tag(member))} => Ok(Self::{variant}({read})),\n"
            for variant, member in zip(variants, members, strict=True)
            if isinstance(member, s.Shared)
        )
        if by_tag:
            by_kind += (
                f"            {WIRE}::Kind::Reference => match reader.referred()? {{\n"
                f"{by_tag}"
                f"                _ => {mismatch},\n"
                "            },\n"
            )
        reading = (
            "        match reader.kind()? {\n"
            f"{by_kind}"
            f"            _ => {mismatch},\n"
            "        }\n"
        )
    return (
        f"impl {WIRE}::Wire for {name} {{\n"
        f"    const BUNDLED: bool = {_bool(_reaches(t, set()))};\n\n"
        f"{_WRITE}"
        f"        match self {{\n{written}        }}\n"
        "    }\n\n"
        f"{_READ}{reading}"
        "    }\n"
        "}\n"
    )


def generate(schema: s.Schema) -> dict[str, str]:
    """The source of each module of the schema, and of each package they are in: by path from the output directory"""
    modules = set(schema.modules)
    packages = {
        ".".join(parts[:depth])
        for parts in (name.split(".") for name in modules)
        for depth in range(1, len(parts))
    }
    files = {}
    for name in sorted(modules | packages):
        within = sorted(
            {
                m.split(".")[name.count(".") + 1]
                for m in modules | packages
                if m.startswith(f"{name}.")
            }
        )
        body = (
            _ModuleGenerator(schema, schema.modules[name]).generate()
            if name in modules
            else ""
        )
        declared = "".join(f"pub mod {identifier(child)};\n" for child in within)
        path = name.split(".")
        # What has modules within it is their directory's mod.rs
        file = "/".join([*path, "mod.rs"] if within else [*path[:-1], f"{path[-1]}.rs"])
        header = f"// Generated by dataclass-native from {name}: do not edit\n"
        files[file] = header + "\n".join(part for part in (declared, body) if part)
    return files


class _ModuleGenerator:
    def __init__(self, schema: s.Schema, module: s.Module):
        self.__schema = schema
        self.__module = module
        # The enums which unions are, in the order met: by name, their source
        self.__unions: dict[str, str] = {}
        self.unions: dict[str, tuple[list[str], tuple[s.Type, ...]]] = {}
        # Whether the struct whose fields are being typed may be held in Arrow
        self.__arrow = False
        """Of each, what its members are named and what they are: once generate() has been called"""

    def generate(self) -> str:
        items = [self.__enum(enum) for enum in self.__module.enums]
        for struct in self.__module.structs:
            before = len(self.__unions)
            made = self.__struct(struct)
            # Those of its fields, before it
            items += list(self.__unions.values())[before:]
            items.append(made)
        return "\n".join(items)

    def __enum(self, enum: s.Enum) -> str:
        low, high = (
            min(m.value for m in enum.members),
            max(m.value for m in enum.members),
        )
        repr_ = next(
            f"i{bits}"
            for bits in (8, 16, 32, 64)
            if -(2 ** (bits - 1)) <= low and high < 2 ** (bits - 1)
        )
        members = "".join(
            f"{'    #[default]\n' if index == 0 else ''}    {identifier(m.name)} = {m.value},\n"
            for index, m in enumerate(enum.members)
        )
        name = identifier(enum.name)
        names = [(identifier(m.name), _string(m.name)) for m in enum.members]
        written = "".join(f"            Self::{m} => {text},\n" for m, text in names)
        read = "".join(f"            {text} => Ok(Self::{m}),\n" for m, text in names)
        return (
            "#[allow(non_camel_case_types, clippy::upper_case_acronyms)]\n"
            "#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash, Default)]\n"
            f"#[repr({repr_})]\n"
            f"pub enum {name} {{\n{members}}}\n\n"
            "/// By the name of its member\n"
            f"impl {WIRE}::Wire for {name} {{\n"
            f"{_described(enum.name)}"
            f"{_WRITE}"
            f"        writer.str(match self {{\n{written}        }});\n"
            "        Ok(())\n"
            "    }\n\n"
            f"{_READ}"
            f"        match reader.str()? {{\n{read}"
            f"            _ => Err({WIRE}::Fault::Mismatch),\n"
            "        }\n"
            "    }\n"
            "}\n\n"
            + _json_enum(enum, name)
            + "\n"
            + f"{RUNTIME}::arrow_enum!({name} {{ "
            + ", ".join(f"{member} = {text}" for member, text in names)
            + " });\n"
        )

    def __struct(self, struct: s.Struct) -> str:
        name = identifier(struct.name)
        # Not if it, or a struct it may share, holds itself: nor then are the unions of its fields
        self.__arrow = in_arrow(self.__schema, struct)
        fields, defaults, columns = [], [], []
        for index, f in enumerate(struct.fields):
            where = f"{struct.name}.{f.name}"
            typ = self.type(f.type, _pascal(struct.name) + _pascal(f.name))
            fields.append(f"    pub {identifier(f.name)}: {typ},\n")
            columns.append(
                f"    {index}: {identifier(f.name)}: {typ} = {_string(f.name)}, {_bool(f.has_default)};\n"
            )
            value = (
                self.value(
                    f.type, f.default, where, _pascal(struct.name) + _pascal(f.name)
                )
                if f.has_default
                else "Default::default()"
            )
            defaults.append(f"            {identifier(f.name)}: {value},\n")
        of = _string(struct.name)
        written, held, taken, made = [], [], [], []
        for index, f in enumerate(struct.fields):
            field, key = identifier(f.name), _string(f.name)
            written.append(
                f"        writer.str({key});\n"
                f"        {WIRE}::Wire::write(&self.{field}, writer)?;\n"
            )
            held.append(f"            let mut field{index} = None;\n")
            taken.append(
                f"                    Some({key}) => reader.field({of}, {key}, &mut field{index})?,\n"
            )
            made.append(
                f"                {field}: match field{index} {{\n"
                "                    Some(read) => read,\n"
                f"                    None => Self::default().{field},\n"
                "                },\n"
                if f.has_default
                else f"                {field}: {WIRE}::Reader::required({of}, {key}, field{index})?,\n"
            )
        record = (
            f"\nimpl {WIRE}::Record for {name} {{\n"
            f"    const TAG: &'static str = {_string(struct.tag)};\n"
            "}\n"
        )
        return (
            "#[derive(Debug, Clone, PartialEq)]\n"
            f"pub struct {name} {{\n{''.join(fields)}}}\n\n"
            "/// With the defaults of its class: and of a field which has none, that of its type\n"
            f"impl Default for {name} {{\n"
            "    fn default() -> Self {\n"
            f"        Self {{\n{''.join(defaults)}        }}\n"
            "    }\n"
            "}\n\n"
            "/// A map of its fields, by name: read in any order, one which is not written taking its default\n"
            f"impl {WIRE}::Wire for {name} {{\n"
            f"    const BUNDLED: bool = {_bool(_reaches(struct.ref, set()))};\n\n"
            f"{_described(struct.name)}"
            f"{_WRITE}"
            f"        writer.map({len(struct.fields)});\n{''.join(written)}"
            "        Ok(())\n"
            "    }\n\n"
            f"{_READ}"
            "        reader.nested(|reader| {\n"
            f"{''.join(held)}"
            "            for _ in 0..reader.map()? {\n"
            "                match reader.key()? {\n"
            f"{''.join(taken)}"
            "                    _ => reader.skip()?,\n"
            "                }\n"
            "            }\n"
            f"            Ok(Self {{\n{''.join(made)}            }})\n"
            "        })\n"
            "    }\n"
            "}\n"
            f"{record}"
            # Not if a union it may hold has members which cannot be told apart in it
            + (
                "\n" + _json_struct(struct, name)
                if in_json(self.__schema, struct.ref)
                else ""
            )
            + (self.__arrow_struct(struct, name, columns) if self.__arrow else "")
        )

    def __arrow_struct(self, struct: s.Struct, name: str, columns: list[str]) -> str:
        """How a struct is held in Arrow: as the crate's macro makes of its fields, and of the classes it may share"""
        shared = shared_structs(self.__schema, struct.ref, [], set())
        return (
            f"\n{RUNTIME}::arrow_struct!(\n"
            f"    {name}, {_string(struct.tag)}, {_bool(_reaches(struct.ref, set()))}, "
            f"[{', '.join(self.__path(ref.module, ref.name) for ref in shared)}], {{\n"
            f"{''.join(columns)}"
            "}\n);\n"
        )

    def __path(self, module: str, name: str) -> str:
        """A type of the schema, from this module: by way of what the two modules are both within"""
        if module == self.__module.name:
            return identifier(name)
        here, there = self.__module.name.split("."), module.split(".")
        common = 0
        while common < min(len(here), len(there)) and here[common] == there[common]:
            common += 1
        up = ["super"] * (len(here) - common)
        return "::".join([*up, *map(identifier, there[common:]), identifier(name)])

    def type(self, t: s.Type, union: str) -> str:
        """The Rust type of t: union is what a union within it is named, for the class and field it is of"""
        match t:
            case s.Bool():
                return "bool"
            case s.Int(bits, signed):
                return f"{'i' if signed else 'u'}{bits}"
            case s.Float(bits):
                return f"f{bits}"
            case s.Str():
                return "String"
            case s.Bytes() | s.Sequence(s.Int(bits=8, signed=False)):
                return f"{RUNTIME}::Bytes"
            case s.Date() | s.DateTime() | s.NaiveDateTime() | s.TimeDelta() | s.Uuid():
                return f"{RUNTIME}::{type(t).__name__}"
            case s.Time():
                return f"{RUNTIME}::TimeOfDay"
            case s.Decimal(places):
                return f"{RUNTIME}::Decimal<{places}>"
            case s.StructRef(module, name, mutable=True):
                return f"{RUNTIME}::Mutable<{self.__path(module, name)}>"
            case s.EnumRef(module, name) | s.StructRef(module, name):
                return self.__path(module, name)
            case s.Optional(inner):
                return f"Option<{self.type(inner, union)}>"
            case s.Sequence(element):
                return f"Vec<{self.type(element, union)}>"
            case s.Array(element, dimensions, writeable):
                more = f", {dimensions}" if dimensions > 1 else ""
                name = "MutableArray" if writeable else "Array"
                return f"{RUNTIME}::{name}<{self.type(element, union)}{more}>"
            case s.Tuple(elements):
                types = [self.type(e, f"{union}{i}") for i, e in enumerate(elements)]
                return _tuple(types)
            case s.Set(element):
                return f"std::collections::BTreeSet<{self.__key(element, union)}>"
            case s.Map(key, value):
                return f"std::collections::BTreeMap<{self.__key(key, union)}, {self.type(value, union)}>"
            case s.Shared(s.StructRef(module, name, mutable=True)):
                return f"{RUNTIME}::SharedMutable<{self.__path(module, name)}>"
            case s.Shared(target):
                return f"{RUNTIME}::Shared<{self.type(target, union)}>"
            case s.Indirect(target):
                return f"{RUNTIME}::Indirect<{self.type(target, union)}>"
            case s.Union(members):
                return self.__union(t, members, union)

    def __key(self, t: s.Type, union: str) -> str:
        """The type of an element of a set, or of a key: a float is one which has an order"""
        typ = self.type(t, union)
        return f"{RUNTIME}::Ordered<{typ}>" if isinstance(t, s.Float) else typ

    def __union(self, t: s.Union, members: tuple[s.Type, ...], name: str) -> str:
        """The name of the enum which a union is, which is made if it has not been"""
        if name not in self.__unions:
            # Before its members are, as one may be a union within it
            self.__unions[name] = ""
            variants = _variants(members)
            self.unions[name] = variants, members
            body = "".join(
                f"    {variant}({self.type(member, name + variant)}),\n"
                for variant, member in zip(variants, members, strict=True)
            )
            kind = "A discriminated union" if t.discriminated else "A union"
            self.__unions[name] = (
                f"/// {kind}: of one of its members\n"
                "#[derive(Debug, Clone, PartialEq)]\n"
                f"pub enum {name} {{\n{body}}}\n\n"
                "/// Of the first of its members, as it is in C++\n"
                f"impl Default for {name} {{\n"
                "    fn default() -> Self {\n"
                f"        Self::{variants[0]}(Default::default())\n"
                "    }\n"
                "}\n\n"
                + _wire_union(t, members, name, variants)
                + (
                    "\n" + _json_union(t, members, name, variants)
                    if in_json(self.__schema, t)
                    else ""
                )
                + (
                    self.__arrow_union(t, members, name, variants)
                    if self.__arrow
                    else ""
                )
            )
        return name

    def __arrow_union(
        self, t: s.Union, members: tuple[s.Type, ...], name: str, variants: list[str]
    ) -> str:
        """How a union is held in Arrow: a field for each member, by the name which Arrow has for it"""
        columns = "".join(
            f"    {index}: {variant}({self.type(member, name + variant)}) = {_string(field)};\n"
            for index, (variant, member, field) in enumerate(
                zip(variants, members, _member_names(members), strict=True)
            )
        )
        return f"\n{RUNTIME}::arrow_union!({name}, {_bool(_reaches(t, set()))}, {{\n{columns}}});\n"

    def value(self, t: s.Type, v: Any, where: str, union: str) -> str:
        """A Rust expression of type t, for the Python value v"""
        match t:
            case s.Bool():
                return "true" if v else "false"
            case s.Int():
                return str(v)
            case s.Float(bits):
                return _float(float(v), bits)
            case s.Str():
                return f"{_string(v)}.to_string()"
            case s.Bytes() | s.Sequence(s.Int(bits=8, signed=False)):
                return f"{RUNTIME}::Bytes(vec![{', '.join(map(str, bytes(v)))}])"
            case s.Date():
                return f"{RUNTIME}::Date({(v - _EPOCH_DATE).days})"
            case s.Time():
                micros = (
                    (v.hour * 60 + v.minute) * 60 + v.second
                ) * 1_000_000 + v.microsecond
                return f"{RUNTIME}::TimeOfDay({micros})"
            case s.DateTime():
                return f"{RUNTIME}::DateTime({(v - _EPOCH) // _MICROSECOND})"
            case s.NaiveDateTime():
                return f"{RUNTIME}::NaiveDateTime({(v - _EPOCH.replace(tzinfo=None)) // _MICROSECOND})"
            case s.TimeDelta():
                return f"{RUNTIME}::TimeDelta({v // _MICROSECOND})"
            case s.Uuid():
                return f"{RUNTIME}::Uuid([{', '.join(map(str, v.bytes))}])"
            case s.Decimal():
                return f"{RUNTIME}::Decimal({t.unscaled(v)})"
            case s.EnumRef(module, name):
                return f"{self.__path(module, name)}::{identifier(v.name)}"
            case s.StructRef(module, name):
                struct = self.__schema.struct(t)
                fields = ", ".join(
                    f"{identifier(f.name)}: "
                    + self.value(
                        f.type,
                        getattr(v, f.name),
                        where,
                        _pascal(name) + _pascal(f.name),
                    )
                    for f in struct.fields
                )
                made = f"{self.__path(module, name)} {{ {fields} }}"
                return f"{RUNTIME}::Mutable::new({made})" if t.mutable else made
            case s.Optional(inner):
                return (
                    "None"
                    if v is None
                    else f"Some({self.value(inner, v, where, union)})"
                )
            case s.Sequence(element):
                return f"vec![{', '.join(self.value(element, e, where, union) for e in v)}]"
            case s.Array():
                raise SchemaError(f"{where}: an array may not have a default")
            case s.Tuple(elements):
                return _tuple(
                    [
                        self.value(e, ev, where, f"{union}{i}")
                        for i, (e, ev) in enumerate(zip(elements, v, strict=True))
                    ]
                )
            case s.Set(element):
                values = [self.__key_value(element, e, where, union) for e in v]
                made = f"from([{', '.join(values)}])" if values else "new()"
                return f"std::collections::BTreeSet::{made}"
            case s.Map(key, value):
                entries = [
                    f"({self.__key_value(key, k, where, union)}, {self.value(value, item, where, union)})"
                    for k, item in v.items()
                ]
                made = f"from([{', '.join(entries)}])" if entries else "new()"
                return f"std::collections::BTreeMap::{made}"
            case s.Shared(s.StructRef(mutable=True) as target):
                return f"{RUNTIME}::SharedMutable::from({self.value(target, v, where, union)})"
            case s.Shared(target):
                return f"{RUNTIME}::Shared::new({self.value(target, v, where, union)})"
            case s.Indirect(target):
                return (
                    f"{RUNTIME}::Indirect::new({self.value(target, v, where, union)})"
                )
            case s.Union(members):
                index = next(
                    (
                        i
                        for i, m in enumerate(members)
                        if s.conforms(m, v, self.__schema)
                    ),
                    None,
                )
                if index is None:
                    raise SchemaError(
                        f"{where}: default {v!r} is of none of its union's members"
                    )
                name = self.__union(t, members, union)
                variant = _variants(members)[index]
                return f"{name}::{variant}({self.value(members[index], v, where, name + variant)})"

    def __key_value(self, t: s.Type, v: Any, where: str, union: str) -> str:
        value = self.value(t, v, where, union)
        return f"{RUNTIME}::Ordered({value})" if isinstance(t, s.Float) else value


def _tuple(parts: list[str]) -> str:
    """A tuple of Rust's: which of one has a comma after it"""
    return f"({parts[0]},)" if len(parts) == 1 else f"({', '.join(parts)})"


def _pascal(name: str) -> str:
    """A name of Python's, as part of that of a type: order_id is OrderId"""
    return "".join(part[:1].upper() + part[1:] for part in name.split("_"))


def _variant(t: s.Type) -> str:
    match t:
        case s.Int(bits=64, signed=True):
            return "Int"
        case s.Int(bits, signed):
            return f"{'Int' if signed else 'UInt'}{bits}"
        case s.Float(bits):
            return "Float" if bits == 64 else "Float32"
        case s.Bytes() | s.Sequence(s.Int(bits=8, signed=False)):
            return "Bytes"
        case s.EnumRef(name=name) | s.StructRef(name=name):
            return identifier(_pascal(name))
        case s.Shared(target) | s.Indirect(target):
            return _variant(target)
        case s.Sequence() | s.Tuple() | s.Set() | s.Array():
            return "Array"
        case s.Map():
            return "Map"
        case s.Union():
            return "Union"
        case _:
            return type(t).__name__


def _variants(members: tuple[s.Type, ...]) -> list[str]:
    """What each member of a union is named: after its type, with its place if another is of the same name"""
    names = [_variant(member) for member in members]
    return [
        f"{name}{index}" if names.count(name) > 1 else name
        for index, name in enumerate(names)
    ]


def _float(v: float, bits: int) -> str:
    if math.isnan(v):
        return f"f{bits}::NAN"
    if math.isinf(v):
        return f"f{bits}::{'INFINITY' if v > 0 else 'NEG_INFINITY'}"
    text = repr(v)
    # As a float, where it is a whole number
    return text if any(c in text for c in ".e") else f"{text}.0"


def _string(v: str) -> str:
    """A string literal: as JSON has one, which Rust reads the same but for what is beyond the first plane"""
    text = json.dumps(v, ensure_ascii=True)
    out, index = [], 0
    while index < len(text):
        if text.startswith("\\u", index):
            code = int(text[index + 2 : index + 6], 16)
            index += 6
            if 0xD800 <= code < 0xDC00 and text.startswith("\\u", index):
                # Two halves of one character
                low = int(text[index + 2 : index + 6], 16)
                code = 0x10000 + ((code - 0xD800) << 10) + (low - 0xDC00)
                index += 6
            out.append(f"\\u{{{code:x}}}")
        elif text.startswith("\\", index):
            out.append(
                {"\\b": "\\u{8}", "\\f": "\\u{c}", "\\/": "/"}.get(
                    text[index : index + 2], text[index : index + 2]
                )
            )
            index += 2
        else:
            out.append(text[index])
            index += 1
    return "".join(out)
