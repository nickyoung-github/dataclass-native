"""
JSON by pydantic, if it is installed: of what is held in Python, so of every class in pure mode. pydantic-core writes
and reads a class, a tuple and the commonest values natively, several times faster than the Python of _json does. That
is still what says why a value or data is refused, and what writes and reads the rest, within what pydantic does.

What it writes and reads is JSON_FORMAT.md's, which the Python reads and writes: but for what that document says
of it.
"""

import datetime as dt
import math
import re
import uuid
from collections.abc import Callable, Mapping
from dataclasses import MISSING, fields
from operator import itemgetter
from typing import Any

from pydantic_addons import frozendict
from pydantic_core import SchemaSerializer, SchemaValidator
from pydantic_core import core_schema as cs

from . import schema as s
from ._json import _FORMS, _NOT_FINITE, _is_bytes, _object, _plain, _text, _told_apart
from ._wire import (
    _Invalid,
    _member,
    _name,
    _native_class,
    _order,
    _ordered,
    _struct_class,
)
from .introspect import _tag, describe, resolve
from .schema import SchemaError

# Writes a value of a type as JSON, and reads one from it
type Codec = tuple[Callable[[Any], bytes], Callable[[str | bytes], Any]]

# The schema of each class, by its reference, which what holds it has: as a class may hold itself
type _Classes = dict[str, cs.CoreSchema | None]

_STR = frozenset({str})
_CONFIG = cs.CoreConfig(ser_json_inf_nan="strings")
_codecs: dict[Any, Codec | None] = {}


class _NotPlain(Exception):
    """A class is not held in Python as dataclasses made it, so pydantic may not make it"""


def codec(tp: Any) -> Codec | None:
    """What writes and reads a type by pydantic, if it may: else the Python does"""
    try:
        return _codecs[tp]
    except KeyError:
        made = _codecs[tp] = _codec(tp)
        return made
    except TypeError:
        # It has no hash
        return None


def _codec(tp: Any) -> Codec | None:
    name = _name(tp)
    writes: _Classes = {}
    reads: _Classes = {}
    try:
        t = resolve(tp, name)
        written, read = _writes(t, name, writes), _reads(t, name, reads)
    except (_NotPlain, SchemaError):
        # Which the Python says, of a schema that cannot be written
        return None
    to_json = SchemaSerializer(_with(written, writes), _CONFIG).to_json

    def write(value: Any) -> bytes:
        of_no_member: list[Any] = []
        # By alias, as a discriminated union is written
        data = to_json(value, by_alias=True, context=of_no_member)
        if of_no_member:
            raise _Invalid
        return data

    return write, SchemaValidator(_with(read, reads)).validate_json


def _with(root: cs.CoreSchema, classes: _Classes) -> cs.CoreSchema:
    return cs.definitions_schema(root, [c for c in classes.values() if c])


def _fields(cls: type) -> tuple[s.Field, ...]:
    """The fields of a class which pydantic may make: one held in Python, which is made by setting each of them"""
    if (
        _native_class(cls) is not None
        # Which validates what it is made from
        or hasattr(cls, "__pydantic_validator__")
        or not all(f.init for f in fields(cls))
        or not cls.__dataclass_params__.init  # pyright: ignore[reportAttributeAccessIssue]
        # Or it has what is given only to make it
        or len(cls.__dataclass_fields__) != len(fields(cls))  # pyright: ignore[reportAttributeAccessIssue]
    ):
        raise _NotPlain
    struct = describe(cls)
    assert isinstance(struct, s.Struct)
    return struct.fields


def _reference(cls: type) -> str:
    return f"{cls.__module__}.{cls.__qualname__}:{id(cls)}"


def _checked(check: Callable[[Any], Any], schema: cs.CoreSchema) -> cs.CoreSchema:
    """Writes what check gives of a value, as the schema does: check raises if the value is not of the type. Not
    pydantic's own exception for that, at which it writes the value as whatever it is, and warns"""
    return cs.any_schema(
        serialization=cs.plain_serializer_function_ser_schema(
            check, return_schema=schema
        )
    )


