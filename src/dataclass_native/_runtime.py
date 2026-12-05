"""
Binds @native classes to their native classes, those of their module's extension (see backends.bindings).

A bound class's instances hold a native object, their handle, as __native__. Its fields are descriptors which get and
set the handle's members, converting between Python values and those of the extension: the handles of @native
classes, the extension's enums, and lists, sets and dicts.

A function marked with @native_function is bound likewise, to the function of its name in a hand-written extension:
its arguments, and what it returns, are converted as fields are.
"""

import datetime as dt
import decimal
import inspect
import uuid
from collections.abc import Callable, Mapping
from copyreg import __newobj__  # pyright: ignore[reportAttributeAccessIssue]
from dataclasses import MISSING, fields
from enum import Enum
from functools import wraps
from importlib import import_module
from importlib.util import resolve_name
from threading import RLock
from types import ModuleType, NoneType
from typing import Any, get_type_hints
from weakref import WeakValueDictionary

from pydantic_addons import frozendict

from . import schema as s
from ._mode import ENV_VAR, Mode
from ._native import NativeBindingError, extension_name
from .introspect import describe, resolve, walk

HANDLE = "__native__"

# Converts a value, or None if it is used as it is
type _Converter = Callable[[Any], Any] | None

_SCALARS: dict[type, type] = {
    s.Bool: bool,
    s.Int: int,
    s.Float: float,
    s.Str: str,
    s.Bytes: bytes,
    s.Date: dt.date,
    s.Time: dt.time,
    s.DateTime: dt.datetime,
    s.NaiveDateTime: dt.datetime,
    s.TimeDelta: dt.timedelta,
    s.Uuid: uuid.UUID,
    s.Decimal: decimal.Decimal,
}

# A sequence of these is natively bytes, as in C++ both are a vector of them
_BYTE = s.Int(8, signed=False)


class _Missing(Exception):
    """A class has no native class: in mixed mode, it is then a plain dataclass"""


class _Binding:
    def __init__(self, cls: type, native: type):
        self.cls = cls
        self.native = native
        self.fields: dict[str, tuple[_Converter, _Converter]] = {}
        """By name, the converters to and from the native value"""
        self.descriptors: dict[str, Any] = {}
        """By name, the extension's own descriptor of the field, if it has them: and what it is told of the field"""
        self.maker: Any = None
        """What gives the extension's own __new__ for the class, if it has one"""
        self.plain: set[str] = set()
        """The fields whose values are no more than what they equal: so not what is held by reference, nor an array"""
        self.kept: set[str] = set()
        """The fields which hold, however deeply, what is held by reference: whose objects an instance keeps"""
        self.given: set[str] = set()
        """Those of them which give what is kept: the structs of a frozen class, which are not then read natively"""


_lock = RLock()
# None for a class found to have no native class
_bindings: dict[type, _Binding | None] = {}
_enums: dict[type[Enum], type] = {}
# Being bound: installed together, as they may refer to each other
_pending: list[_Binding] = []
# The Python objects of the handles which have been shared, so that a Shared field gives the object it was given.
# By the handle, which is hashed as what it holds is: so one made anew for the same native object finds it. Held
# weakly: it is what holds such a field which keeps them (see _Kept)
_shared: WeakValueDictionary[Any, Any] = WeakValueDictionary()

_REMEDY = (
    f"Build its extension, or set {ENV_VAR} to {Mode.MIXED.value} or {Mode.PURE.value}"
)


def bind(cls: type, required: bool) -> type | None:
    """
    The native class of a @native class, binding the class to it if it has not been.

    :param required: Raise if it has no native class, rather than return None
    """
    with _lock:
        try:
            return _installing(lambda: _binding(cls)).native
        except _Missing as e:
            if required:
                raise NativeBindingError(
                    f"No native binding is available for {cls.__module__}.{cls.__qualname__}: {e}. {_REMEDY}"
                ) from None
            _bindings[cls] = None
            return None


