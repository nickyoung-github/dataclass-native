// Conversions between Python objects and the types of dataclass_native/types.hpp, for nanobind bindings. Include it
// before any use of those types in a binding, as it converts Bytes (a std::vector) to bytes, not a list.
#pragma once

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <memory>
#include <utility>

#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>
#include <nanobind/stl/shared_ptr.h>
#include <nanobind/stl/variant.h>
#include <nanobind/stl/vector.h>

#include <datetime.h>

#include "dataclass_native/arrow.hpp"
#include "dataclass_native/json.hpp"
#include "dataclass_native/msgpack.hpp"
#include "dataclass_native/types.hpp"

namespace dataclass_native::python
{
    // Python's datetime C API. Not datetime.h's PyDateTimeAPI, which is a variable of each translation unit
    inline PyDateTime_CAPI* datetime_api()
    {
        static PyDateTime_CAPI* api = static_cast<PyDateTime_CAPI*>(PyCapsule_Import(PyDateTime_CAPSULE_NAME, 0));
        return api;
    }

    // What a module has of a name, or null with Python's error set
    inline PyObject* imported(const char* module, const char* name)
    {
        PyObject* held = PyImport_ImportModule(module);
        PyObject* found = held ? PyObject_GetAttrString(held, name) : nullptr;
        Py_XDECREF(held);
        return found;
    }

    inline PyObject* uuid_type()
    {
        static PyObject* type = imported("uuid", "UUID");
        return type;
    }

    inline PyObject* decimal_type()
    {
        static PyObject* type = imported("decimal", "Decimal");
        return type;
    }

    // The integer which a decimal.Decimal is of so many places, if it is that exactly and in less than the limit
    inline bool unscaled(PyObject* o, int places, std::int64_t limit, std::int64_t& value)
    {
        PyObject* type = decimal_type();
        if (!type || reinterpret_cast<PyObject*>(Py_TYPE(o)) != type)
            return false;
        // Its sign, digits and exponent: which is not an integer, if it is not a number
        PyObject* parts = PyObject_CallMethod(o, "as_tuple", nullptr);
        bool valid = parts && PyTuple_Check(parts) && PyTuple_GET_SIZE(parts) == 3 &&
                     PyTuple_Check(PyTuple_GET_ITEM(parts, 1)) && PyLong_Check(PyTuple_GET_ITEM(parts, 2));
        if (valid)
        {
            PyObject* digits = PyTuple_GET_ITEM(parts, 1);
            const auto count = static_cast<long long>(PyTuple_GET_SIZE(digits));
            int beyond = 0;
            long long exponent = PyLong_AsLongLongAndOverflow(PyTuple_GET_ITEM(parts, 2), &beyond);
            // Whatever it is, more than any number of digits
            constexpr long long vast = 1'000'000'000'000;
            exponent = beyond ? beyond * vast : std::clamp(exponent, -vast, vast);
            // As many of its digits as are of the integer, the rest of which must be zeros: then zeros, if too few
            const long long kept = count + exponent + places;
            std::int64_t magnitude = 0;
            for (long long i = 0; valid && i != count; ++i)
            {
                const long digit = PyLong_AsLong(PyTuple_GET_ITEM(digits, static_cast<Py_ssize_t>(i)));
                // Before it is of another digit, which may be more than an integer holds
                valid = i < kept ? magnitude < limit / 10 : digit == 0;
                if (valid && i < kept)
                    magnitude = magnitude * 10 + digit;
            }
            for (long long i = count; valid && magnitude && i < kept; ++i)
                if ((valid = magnitude < limit / 10))
                    magnitude *= 10;
            value = PyObject_IsTrue(PyTuple_GET_ITEM(parts, 0)) ? -magnitude : magnitude;
        }
        if (PyErr_Occurred())
        {
            PyErr_Clear();
            valid = false;
        }
        Py_XDECREF(parts);
        return valid;
    }

    inline bool is_exactly(PyObject* o, PyTypeObject* type)
    {
        return Py_TYPE(o) == type;
    }

    // The date and time of day of a datetime, whatever its timezone: as microseconds since 1970-01-01T00:00
    inline std::chrono::microseconds date_and_time(PyObject* o)
    {
        const std::chrono::sys_days day = std::chrono::year{PyDateTime_GET_YEAR(o)} /
                                          std::chrono::month{static_cast<unsigned>(PyDateTime_GET_MONTH(o))} /
                                          std::chrono::day{static_cast<unsigned>(PyDateTime_GET_DAY(o))};
        // In microseconds from the first, as the minutes of ten thousand years are more than those of MSVC hold
        return std::chrono::microseconds{day.time_since_epoch()} + std::chrono::hours{PyDateTime_DATE_GET_HOUR(o)} +
               std::chrono::minutes{PyDateTime_DATE_GET_MINUTE(o)} +
               std::chrono::seconds{PyDateTime_DATE_GET_SECOND(o)} +
               std::chrono::microseconds{PyDateTime_DATE_GET_MICROSECOND(o)};
    }