def _of_types(t: s.Type) -> tuple[cs.CoreSchema, frozenset[type]] | None:
    """Of a type whose values are those of some types of Python's, and are written by pydantic as they are in
    Python: the schema by which it writes one, and those types"""
    match t:
        case s.Bool():
            return cs.bool_schema(), frozenset({bool})
        case s.Float(bits=64):
            # An int is written as the float it is
            return cs.float_schema(), frozenset({float, int})
        case s.Str():
            return cs.str_schema(), frozenset({str})
        case s.Date():
            return cs.date_schema(), frozenset({dt.date})
        case s.TimeDelta():
            # Of a year or more, with its years, each of 365 days
            return cs.timedelta_schema(), frozenset({dt.timedelta})
        case s.Uuid():
            return cs.uuid_schema(), frozenset({uuid.UUID})
        case s.EnumRef(cls=enum) if s.json_values(enum) is not None:
            return cs.enum_schema(enum, list(enum)), frozenset({enum})
        case _:
            return None


def _each(
    t: s.Type, where: str, classes: _Classes
) -> tuple[cs.CoreSchema, frozenset[type] | None]:
    """The schema by which pydantic writes each of many values of the type: and the types they are all to be of,
    where their types say that they are of it, which are then asked at once rather than of each as it is written"""
    return _of_types(t) or (_writes(t, where, classes), None)