def bind_function(
    fn: Callable[..., Any], module: str, required: bool
) -> Callable[..., Any]:
    """
    What to call for a function marked with @native_function: one which calls the function of its name in the
    extension module, converting its arguments and what that returns.

    :param required: Raise if it has no native function, or a class it uses has no native class, rather than return fn
    """
    name = f"{fn.__module__}.{fn.__qualname__}"
    signature = inspect.signature(fn)
    parameters = list(signature.parameters)
    hints = get_type_hints(fn, include_extras=True)
    if unannotated := [p for p in (*parameters, "return") if p not in hints]:
        raise TypeError(f"{name}: {', '.join(unannotated)} must be annotated")

    def make() -> tuple[Callable[..., Any], list[_Converter], _Converter]:
        extension = _import(resolve_name(module, fn.__module__.rpartition(".")[0]))
        try:
            native = getattr(extension, fn.__name__)
        except AttributeError:
            raise _Missing(f"{extension.__name__} has no {fn.__name__}") from None
        returns = hints["return"]
        return (
            native,
            [_to_native(resolve(hints[p], f"{name}({p})")) for p in parameters],
            None if returns is NoneType else _from_native(resolve(returns, name)),
        )

    try:
        native, to_native, from_native = _installing(make)
    except _Missing as e:
        if required:
            raise NativeBindingError(
                f"No native function is available for {name}: {e}. {_REMEDY}"
            ) from None
        return fn

    def call(*args: Any, **kwargs: Any) -> Any:
        if kwargs or len(args) != len(parameters):
            arguments = signature.bind(*args, **kwargs)
            arguments.apply_defaults()
            args = arguments.args

        converted = []
        for parameter, convert, value in zip(parameters, to_native, args):
            try:
                converted.append(convert(value) if convert else value)
            except (TypeError, ValueError) as e:
                raise TypeError(
                    f"{name}: {parameter} cannot be {value!r}{_why(e, value)}"
                ) from None

        result = native(*converted)
        return from_native(result) if from_native else result

    return call


def _installing[T](make: Callable[[], T]) -> T:
    """What make returns, having installed the classes which it bound: or, if it raises, having unbound them"""
    with _lock:
        try:
            made = make()
            for pending in _pending:
                _install(pending)
            return made
        except BaseException:
            for pending in _pending:
                del _bindings[pending.cls]
            raise
        finally:
            _pending.clear()


def native_object(obj: Any) -> Any:
    """The native object of an instance of a bound class"""
    try:
        return obj.__dict__[HANDLE]
    except KeyError:
        # Made by pydantic
        return _adopt(obj)


def share(handle: Any, obj: Any) -> Any:
    """The native object of an instance, which whatever shares it natively then gives when read"""
    _shared[handle] = obj
    return handle


def wrap(cls: type, handle: Any) -> Any:
    """An instance of a bound class, holding the given native object"""
    obj = object.__new__(cls)
    obj.__dict__[HANDLE] = handle
    return obj


def _binding(cls: type) -> _Binding:
    try:
        binding = _bindings[cls]
    except KeyError:
        pass
    else:
        if binding is None:
            raise _Missing(f"{cls.__qualname__} has none")
        return binding

    if cls.__qualname__ != cls.__name__:
        raise _Missing("only the classes at the top level of a module have one")

    struct = describe(cls)
    assert isinstance(struct, s.Struct)
    binding = _bindings[cls] = _Binding(cls, _native_type(struct))
    _pending.append(binding)
    # Not those of an extension built before it had them
    extension = _extension(struct.module)
    descriptors = getattr(extension, "__fields__", {}).get(struct.name, {})
    binding.maker = getattr(extension, "__maker__", None)
    for f in struct.fields:
        binding.fields[f.name] = _to_native(f.type), _from_native(f.type)
        if not any(_by_reference(t) or isinstance(t, s.Array) for t in walk(f.type)):
            binding.plain.add(f.name)
        if _refers(f.type, frozenset()):
            binding.kept.add(f.name)
            inner = f.type.inner if isinstance(f.type, s.Optional) else f.type
            members = inner.members if isinstance(inner, s.Union) else (inner,)
            if not struct.mutable and all(map(_struct_class, members)):
                binding.given.add(f.name)
        if f.name in descriptors:
            inner = f.type.inner if isinstance(f.type, s.Optional) else f.type
            # What it is told, to read and set without Python: the members of an enum, the class of a struct which
            # is held by value or is the element of a tuple, and whether what a container holds is as Python has it
            members = tuple(inner.cls) if isinstance(inner, s.EnumRef) else None
            held = inner.element if isinstance(inner, s.Sequence) else inner
            wraps = None if _by_reference(held) else _struct_class(held)
            parts: tuple[s.Type, ...] = ()
            match inner:
                case s.Sequence(element) | s.Set(element):
                    parts = (element,)
                case s.Map(key, value, frozen=False):
                    parts = (key, value)
                case _:
                    pass
            direct = bool(parts) and all(
                _to_native(part) is None and _from_native(part) is None
                for part in parts
            )
            binding.descriptors[f.name] = descriptors[f.name], members, wraps, direct
    return binding