    // The datetime of that date and time of day, in a timezone or None
    inline PyObject* datetime(std::chrono::microseconds since_epoch, PyObject* tzinfo)
    {
        auto* api = datetime_api();
        const auto day = std::chrono::floor<std::chrono::days>(since_epoch);
        const std::chrono::year_month_day ymd{std::chrono::sys_days{day}};
        const std::chrono::hh_mm_ss time{since_epoch - day};
        return api->DateTime_FromDateAndTime(
            static_cast<int>(ymd.year()), static_cast<int>(static_cast<unsigned>(ymd.month())),
            static_cast<int>(static_cast<unsigned>(ymd.day())), static_cast<int>(time.hours().count()),
            static_cast<int>(time.minutes().count()), static_cast<int>(time.seconds().count()),
            static_cast<int>(time.subseconds().count()), tzinfo, api->DateTimeType);
    }

    // The microseconds of a timedelta, if they fit
    inline bool microseconds(PyObject* delta, std::chrono::microseconds& value)
    {
        // Beyond this many days, the microseconds overflow 64 bits
        constexpr std::int64_t max_days = 106'751'990;
        const std::int64_t days = PyDateTime_DELTA_GET_DAYS(delta);
        if (days < -max_days || days > max_days)
            return false;
        value = std::chrono::microseconds{(days * 86'400 + PyDateTime_DELTA_GET_SECONDS(delta)) * 1'000'000 +
                                          PyDateTime_DELTA_GET_MICROSECONDS(delta)};
        return true;
    }

    // A native object as msgpack, and one read from it: see msgpack.hpp
    template <class T>
    nanobind::bytes to_msgpack(const T& value)
    {
        const Bytes data = msgpack::to_msgpack(value);
        return nanobind::bytes(reinterpret_cast<const char*>(data.data()), data.size());
    }

    template <class T>
    T from_msgpack(nanobind::bytes data)
    {
        return msgpack::from_msgpack<T>({reinterpret_cast<const std::uint8_t*>(data.c_str()), data.size()});
    }

    // A native object as JSON, and one read from it: see json.hpp
    template <class T>
    nanobind::bytes to_json(const T& value)
    {
        const std::string data = json::to_json(value);
        return nanobind::bytes(data.data(), data.size());
    }

    template <class T>
    T from_json(nanobind::bytes data)
    {
        return json::from_json<T>({data.c_str(), data.size()});
    }

    // What a capsule of the Arrow PyCapsule interface holds, of the name it is to have
    template <class A>
    A* arrow_pointer(PyObject* capsule, const char* name)
    {
        auto* held = static_cast<A*>(PyCapsule_GetPointer(capsule, name));
        if (!held)
            throw nanobind::python_error();
        return held;
    }

    // A table as the capsules of that interface, which then own it: of its schema, and of its array
    inline nanobind::tuple arrow_capsules(arrow::Table& table)
    {
        auto* schema = new ArrowSchema(std::exchange(table.schema, {}));
        auto* array = new ArrowArray(std::exchange(table.array, {}));
        return nanobind::make_tuple(nanobind::steal(PyCapsule_New(schema, "arrow_schema",
                                                                 [](PyObject* capsule)
                                                                 {
                                                                     auto* held = static_cast<ArrowSchema*>(
                                                                         PyCapsule_GetPointer(capsule, "arrow_schema"));
                                                                     if (held->release)
                                                                         held->release(held);
                                                                     delete held;
                                                                 })),
                                    nanobind::steal(PyCapsule_New(array, "arrow_array",
                                                                 [](PyObject* capsule)
                                                                 {
                                                                     auto* held = static_cast<ArrowArray*>(
                                                                         PyCapsule_GetPointer(capsule, "arrow_array"));
                                                                     if (held->release)
                                                                         held->release(held);
                                                                     delete held;
                                                                 })));
    }

    // Native objects as Arrow tables: the capsules of that of the objects, and those of each class they may share,
    // with its tag. See arrow.hpp
    template <class T>
    nanobind::tuple to_arrow(nanobind::sequence objects)
    {
        std::vector<const T*> pointers;
        for (nanobind::handle object : objects)
            pointers.push_back(&nanobind::cast<const T&>(object));
        arrow::Tables tables = arrow::to_arrow<T>(std::span<const T* const>(pointers));

        nanobind::list shared;
        for (auto& [tag, table] : tables.shared)
            shared.append(nanobind::make_tuple(nanobind::str(tag.data(), tag.size()), arrow_capsules(table)));
        return nanobind::make_tuple(arrow_capsules(tables.root), shared);
    }

    // The native objects which tables hold, given as their capsules: shared is of those of the objects they share,
    // by tag. None if the tables are not read, for whatever reason: that in Python says why, if it does not read them
    template <class T>
    nanobind::object from_arrow(nanobind::handle schema, nanobind::handle array, nanobind::dict shared)
    {
        std::vector<std::string> tags;
        tags.reserve(nanobind::len(shared));
        std::vector<arrow::SharedTable> tables;
        for (auto [tag, capsules] : shared)
        {
            tags.push_back(nanobind::cast<std::string>(tag));
            const auto pair = nanobind::borrow<nanobind::tuple>(capsules);
            tables.push_back({tags.back(), arrow_pointer<ArrowSchema>(pair[0].ptr(), "arrow_schema"),
                              arrow_pointer<ArrowArray>(pair[1].ptr(), "arrow_array")});
        }

        try
        {
            return nanobind::cast(arrow::from_arrow<T>(*arrow_pointer<ArrowSchema>(schema.ptr(), "arrow_schema"),
                                                       *arrow_pointer<ArrowArray>(array.ptr(), "arrow_array"), tables));
        }
        catch (const arrow::Error&)
        {
            return nanobind::none();
        }
    }
} // namespace dataclass_native::python

NAMESPACE_BEGIN(NB_NAMESPACE)
NAMESPACE_BEGIN(detail)

template <>
struct type_caster<dataclass_native::Bytes>
{
    NB_TYPE_CASTER(dataclass_native::Bytes, const_name("bytes"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        if (!PyBytes_Check(src.ptr()))
            return false;
        const auto* data = reinterpret_cast<const std::uint8_t*>(PyBytes_AsString(src.ptr()));
        value.assign(data, data + PyBytes_Size(src.ptr()));
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        return PyBytes_FromStringAndSize(reinterpret_cast<const char*>(value.data()),
                                         static_cast<Py_ssize_t>(value.size()));
    }
};

// decimal.Decimal, exactly: one of no more places than it holds, which it is read back with
template <int Places>
struct type_caster<dataclass_native::Decimal<Places>>
{
    using Decimal = dataclass_native::Decimal<Places>;
    NB_TYPE_CASTER(Decimal, const_name("decimal.Decimal"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        return dataclass_native::python::unscaled(src.ptr(), Places, Decimal::limit, value.unscaled);
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        // From its digits, which is exact whatever Python's context
        PyObject* type = dataclass_native::python::decimal_type();
        return type ? PyObject_CallFunction(type, "s", value.str().c_str()) : nullptr;
    }
};

// uuid.UUID, exactly
template <>
struct type_caster<dataclass_native::Uuid>
{
    NB_TYPE_CASTER(dataclass_native::Uuid, const_name("uuid.UUID"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        PyObject* type = dataclass_native::python::uuid_type();
        if (!type || reinterpret_cast<PyObject*>(Py_TYPE(src.ptr())) != type)
            return false;
        PyObject* bytes = PyObject_GetAttrString(src.ptr(), "bytes");
        const bool valid = bytes && PyBytes_Check(bytes) && PyBytes_GET_SIZE(bytes) == 16;
        if (valid)
            std::memcpy(value.bytes.data(), PyBytes_AS_STRING(bytes), 16);
        else
            PyErr_Clear();
        Py_XDECREF(bytes);
        return valid;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        PyObject* type = dataclass_native::python::uuid_type();
        if (!type)
            return {};
        try
        {
            const bytes held(reinterpret_cast<const char*>(value.bytes.data()), value.bytes.size());
            return handle(type)(arg("bytes") = held).release();
        }
        catch (python_error& error)
        {
            error.restore();
            return {};
        }
    }
};

template <>
struct type_caster<dataclass_native::Date>
{
    NB_TYPE_CASTER(dataclass_native::Date, const_name("datetime.date"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        PyObject* o = src.ptr();
        // Exactly, as a datetime is a date
        if (!dataclass_native::python::is_exactly(o, dataclass_native::python::datetime_api()->DateType))
            return false;
        value = std::chrono::year{PyDateTime_GET_YEAR(o)} /
                std::chrono::month{static_cast<unsigned>(PyDateTime_GET_MONTH(o))} /
                std::chrono::day{static_cast<unsigned>(PyDateTime_GET_DAY(o))};
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        auto* api = dataclass_native::python::datetime_api();
        const std::chrono::year_month_day ymd{value};
        return api->Date_FromDate(static_cast<int>(ymd.year()), static_cast<int>(static_cast<unsigned>(ymd.month())),
                                  static_cast<int>(static_cast<unsigned>(ymd.day())), api->DateType);
    }
};

template <>
struct type_caster<dataclass_native::TimeDelta>
{
    NB_TYPE_CASTER(dataclass_native::TimeDelta, const_name("datetime.timedelta"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        return dataclass_native::python::is_exactly(src.ptr(), dataclass_native::python::datetime_api()->DeltaType) &&
               dataclass_native::python::microseconds(src.ptr(), value);
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        auto* api = dataclass_native::python::datetime_api();
        const auto days = std::chrono::floor<std::chrono::days>(value);
        const auto seconds = std::chrono::floor<std::chrono::seconds>(value - days);
        return api->Delta_FromDelta(static_cast<int>(days.count()), static_cast<int>(seconds.count()),
                                    static_cast<int>((value - days - seconds).count()), 0, api->DeltaType);
    }
};

template <>
struct type_caster<dataclass_native::TimeOfDay>
{
    NB_TYPE_CASTER(dataclass_native::TimeOfDay, const_name("datetime.time"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        PyObject* o = src.ptr();
        if (!dataclass_native::python::is_exactly(o, dataclass_native::python::datetime_api()->TimeType) ||
            PyDateTime_TIME_GET_TZINFO(o) != Py_None)
            return false;
        value.since_midnight =
            std::chrono::hours{PyDateTime_TIME_GET_HOUR(o)} + std::chrono::minutes{PyDateTime_TIME_GET_MINUTE(o)} +
            std::chrono::seconds{PyDateTime_TIME_GET_SECOND(o)} +
            std::chrono::microseconds{PyDateTime_TIME_GET_MICROSECOND(o)};
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        auto* api = dataclass_native::python::datetime_api();
        const std::chrono::hh_mm_ss time{value.since_midnight};
        return api->Time_FromTime(static_cast<int>(time.hours().count()), static_cast<int>(time.minutes().count()),
                                  static_cast<int>(time.seconds().count()),
                                  static_cast<int>(time.subseconds().count()), Py_None, api->TimeType);
    }
};

// An aware datetime, of any timezone: read back as UTC
template <>
struct type_caster<dataclass_native::DateTime>
{
    NB_TYPE_CASTER(dataclass_native::DateTime, const_name("datetime.datetime"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        auto* api = dataclass_native::python::datetime_api();
        PyObject* o = src.ptr();
        if (!dataclass_native::python::is_exactly(o, api->DateTimeType))
            return false;

        std::chrono::microseconds offset{};
        if (PyObject* tzinfo = PyDateTime_DATE_GET_TZINFO(o); tzinfo != api->TimeZone_UTC)
        {
            if (tzinfo == Py_None)
                return false;
            PyObject* delta = PyObject_CallMethod(o, "utcoffset", nullptr);
            const bool valid = delta && dataclass_native::python::is_exactly(delta, api->DeltaType) &&
                               dataclass_native::python::microseconds(delta, offset);
            Py_XDECREF(delta);
            if (!valid)
            {
                PyErr_Clear();
                return false;
            }
        }

        value = Value{dataclass_native::python::date_and_time(o) - offset};
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        return dataclass_native::python::datetime(value.time_since_epoch(),
                                                  dataclass_native::python::datetime_api()->TimeZone_UTC);
    }
};

// A datetime with no timezone
template <>
struct type_caster<dataclass_native::NaiveDateTime>
{
    NB_TYPE_CASTER(dataclass_native::NaiveDateTime, const_name("datetime.datetime"))