def _writes(t: s.Type, where: str, classes: _Classes) -> cs.CoreSchema:
    """The schema by which pydantic writes a value of the type, having checked that it is one: as pydantic, which
    does not validate what it writes, would write one of another type as whatever that is"""
    if cls := _struct_class(t):
        reference = _reference(cls)
        if reference not in classes:
            classes[reference] = None
            written = cs.dataclass_schema(
                cls,
                cs.dataclass_args_schema(
                    cls.__name__,
                    [
                        cs.dataclass_field(
                            f.name,
                            _writes(f.type, f"{cls.__qualname__}.{f.name}", classes),
                        )
                        for f in _fields(cls)
                    ],
                ),
                [f.name for f in _fields(cls)],
                # Its own, not that of what holds it
                config=_CONFIG,
            )

            def exactly(value: Any) -> Any:
                # As a subclass is another struct
                if type(value) is not cls:
                    raise _Invalid
                return value

            classes[reference] = cs.any_schema(
                ref=reference,
                serialization=cs.plain_serializer_function_ser_schema(
                    exactly, return_schema=written
                ),
            )
        return cs.definition_reference_schema(reference)

    match t:
        case s.Float(bits=64):

            def real(value: Any) -> float:
                if type(value) is float:
                    return value
                if type(value) is int:
                    # As a float, which is all pydantic writes as one where it is to be of the type exactly
                    return float(value)
                raise _Invalid

            return _checked(real, cs.float_schema())

        case s.Int(min=low, max=high):

            def whole(value: Any) -> int:
                if type(value) is not int or not low <= value <= high:
                    raise _Invalid
                return value

            return _checked(whole, cs.int_schema())

        case s.Time():

            def of_day(value: Any) -> dt.time:
                if type(value) is not dt.time or value.tzinfo is not None:
                    raise _Invalid
                return value

            return _checked(of_day, cs.time_schema())

        case s.DateTime():

            def instant(value: Any) -> dt.datetime:
                if type(value) is not dt.datetime or value.utcoffset() is None:
                    raise _Invalid
                # In UTC, which it is read back as
                return value if value.tzinfo is dt.UTC else value.astimezone(dt.UTC)

            return _checked(instant, cs.datetime_schema())

        case s.NaiveDateTime():

            def local(value: Any) -> dt.datetime:
                if type(value) is not dt.datetime or value.tzinfo is not None:
                    raise _Invalid
                return value

            return _checked(local, cs.datetime_schema())

        case s.Optional(inner):
            return cs.nullable_schema(_writes(inner, where, classes))

        case s.Sequence(element) if not _is_bytes(t):
            schema, types = _each(element, where, classes)

            def of_all(value: Any) -> Any:
                if type(value) is not tuple or (
                    types and not types.issuperset(map(type, value))
                ):
                    raise _Invalid
                return value

            return _checked(of_all, cs.tuple_schema([schema], variadic_item_index=0))

        case s.Tuple(elements):
            size = len(elements)

            def sized(value: Any) -> Any:
                if type(value) is not tuple or len(value) != size:
                    raise _Invalid
                return value

            return _checked(
                sized, cs.tuple_schema([_writes(e, where, classes) for e in elements])
            )

        case s.Set(element):
            schema, types = _each(element, where, classes)
            order = _order(element)

            def ascending(value: Any) -> list[Any]:
                if type(value) is not frozenset or (
                    types and not types.issuperset(map(type, value))
                ):
                    raise _Invalid
                return _ordered(value, order)

            return _checked(ascending, cs.list_schema(schema))

        case s.Map(key_type, value_type):
            schema, types = _each(value_type, where, classes)
            name, _ = _text(key_type)
            order, text = _order(key_type), isinstance(key_type, s.Str)

            def named(value: Any) -> dict[str, Any]:
                if not (type(value) is dict or isinstance(value, Mapping)) or (
                    types and not types.issuperset(map(type, value.values()))
                ):
                    raise _Invalid
                if text and _STR.issuperset(map(type, value)):
                    # Each is its own name, if it is text: half of a character is not, which pydantic would write
                    "".join(value).encode()
                    # No two are the same, so no values are compared
                    return dict(sorted(value.items()))
                return {name(k): value[k] for k in _ordered(value, order)}

            return _checked(named, cs.dict_schema(cs.str_schema(), schema))

        case s.Union(members, discriminated=True):
            # With a field for each member, each written as "v": one of which a value is given as, so that pydantic
            # writes it as that member. Not as a union of its own, which writes what no member does as whatever
            # it is
            keyed = [(_tag(member), str(index)) for index, member in enumerate(members)]
            by_type = _by_type(members, keyed)

            def tagged(value: Any) -> dict[str, Any]:
                tag, key = by_type.get(type(value)) or keyed[_member(members, value)]
                return {"t": tag, key: value}

            return _checked(
                tagged,
                cs.typed_dict_schema(
                    {"t": cs.typed_dict_field(cs.str_schema())}
                    | {
                        key: cs.typed_dict_field(
                            _writes(member, where, classes),
                            required=False,
                            serialization_alias="v",
                        )
                        for member, (_, key) in zip(members, keyed, strict=True)
                    }
                ),
            )

        case s.Union(members) if s.Float(32) not in members:
            _told_apart(t, where)
            # pydantic writes a value as the first member which does not refuse it: so as that it is of, by its type
            choices: list[Any] = [
                _writes(member, where, classes)
                for member in members
                if member != s.Float()
            ]
            if s.Float() in members:
                # One which is not finite would be read as the string it is written as, where a string is a member
                finite = any("str" in s.json_kinds(member) for member in members)

                def real_alone(value: Any) -> float:
                    if type(value) is not float or finite and not math.isfinite(value):
                        raise _Invalid
                    return value

                def whole_real(value: Any) -> float:
                    if type(value) is not int:
                        raise _Invalid
                    return float(value)

                # An int is a float only if not of another member
                choices = [
                    _checked(real_alone, cs.float_schema()),
                    *choices,
                    _checked(whole_real, cs.float_schema()),
                ]
            return cs.union_schema([*choices, _OF_NO_MEMBER])

        case _:
            if of_types := _of_types(t):
                schema, types = of_types

                def of_type(value: Any) -> Any:
                    if type(value) not in types:
                        raise _Invalid
                    return value

                return _checked(of_type, schema)

            # What pydantic has no equal of, or writes otherwise: as the Python writes it
            plain = _plain(t, where)
            return cs.any_schema(
                serialization=cs.plain_serializer_function_ser_schema(
                    lambda value: plain(value, 0)
                )
            )