def _extension(module: str) -> ModuleType:
    """The extension of a schema module: its own, or what one extension for all of its package has for it"""
    try:
        return _import(extension_name(module))
    except _Missing as missing:
        # As one written in Rust is: pkg._native, with a module within it for each schema module, by its path
        package, _, within = module.partition(".")
        try:
            extension: Any = _import(f"{package}._native")
        except _Missing:
            raise missing from None
        for part in within.split("."):
            extension = getattr(extension, part, None)
            if extension is None:
                raise _Missing(
                    f"{package}._native was built without {module}"
                ) from None
        return extension


def _import(name: str) -> ModuleType:
    """An extension module, which may be missing"""
    try:
        return import_module(name)
    except ModuleNotFoundError as e:
        # Not, e.g., a module which the extension itself imports
        if e.name != name and not name.startswith(f"{e.name}."):
            raise
        raise _Missing(f"there is no extension module {name}") from None


def _native_type(item: s.Struct | s.Enum) -> type:
    """The native class of a struct or enum, checked to have been generated from this version of it"""
    extension = _extension(item.module)
    generated = extension.__schema__.get(item.name)
    if generated is None:
        raise _Missing(f"{extension.__name__} was built without {item.name}")
    if generated != s.schema_hash(item):
        raise NativeBindingError(
            f"{item.module}.{item.name} has changed since {extension.__name__} was built: build it again"
        )
    return getattr(extension, item.name)


def _native_enum(ref: s.EnumRef) -> type:
    try:
        return _enums[ref.cls]
    except KeyError:
        enum = describe(ref.cls)
        assert isinstance(enum, s.Enum)
        native = _enums[ref.cls] = _native_type(enum)
        return native


def _struct_class(t: s.Type) -> type | None:
    """The @native class of a struct, however it is held"""
    match t:
        case (
            s.StructRef(cls=cls)
            | s.Shared(s.StructRef(cls=cls))
            | s.Indirect(s.StructRef(cls=cls))
        ):
            return cls
        case _:
            return None


class _NotA(TypeError):
    """That a value is not what its type holds: which what was given the value says of it, as a native descriptor is"""

    def __init__(self, value: Any, expected: str):
        super().__init__(f"{value!r} is not {expected}")
        self.value, self.expected = value, expected


def _why(error: Exception, value: Any) -> str:
    """What a value which was refused is not, if that is why it was"""
    if isinstance(error, _NotA) and error.value is value:
        return f", which is not {error.expected}"
    return ""


def _by_reference(t: s.Type) -> bool:
    """Whether a struct is held by reference, so that reading it gives the object it was given: if Shared or mutable"""
    return isinstance(t, s.Shared) or (isinstance(t, s.StructRef) and t.mutable)


def _refers(t: s.Type, within: frozenset[type]) -> bool:
    """
    Whether a value of a type holds a struct by reference: itself, or in a struct which it holds by value, other than
    those it is within
    """
    for inner in walk(t):
        if _by_reference(inner):
            return True
        if isinstance(inner, s.StructRef) and inner.cls not in within:
            struct = describe(inner.cls)
            assert isinstance(struct, s.Struct)
            if any(_refers(f.type, within | {inner.cls}) for f in struct.fields):
                return True
    return False