    bool from_python(handle src, uint32_t, cleanup_list*) noexcept
    {
        PyObject* o = src.ptr();
        if (!dataclass_native::python::is_exactly(o, dataclass_native::python::datetime_api()->DateTimeType) ||
            PyDateTime_DATE_GET_TZINFO(o) != Py_None)
            return false;
        value = Value{dataclass_native::python::date_and_time(o)};
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list*) noexcept
    {
        return dataclass_native::python::datetime(value.time_since_epoch(), Py_None);
    }
};

// The Python object of a Shared<T> is that of its T, and keeps it alive: sharing it shares the object
template <typename T>
struct type_caster<dataclass_native::Shared<T>>
{
    using Caster = make_caster<std::shared_ptr<const T>>;
    NB_TYPE_CASTER(dataclass_native::Shared<T>, Caster::Name)

    bool from_python(handle src, uint32_t flags, cleanup_list* cleanup) noexcept
    {
        Caster caster;
        if (src.is_none() || !caster.from_python(src, flags, cleanup))
            return false;
        value = Value(std::move(caster.value));
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy policy, cleanup_list* cleanup) noexcept
    {
        return Caster::from_cpp(value.ptr(), policy, cleanup);
    }
};

// The Python object of a Mutable<T> is that of its T, which it shares: what is set on either is set on both
template <typename T>
struct type_caster<dataclass_native::Mutable<T>>
{
    using Caster = make_caster<std::shared_ptr<T>>;
    NB_TYPE_CASTER(dataclass_native::Mutable<T>, Caster::Name)