def _of_no_member(value: Any, info: Any):
    # Which pydantic would else write as whatever it is: so it is told of, and what is written is not kept
    info.context.append(value)


_OF_NO_MEMBER = cs.any_schema(
    serialization=cs.plain_serializer_function_ser_schema(_of_no_member, info_arg=True)
)


def _by_type(members: tuple[s.Type, ...], tags: list[Any]) -> dict[type, Any]:
    """The tag of the member of a union which a value is of, by the type of the value: for those types which alone
    say, as most do, so that each member need not be asked in turn"""
    plain = {s.Bool: bool, s.Float: float, s.Str: str, s.Bytes: bytes}
    by_type: dict[type, Any] = {}
    for member, tag in zip(members, tags, strict=True):
        held = (
            member.cls
            if isinstance(member, s.EnumRef)
            else _struct_class(member) or plain.get(type(member))
        )
        if held:
            by_type.setdefault(held, tag)
    whole = [isinstance(member, s.Int) for member in members]
    if sum(whole) == 1 and s.Float not in map(type, members):
        # Else which it is of is by its size, or it may be a float
        by_type[int] = tags[whole.index(True)]
    return by_type


def _tagged(member: cs.CoreSchema) -> cs.CoreSchema:
    """A member of a discriminated union, with its tag"""
    return cs.typed_dict_schema(
        {
            "t": cs.typed_dict_field(cs.str_schema(strict=True)),
            "v": cs.typed_dict_field(member),
        },
        extra_behavior="forbid",
    )


def _formed(t: s.Type, schema: cs.CoreSchema) -> cs.CoreSchema:
    """Reads a string of the form of the type, and no other which pydantic would read as one, by the schema"""
    form = _FORMS[type(t)]
    # Of the ASCII digits, as the form is: and all of the string
    pattern = f"^(?{'i' if form.flags & re.IGNORECASE else ''}:{form.pattern})$"
    return cs.chain_schema(
        [cs.str_schema(strict=True, pattern=pattern.replace(r"\d", "[0-9]")), schema]
    )


def _utc(value: dt.datetime) -> dt.datetime:
    """A datetime which pydantic read, in UTC: which it is of whatever offset it was written with"""
    if value.utcoffset():
        return value.astimezone(dt.UTC)
    return value.replace(tzinfo=dt.UTC)