def _to_native(t: s.Type) -> _Converter:
    """Converts a Python value of a type to that its native member is set to, checking what nanobind would not"""
    if cls := _struct_class(t):
        _binding(cls)

        def handle(value: Any) -> Any:
            # Exactly, as a subclass has a native class of its own
            if type(value) is not cls:
                raise _NotA(value, f"a {cls.__qualname__}")
            try:
                return value.__dict__[HANDLE]
            except KeyError:
                return _adopt(value)

        def share(value: Any) -> Any:
            shared = handle(value)
            _shared[shared] = value
            return shared

        return share if _by_reference(t) else handle

    match t:
        case s.EnumRef(cls=enum):
            native = _native_enum(t)
            members = {
                value: getattr(native, member.name)
                for value, member in s.enum_members(enum).items()
            }

            def member(value: Any) -> Any:
                try:
                    return members[value]
                except (KeyError, TypeError):
                    raise _NotA(value, f"a {enum.__qualname__}") from None

            return member

        case s.Optional(inner):
            convert = _to_native(inner)
            return convert and (lambda value: None if value is None else convert(value))

        case s.Sequence(element):
            convert = bytes if element == _BYTE else _each(_to_native(element), list)

            def sequence(value: Any) -> Any:
                if type(value) is not tuple:
                    raise _NotA(value, "a tuple")
                return convert(value) if convert else value

            return sequence

        case s.Array():
            np = import_module("numpy")
            dtype = np.dtype(t.dtype)
            of = (
                f"of {t.dimensions} dimensions"
                if t.dimensions > 1
                else "of one dimension"
            )

            def array(value: Any) -> Any:
                if (
                    type(value) is not np.ndarray
                    or value.dtype != dtype
                    or value.ndim != t.dimensions
                ):
                    raise _NotA(value, f"an array of {dtype}, {of}")
                # As it is in memory, which is what the native array copies
                return np.ascontiguousarray(value)

            return array

        case s.Tuple(elements):
            convert = _zipped([_to_native(e) for e in elements])

            def fixed(value: Any) -> Any:
                if type(value) is not tuple or len(value) != len(elements):
                    raise _NotA(value, f"a tuple of {len(elements)}")
                return convert(value) if convert else value

            return fixed

        case s.Set(element):
            convert = _each(_to_native(element), set)

            def set_(value: Any) -> Any:
                if type(value) is not frozenset:
                    raise _NotA(value, "a frozenset")
                return convert(value) if convert else value

            return set_

        case s.Map(key, value_type, frozen):
            convert = _items(_to_native(key), _to_native(value_type)) or dict

            def mapping(value: Any) -> Any:
                if (
                    type(value) is not frozendict
                    if frozen
                    else not isinstance(value, Mapping)
                ):
                    raise _NotA(value, "a frozendict" if frozen else "a Mapping")
                return convert(value)

            return mapping

        case s.Union(members):
            converters: dict[type, _Converter] = {}
            for m in members:
                converters.setdefault(_python_type(m), _to_native(m))
            if any(isinstance(m, s.Float) for m in members):
                converters.setdefault(int, None)
            expected = " or ".join(typ.__name__ for typ in converters)

            def union(value: Any) -> Any:
                typ = type(value)
                if typ not in converters and isinstance(value, Mapping):
                    typ = Mapping
                try:
                    convert = converters[typ]
                except KeyError:
                    raise _NotA(value, expected) from None
                return convert(value) if convert else value

            return union

        case _:
            return None


def _from_native(t: s.Type) -> _Converter:
    """Converts the value of a native member to the Python value of its type"""
    if cls := _struct_class(t):
        if not _by_reference(t):
            return lambda handle: wrap(cls, handle)

        def shared(handle: Any) -> Any:
            try:
                return _shared[handle]
            except KeyError:
                obj = _shared[handle] = wrap(cls, handle)
                return obj

        return shared

    match t:
        case s.EnumRef(cls=enum):
            native = _native_enum(t)
            return {getattr(native, member.name): member for member in enum}.__getitem__
        case s.Optional(inner):
            convert = _from_native(inner)
            return convert and (lambda value: None if value is None else convert(value))
        case s.Sequence(element):
            return (
                tuple
                if element == _BYTE
                else _each(_from_native(element), tuple) or tuple
            )
        case s.Tuple(elements):
            return _zipped([_from_native(e) for e in elements])
        case s.Set(element):
            return _each(_from_native(element), frozenset) or frozenset
        case s.Map(key, value_type, frozen):
            convert = _items(_from_native(key), _from_native(value_type))
            if not frozen:
                return convert
            return (lambda items: frozendict(convert(items))) if convert else frozendict
        case s.Union(members):
            converters = {_native_value_type(m): _from_native(m) for m in members}
            if not any(converters.values()):
                return None

            def union(value: Any) -> Any:
                convert = converters[type(value)]
                return convert(value) if convert else value

            return union
        case _:
            return None