    bool from_python(handle src, uint32_t flags, cleanup_list* cleanup) noexcept
    {
        Caster caster;
        if (src.is_none() || !caster.from_python(src, flags, cleanup))
            return false;
        value = Value(std::move(caster.value));
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy policy, cleanup_list* cleanup) noexcept
    {
        return Caster::from_cpp(value.ptr(), policy, cleanup);
    }
};

// A numpy array of what the Array holds, which is not copied, and keeps what it holds alive. It cannot be written to,
// unless the Array may be. Made from an array of exactly its type and number of dimensions, whose numbers are copied
template <typename T, size_t N, bool W>
struct type_caster<dataclass_native::Array<T, N, W>>
{
    using Array = dataclass_native::Array<T, N, W>;
    using Read = ndarray<numpy, typename Array::Element, ndim<N>>;
    using Given = ndarray<const T, ndim<N>, c_contig, device::cpu>;
    using Held = std::shared_ptr<std::vector<T>>;
    NB_TYPE_CASTER(Array, make_caster<Read>::Name)

    bool from_python(handle src, uint32_t flags, cleanup_list* cleanup) noexcept
    {
        make_caster<Given> caster;
        if (src.is_none() || !caster.from_python(src, flags & ~static_cast<uint32_t>(cast_flags::convert), cleanup))
            return false;
        const Given& given = caster.value;
        typename Array::Shape shape;
        for (size_t i = 0; i != N; ++i)
            shape[i] = given.shape(i);
        value = Value(std::vector<T>(given.data(), given.data() + given.size()), shape);
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy, cleanup_list* cleanup) noexcept
    {
        const capsule owner(new Held(value.ptr()), [](void* held) noexcept { delete static_cast<Held*>(held); });
        return make_caster<Read>::from_cpp(Read((*value).data(), N, value.shape().data(), owner), rv_policy::reference,
                                           cleanup);
    }
};

// As the std::variant it is
template <typename... Ts>
struct type_caster<dataclass_native::DiscriminatedUnion<Ts...>>
{
    using Caster = make_caster<std::variant<Ts...>>;
    NB_TYPE_CASTER(dataclass_native::DiscriminatedUnion<Ts...>, Caster::Name)