def _reads(t: s.Type, where: str, classes: _Classes) -> cs.CoreSchema:
    """The schema by which pydantic reads a value of the type: of what the Python reads as one, and no more"""
    if cls := _struct_class(t):
        reference = _reference(cls)
        if reference not in classes:
            classes[reference] = None
            read = []
            for described, f in zip(_fields(cls), fields(cls), strict=True):
                field = _reads(described.type, f"{cls.__qualname__}.{f.name}", classes)
                # One which is not written takes its default, and what is not a field is ignored
                if f.default is not MISSING:
                    field = cs.with_default_schema(field, default=f.default)
                elif f.default_factory is not MISSING:
                    field = cs.with_default_schema(
                        field, default_factory=f.default_factory
                    )
                read.append(cs.dataclass_field(f.name, field))
            classes[reference] = cs.dataclass_schema(
                cls,
                cs.dataclass_args_schema(cls.__name__, read, extra_behavior="ignore"),
                [f.name for f in fields(cls)],
                ref=reference,
                post_init=hasattr(cls, "__post_init__"),
            )
        return cs.definition_reference_schema(reference)

    match t:
        case s.Bool():
            return cs.bool_schema(strict=True)

        case s.Int(min=low, max=high):
            return cs.int_schema(ge=low, le=high, strict=True)

        case s.Float(bits=64):
            # Of either kind of number, or the string of one which is not finite
            return cs.union_schema([_FINITE, _NOT_FINITE_READ])

        case s.Str():
            return cs.str_schema(strict=True)

        case s.Date():
            return _formed(t, cs.date_schema())

        case s.Time():
            return _formed(t, cs.time_schema())

        case s.DateTime():
            return cs.no_info_after_validator_function(
                _utc, _formed(t, cs.datetime_schema())
            )

        case s.NaiveDateTime():
            return _formed(t, cs.datetime_schema())

        case s.Uuid():
            return _formed(t, cs.uuid_schema())

        case s.EnumRef(cls=enum) if s.json_values(enum) is not None:
            # A member's value, which is not then a number with a fraction, nor a bool
            return cs.chain_schema(
                [
                    cs.union_schema(
                        [cs.int_schema(strict=True), cs.str_schema(strict=True)]
                    ),
                    cs.enum_schema(enum, list(enum)),
                ]
            )

        case s.Optional(inner):
            return cs.nullable_schema(_reads(inner, where, classes))

        case s.Sequence(element) if not _is_bytes(t):
            return cs.tuple_schema(
                [_reads(element, where, classes)], variadic_item_index=0, strict=True
            )

        case s.Tuple(elements):
            return cs.tuple_schema(
                [_reads(e, where, classes) for e in elements], strict=True
            )

        case s.Set(element):

            def distinct(read: list[Any]) -> frozenset[Any]:
                made = frozenset(read)
                if len(made) != len(read):
                    raise ValueError("an element twice")
                return made

            return cs.no_info_after_validator_function(
                distinct, cs.list_schema(_reads(element, where, classes), strict=True)
            )

        case s.Map(key_type, value_type, frozen):
            entries: cs.CoreSchema = cs.dict_schema(
                cs.str_schema(strict=True),
                _reads(value_type, where, classes),
                strict=True,
            )
            _, key = _text(key_type)

            def keyed(read: dict[str, Any]) -> dict[Any, Any]:
                try:
                    made = {key(k): v for k, v in read.items()}
                except _Invalid:
                    raise ValueError("a key") from None
                if len(made) != len(read):
                    raise ValueError("a key twice, though written differently")
                return made

            if not isinstance(key_type, s.Str):
                entries = cs.no_info_after_validator_function(keyed, entries)
            if frozen:
                entries = cs.no_info_after_validator_function(frozendict, entries)
            return entries

        case s.Union(members, discriminated=True):
            return cs.no_info_after_validator_function(
                itemgetter("v"),
                cs.tagged_union_schema(
                    {
                        _tag(member): _tagged(_reads(member, where, classes))
                        for member in members
                    },
                    "t",
                    strict=True,
                ),
            )

        case s.Union(members) if s.Float(32) not in members and (
            s.Float(64) not in members
            or not any("int" in s.json_kinds(member) for member in members)
        ):
            # Each kind of JSON value is of one member, but a string, which is of whichever first reads it. With
            # both a float and what is written as an integer, pydantic would read as the float an integer which
            # the other does not: so the Python reads that
            _told_apart(t, where)
            choices: list[Any] = [_reads(member, where, classes) for member in members]
            if any("str" in s.json_kinds(member) for member in members):
                # The string of a float which is not finite is then a string
                choices = [
                    _FINITE if member == s.Float(64) else schema
                    for member, schema in zip(members, choices, strict=True)
                ]
            return cs.union_schema(choices, mode="left_to_right")

        case _:
            # As the Python reads it, of what pydantic read as JSON
            make = _object(t, where)

            def by_python(read: Any) -> Any:
                try:
                    return make(read)
                except _Invalid:
                    raise ValueError("as the Python reads it") from None

            return cs.no_info_plain_validator_function(by_python)


_FINITE = cs.float_schema(strict=True, allow_inf_nan=False)
_NOT_FINITE_READ = cs.no_info_after_validator_function(
    _NOT_FINITE.__getitem__, cs.literal_schema(list(_NOT_FINITE))
)