def _each(convert: _Converter, container: Callable[[Any], Any]) -> _Converter:
    return convert and (lambda values: container(map(convert, values)))


def _zipped(converters: list[_Converter]) -> _Converter:
    if not any(converters):
        return None
    return lambda values: tuple(
        c(v) if c else v for c, v in zip(converters, values, strict=True)
    )


def _items(key: _Converter, value: _Converter) -> _Converter:
    if not key and not value:
        return None
    return lambda items: {
        (key(k) if key else k): (value(v) if value else v) for k, v in items.items()
    }


def _python_type(t: s.Type) -> type:
    """The type of the Python values of a union's member, which tells them from those of its other members"""
    match t:
        case s.EnumRef(cls=cls):
            return cls
        case s.Sequence() | s.Tuple():
            return tuple
        case s.Set():
            return frozenset
        case s.Map():
            return Mapping
        case _:
            return _struct_class(t) or _SCALARS[type(t)]


def _native_value_type(t: s.Type) -> type:
    """As _python_type, of the member's native values"""
    match t:
        case s.EnumRef():
            return _native_enum(t)
        case s.Sequence(element):
            return bytes if element == _BYTE else list
        case s.Tuple():
            return tuple
        case s.Set():
            return set
        case s.Map():
            return dict
        case _:
            cls = _struct_class(t)
            return _binding(cls).native if cls else _SCALARS[type(t)]


class _Field:
    """A field of a bound class: gets and sets the member of the instance's native object"""

    __slots__ = ("default", "fresh", "from_native", "made", "name", "to_native")

    def __init__(
        self, name: str, default: Any, to_native: _Converter, from_native: _Converter
    ):
        self.name = name
        self.default = default
        self.to_native = to_native
        self.from_native = from_native
        self.fresh: Any = MISSING
        """The field's default, if a native object newly made already holds it: which the extension's own descriptor
        then need not set again, of an object being made"""
        self.made = False
        """Whether that default is made anew for each object, so is told by what it equals, not by what it is"""

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        if obj is None:
            # As the dataclass's own attribute: its default, if any
            if self.default is MISSING:
                raise AttributeError(self.name)
            return self.default

        attributes = obj.__dict__
        try:
            handle = attributes[HANDLE]
        except KeyError:
            if _bindings.get(type(obj)) is not None:
                handle = _adopt(obj)
            else:
                # Of a subclass which is not bound, so a plain dataclass
                try:
                    return attributes[self.name]
                except KeyError:
                    raise AttributeError(self.name) from None

        value = getattr(handle, self.name)
        return self.from_native(value) if self.from_native else value

    def __set__(self, obj: Any, value: Any):
        attributes = obj.__dict__
        if HANDLE in attributes:
            _set(attributes[HANDLE], obj, self.name, value, self.to_native)
        else:
            attributes[self.name] = value


class _Kept:
    """
    A field which holds, however deeply, what is held by reference: of which a native object holds only the native
    objects. So the instance keeps, in its __dict__, the value the field was given, or was first read as: the Python
    objects then live as long as it does, as those a plain dataclass holds do, and with them whatever else they hold.
    What the field gives is still read from the native object, whose shared handles find them: but for a struct of a
    frozen class, which is given as it is kept, since it is then what the native object holds
    """

    __slots__ = ("field", "get", "given", "name", "set")

    def __init__(self, name: str, field: Any, given: bool):
        self.name = name
        self.field = field
        """The descriptor of the field: whose attributes are also this one's"""
        self.get = field.__get__
        self.set = field.__set__
        self.given = given
        """Whether the field gives what is kept"""

    def __getattr__(self, name: str) -> Any:
        return getattr(self.field, name)

    def __get__(self, obj: Any, owner: type | None = None) -> Any:
        if obj is None:
            return self.get(obj, owner)
        attributes = obj.__dict__
        # Not of an instance made by pydantic, until its native object has taken what it was made of
        if self.given and HANDLE in attributes:
            try:
                return attributes[self.name]
            except KeyError:
                pass
        value = self.get(obj, owner)
        attributes.setdefault(self.name, value)
        return value

    def __set__(self, obj: Any, value: Any):
        self.set(obj, value)
        obj.__dict__[self.name] = value