    bool from_python(handle src, uint32_t flags, cleanup_list* cleanup) noexcept
    {
        Caster caster;
        if (!caster.from_python(src, flags, cleanup))
            return false;
        value = Value(caster.operator cast_t<std::variant<Ts...>>());
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy policy, cleanup_list* cleanup) noexcept
    {
        return Caster::from_cpp(value.as_variant(), policy, cleanup);
    }
};

// As its T. An empty Indirect, which Python cannot make, is None
template <typename T>
struct type_caster<dataclass_native::Indirect<T>>
{
    using Caster = make_caster<T>;
    NB_TYPE_CASTER(dataclass_native::Indirect<T>, Caster::Name)

    bool from_python(handle src, uint32_t flags, cleanup_list* cleanup) noexcept
    {
        Caster caster;
        if (!caster.from_python(src, flags_for_local_caster<T>(flags), cleanup) || !caster.template can_cast<T>())
            return false;
        value = Value(caster.operator cast_t<T>());
        return true;
    }

    static handle from_cpp(const Value& value, rv_policy policy, cleanup_list* cleanup) noexcept
    {
        if (!value)
            return none().release();
        return Caster::from_cpp(*value, policy, cleanup);
    }
};

NAMESPACE_END(detail)
NAMESPACE_END(NB_NAMESPACE)