def _set(handle: Any, obj: Any, name: str, value: Any, to_native: _Converter):
    try:
        setattr(handle, name, to_native(value) if to_native else value)
    except (
        TypeError,
        ValueError,
        OverflowError,
    ) as e:  # A ValueError from bytes(), of ints which are not bytes: and an OverflowError of an int, from Rust
        raise TypeError(
            f"{type(obj).__qualname__}.{name} cannot be {value!r}{_why(e, value)}"
        ) from None


def _adopt(obj: Any) -> Any:
    """
    Gives an instance of a bound class a native object, holding the fields which are in its __dict__, and returns it.
    Such is an instance made by pydantic, which sets an instance's __dict__ once it has validated its fields
    """
    binding = _bindings[type(obj)]
    assert binding is not None
    attributes = obj.__dict__
    handle = binding.native()
    for name, (to_native, _) in binding.fields.items():
        if name in attributes:
            _set(handle, obj, name, attributes[name], to_native)
    # But for what it keeps (see _Kept)
    for name in binding.fields.keys() - binding.kept:
        attributes.pop(name, None)
    attributes[HANDLE] = handle
    return handle


def _reduce(self: Any) -> tuple[Any, ...]:
    """As a plain dataclass pickles, so that a pickle made in one mode loads in any"""
    return (
        __newobj__,
        (type(self),),
        {f.name: getattr(self, f.name) for f in fields(self)},
    )


def _setstate(self: Any, state: dict[str, Any]):
    for name, value in state.items():
        object.__setattr__(self, name, value)


def _fresh(binding: _Binding, f: Any, fresh: Any, field: _Field) -> tuple[Any, bool]:
    """The default of a field, if a native object newly made holds it: and whether it is made anew for each object"""
    made = f.default_factory is not MISSING
    try:
        default = f.default_factory() if made else field.default
        # None, and a container of nothing, are of no object: so may be the default even of what is held by
        # reference, where which object it is matters
        empty = default is None or (
            isinstance(default, tuple | frozenset | Mapping) and not default
        )
        if default is MISSING or not (empty or f.name in binding.plain):
            return MISSING, False
        held = getattr(fresh, f.name)
        if field.from_native and held is not None:
            held = field.from_native(held)
        return (default, made) if (held == default) is True else (MISSING, False)
    except Exception:  # noqa: BLE001
        # Whatever a default or its comparison raises: it is then set as it was before
        return MISSING, False


def _install(binding: _Binding):
    cls = binding.cls
    # As new, so holding what the native class has as its defaults: which may not be the class's own, if the
    # extension was built before they were changed
    fresh = binding.native() if binding.descriptors else None
    for f in fields(cls):
        # The attribute the dataclass has is its default, if any
        default = getattr(cls, f.name, MISSING)
        field: Any = _Field(f.name, default, *binding.fields[f.name])
        if f.name in binding.descriptors:
            field.fresh, field.made = _fresh(binding, f, fresh, field)
            # Which does as it does, without Python: and reads an enum's member itself, if told them
            descriptor, *told = binding.descriptors[f.name]
            field = descriptor.bound(field, MISSING, *told)
        if f.name in binding.kept:
            field = _Kept(f.name, field, f.name in binding.given)
        setattr(cls, f.name, field)
    if binding.maker is not None:
        # In place of that of @native, which it calls for a subclass
        cls.__new__ = staticmethod(binding.maker(cls, binding.native, cls.__new__))  # pyright: ignore[reportAttributeAccessIssue]
    # Else copying and pickling would copy the handle
    cls.__reduce__ = _reduce  # pyright: ignore[reportAttributeAccessIssue]
    cls.__setstate__ = _setstate  # pyright: ignore[reportAttributeAccessIssue]

    if hasattr(cls, "__pydantic_validator__"):
        init = cls.__init__

        @wraps(init)
        def __init__(self: Any, *args: Any, **kwargs: Any):
            init(self, *args, **kwargs)
            # Now, so that what the native class rejects is rejected here, not when a field is first read
            if HANDLE not in self.__dict__:
                _adopt(self)

        cls.__init__ = __init__
