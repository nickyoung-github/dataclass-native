// Conversions between Python objects and the types of dataclass_native/types.hpp, for nanobind bindings. Include it
// before any use of those types in a binding, as it converts Bytes (a std::vector) to bytes, not a list.
#pragma once

#include <algorithm>
#include <chrono>
#include <concepts>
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

    // Adds the native objects which a list holds, or nothing for each None, as those of the class among Ss of a tag
    template <class... Ss>
    void given_objects(Types<Ss...>, std::string_view tag, nanobind::handle list, std::vector<std::shared_ptr<void>>& to)
    {
        const auto add = [&]<class S>(std::type_identity<S>)
        {
            if (Reflect<S>::tag != tag)
                return;
            for (nanobind::handle object : list)
                to.push_back(object.is_none()
                                 ? nullptr
                                 : std::const_pointer_cast<S>(nanobind::cast<std::shared_ptr<const S>>(object)));
        };
        (add(std::type_identity<Ss>{}), ...);
    }

    // The native objects which tables hold, given as their capsules: shared is of those of the objects they share,
    // by tag, and given of the native objects which have been made of their rows, or None for each which has not.
    // None if the tables are not read, for whatever reason: that in Python says why, if it does not read them
    template <class T>
    nanobind::object from_arrow(nanobind::handle schema, nanobind::handle array, nanobind::dict shared,
                                nanobind::dict given)
    {
        std::vector<std::string> tags;
        tags.reserve(nanobind::len(shared) + nanobind::len(given));
        std::vector<std::vector<std::shared_ptr<void>>> objects;
        objects.reserve(nanobind::len(given));
        std::vector<arrow::SharedTable> tables;
        for (auto [tag, capsules] : shared)
        {
            tags.push_back(nanobind::cast<std::string>(tag));
            const auto pair = nanobind::borrow<nanobind::tuple>(capsules);
            tables.push_back({tags.back(), arrow_pointer<ArrowSchema>(pair[0].ptr(), "arrow_schema"),
                              arrow_pointer<ArrowArray>(pair[1].ptr(), "arrow_array")});
        }
        for (auto [tag, list] : given)
        {
            tags.push_back(nanobind::cast<std::string>(tag));
            given_objects(typename Reflect<T>::shared{}, tags.back(), list, objects.emplace_back());
            // Of the table of its class, if that is given too
            auto table = std::find_if(tables.begin(), tables.end(),
                                      [&](const arrow::SharedTable& held) { return held.tag == tags.back(); });
            if (table == tables.end())
                table = tables.insert(table, arrow::SharedTable{tags.back(), nullptr, nullptr});
            table->objects = objects.back();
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

// As a Mutable
template <typename T>
struct type_caster<dataclass_native::SharedMutable<T>>
{
    using Caster = make_caster<std::shared_ptr<T>>;
    NB_TYPE_CASTER(dataclass_native::SharedMutable<T>, Caster::Name)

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

// The descriptor which a field of a bound class is: it gets and sets the member of the object's native object, as
// the Python of dataclass_native._runtime._Field does, which it calls where the object has none. What it can, it
// reads from the struct itself and sets in it: the rest it leaves to nanobind, and to Python's converters.
namespace dataclass_native::python
{
    struct FieldObject;

    // Reads a member of a native object, as what Python is to have: or null, with an error
    using Getter = PyObject* (*)(PyObject* handle, const FieldObject& field);
    // Sets a member, and gives whether it did: it does not what it cannot itself convert, which is left to say why
    using Setter = bool (*)(PyObject* handle, PyObject* value, const FieldObject& field);
    // Whether a member is still what it is of a native object newly made: its default
    using Unset = bool (*)(PyObject* handle);

    struct FieldObject
    {
        PyObject_HEAD
        // Of the field
        PyObject* name;
        // The Python descriptor of the field, and what it has: any of which may be null
        PyObject* fallback;
        PyObject* fallback_get;
        PyObject* fallback_set;
        PyObject* fallback_default;
        PyObject* to_native;
        PyObject* from_native;
        // The members of the enum the field is of, in the order of its Reflect: or null
        PyObject* members;
        // The class of the struct which the field is by value, or is a tuple of: or null
        PyObject* wraps;
        // The native class, and what reads and sets its member: either of which is null, if nanobind is to
        PyTypeObject* native;
        Getter get;
        Setter set;
        // What the member is, of what is read or set without nanobind: else "other"
        const char* kind;
        // The field's default in Python, if a native object newly made already holds it: so that it need not be
        // set again. Compared by what it is: or by what it equals, if it is made anew for each object
        PyObject* fresh;
        bool made;
        Unset unset;
    };

    inline PyObject* handle_key()
    {
        static PyObject* key = PyUnicode_InternFromString("__native__");
        return key;
    }

    // The native object of a Python one: borrowed, or null with no error if it has none
    inline PyObject* handle_of(PyObject* obj)
    {
        PyObject* attributes = PyObject_GenericGetDict(obj, nullptr);
        if (!attributes)
        {
            PyErr_Clear();
            return nullptr;
        }
        // Which the object holds, so it outlives this
        PyObject* handle = PyDict_GetItemWithError(attributes, handle_key());
        Py_DECREF(attributes);
        if (!handle)
            PyErr_Clear();
        return handle;
    }

    // An object of a bound class, which holds a native object: as dataclass_native._runtime.wrap makes
    inline PyObject* wrap(PyObject* cls, PyObject* handle)
    {
        auto* type = reinterpret_cast<PyTypeObject*>(cls);
        PyObject* obj = type->tp_alloc(type, 0);
        PyObject* attributes = obj ? PyObject_GenericGetDict(obj, nullptr) : nullptr;
        const bool held = attributes && PyDict_SetItem(attributes, handle_key(), handle) == 0;
        Py_XDECREF(attributes);
        if (!held)
            Py_CLEAR(obj);
        return obj;
    }

    inline PyObject* field_get(PyObject* self, PyObject* obj, PyObject* type)
    {
        auto* field = reinterpret_cast<FieldObject*>(self);
        if (!obj)
        {
            // As the dataclass's own attribute: its default, if any
            if (!field->fallback_default)
            {
                PyErr_SetObject(PyExc_AttributeError, field->name);
                return nullptr;
            }
            return Py_NewRef(field->fallback_default);
        }

        PyObject* handle = handle_of(obj);
        if (!handle)
            // Made by pydantic, or of a subclass which is not bound: as the Python has it
            return PyObject_CallFunctionObjArgs(field->fallback_get, obj, type ? type : Py_None, nullptr);

        PyObject* value = field->get && Py_TYPE(handle) == field->native ? field->get(handle, *field)
                                                                         : PyObject_GetAttr(handle, field->name);
        if (!value || !field->from_native)
            return value;
        PyObject* converted = PyObject_Vectorcall(field->from_native, &value, 1, nullptr);
        Py_DECREF(value);
        return converted;
    }

    inline int field_set(PyObject* self, PyObject* obj, PyObject* value)
    {
        auto* field = reinterpret_cast<FieldObject*>(self);
        if (!value)
        {
            PyErr_SetString(PyExc_AttributeError, "__delete__");
            return -1;
        }

        PyObject* handle = handle_of(obj);
        if (!handle)
        {
            PyObject* set = PyObject_CallFunctionObjArgs(field->fallback_set, obj, value, nullptr);
            Py_XDECREF(set);
            return set ? 0 : -1;
        }

        // The default, of a field which holds it still: as all of an object being made are, so there is nothing
        // to set
        if (field->fresh && field->unset && Py_TYPE(handle) == field->native)
        {
            bool is_default = value == field->fresh;
            if (!is_default && field->made && Py_TYPE(value) == Py_TYPE(field->fresh))
            {
                const int equal = PyObject_RichCompareBool(value, field->fresh, Py_EQ);
                if (equal < 0)
                    PyErr_Clear();
                is_default = equal == 1;
            }
            if (is_default && field->unset(handle))
                return 0;
        }

        if (field->set && Py_TYPE(handle) == field->native && field->set(handle, value, *field))
            return 0;
        PyObject* converted =
            field->to_native ? PyObject_Vectorcall(field->to_native, &value, 1, nullptr) : Py_NewRef(value);
        const int result = converted ? PyObject_SetAttr(handle, field->name, converted) : -1;
        Py_XDECREF(converted);
        if (result < 0 && (PyErr_ExceptionMatches(PyExc_TypeError) || PyErr_ExceptionMatches(PyExc_ValueError)))
        {
            // A ValueError from bytes(), of ints which are not bytes. What Python says the value is not, is said
            PyObject* raised = PyErr_GetRaisedException();
            PyObject* of = PyObject_GetAttrString(raised, "value");
            PyObject* expected = of == value ? PyObject_GetAttrString(raised, "expected") : nullptr;
            PyErr_Clear();
            PyObject* qualname = PyType_GetQualName(Py_TYPE(obj));
            if (qualname && expected)
                PyErr_Format(PyExc_TypeError, "%U.%U cannot be %R, which is not %S", qualname, field->name, value,
                             expected);
            else if (qualname)
                PyErr_Format(PyExc_TypeError, "%U.%U cannot be %R", qualname, field->name, value);
            Py_XDECREF(qualname);
            Py_XDECREF(expected);
            Py_XDECREF(of);
            Py_DECREF(raised);
        }
        return result;
    }

    inline int field_traverse(PyObject* self, visitproc visit, void* arg)
    {
        auto* field = reinterpret_cast<FieldObject*>(self);
        Py_VISIT(field->fallback);
        Py_VISIT(field->fallback_get);
        Py_VISIT(field->fallback_set);
        Py_VISIT(field->fallback_default);
        Py_VISIT(field->to_native);
        Py_VISIT(field->from_native);
        Py_VISIT(field->members);
        Py_VISIT(field->wraps);
        Py_VISIT(field->fresh);
        Py_VISIT(Py_TYPE(self));
        return 0;
    }

    inline int field_clear(PyObject* self)
    {
        auto* field = reinterpret_cast<FieldObject*>(self);
        Py_CLEAR(field->fallback);
        Py_CLEAR(field->fallback_get);
        Py_CLEAR(field->fallback_set);
        Py_CLEAR(field->fallback_default);
        Py_CLEAR(field->to_native);
        Py_CLEAR(field->from_native);
        Py_CLEAR(field->members);
        Py_CLEAR(field->wraps);
        Py_CLEAR(field->fresh);
        return 0;
    }

    inline void field_dealloc(PyObject* self)
    {
        PyTypeObject* type = Py_TYPE(self);
        PyObject_GC_UnTrack(self);
        field_clear(self);
        Py_CLEAR(reinterpret_cast<FieldObject*>(self)->name);
        Py_XDECREF(reinterpret_cast<FieldObject*>(self)->native);
        type->tp_free(self);
        Py_DECREF(type);
    }

    inline PyObject* field_bound(PyObject* self, PyObject* arguments);

    inline PyTypeObject* field_type()
    {
        static PyTypeObject* type = []
        {
            static PyMethodDef methods[] = {
                {"bound", field_bound, METH_VARARGS,
                 "bound(field, missing, members, wraps, direct): this, for the Python descriptor of a class's field. "
                 "With the members of the enum the field is of, the class of the struct it is or is a tuple of, and "
                 "whether the elements of the container it is are read and set as they are: if it is each"},
                {nullptr, nullptr, 0, nullptr},
            };
            static PyMemberDef members[] = {
                {"kind", Py_T_STRING, offsetof(FieldObject, kind), Py_READONLY,
                 "What the member is, of what is read or set without nanobind: else other"},
                {"__name__", Py_T_OBJECT_EX, offsetof(FieldObject, name), Py_READONLY, nullptr},
                {nullptr, 0, 0, 0, nullptr},
            };
            static PyType_Slot slots[] = {
                {Py_tp_descr_get, reinterpret_cast<void*>(field_get)},
                {Py_tp_descr_set, reinterpret_cast<void*>(field_set)},
                {Py_tp_traverse, reinterpret_cast<void*>(field_traverse)},
                {Py_tp_clear, reinterpret_cast<void*>(field_clear)},
                {Py_tp_dealloc, reinterpret_cast<void*>(field_dealloc)},
                {Py_tp_methods, methods},
                {Py_tp_members, members},
                {0, nullptr},
            };
            static PyType_Spec spec{"dataclass_native.Field", sizeof(FieldObject), 0,
                                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_DISALLOW_INSTANTIATION, slots};
            return reinterpret_cast<PyTypeObject*>(PyType_FromSpec(&spec));
        }();
        return type;
    }

    // A descriptor of nothing but what it reads and sets: which bound() gives the rest
    inline PyObject* field_new(PyObject* name, PyTypeObject* native, Getter get, Setter set, const char* kind)
    {
        PyTypeObject* type = field_type();
        auto* field = type ? PyObject_GC_New(FieldObject, type) : nullptr;
        if (!field)
            return nullptr;
        field->name = Py_NewRef(name);
        field->fallback = field->fallback_get = field->fallback_set = field->fallback_default = nullptr;
        field->to_native = field->from_native = field->members = field->wraps = nullptr;
        field->native = reinterpret_cast<PyTypeObject*>(Py_NewRef(reinterpret_cast<PyObject*>(native)));
        field->get = get;
        field->set = set;
        field->kind = kind;
        field->fresh = nullptr;
        field->made = false;
        field->unset = nullptr;
        PyObject_GC_Track(reinterpret_cast<PyObject*>(field));
        return reinterpret_cast<PyObject*>(field);
    }

    // An attribute, held: or null if it is None
    inline bool field_attribute(PyObject* from, const char* name, PyObject*& held)
    {
        PyObject* value = PyObject_GetAttrString(from, name);
        if (!value)
            return false;
        if (value == Py_None)
            Py_CLEAR(value);
        held = value;
        return true;
    }

    inline PyObject* field_bound(PyObject* self, PyObject* arguments)
    {
        auto* prototype = reinterpret_cast<FieldObject*>(self);
        PyObject* fallback = nullptr;
        PyObject* missing = nullptr;
        PyObject* members = nullptr;
        PyObject* wraps = nullptr;
        int direct = 0;
        if (!PyArg_ParseTuple(arguments, "OOOOp", &fallback, &missing, &members, &wraps, &direct))
            return nullptr;
        if ((members != Py_None && !PyTuple_Check(members)) || (wraps != Py_None && !PyType_Check(wraps)))
        {
            PyErr_SetString(PyExc_TypeError, "members must be a tuple, and wraps a class: or None");
            return nullptr;
        }

        PyObject* made =
            field_new(prototype->name, prototype->native, prototype->get, prototype->set, prototype->kind);
        if (!made)
            return nullptr;
        auto* field = reinterpret_cast<FieldObject*>(made);
        field->fallback = Py_NewRef(fallback);
        field->unset = prototype->unset;
        // What the runtime found a native object newly made to hold: nothing, of a runtime before it looked
        if (PyObject* fresh = PyObject_GetAttrString(fallback, "fresh"); !fresh)
            PyErr_Clear();
        else if (fresh == missing)
            Py_DECREF(fresh);
        else
        {
            field->fresh = fresh;
            PyObject* each = PyObject_GetAttrString(fallback, "made");
            field->made = each && PyObject_IsTrue(each) == 1;
            Py_XDECREF(each);
            PyErr_Clear();
        }
        // A default which is None is one: only what is missing is not
        PyObject* held = PyObject_GetAttrString(fallback, "default");
        field->fallback_default = held == missing ? (Py_XDECREF(held), nullptr) : held;
        if (!held || !field_attribute(fallback, "__get__", field->fallback_get) ||
            !field_attribute(fallback, "__set__", field->fallback_set) ||
            !field_attribute(fallback, "to_native", field->to_native) ||
            !field_attribute(fallback, "from_native", field->from_native))
        {
            Py_DECREF(made);
            return nullptr;
        }

        // What reads and sets it without nanobind needs what it was not told: else nanobind does, and Python
        // converts. What is read so is what Python is to have, so is not converted
        const std::string_view kind = prototype->kind;
        const bool told = kind == "enum"                         ? members != Py_None
                          : kind == "struct" || kind == "structs" ? wraps != Py_None
                          : kind == "tuple" || kind == "set" || kind == "map" ? direct != 0
                                                                              : true;
        if (!told)
            field->get = nullptr, field->set = nullptr;
        else if (kind == "enum")
            field->members = Py_NewRef(members);
        else if (kind == "struct" || kind == "structs")
            field->wraps = Py_NewRef(wraps);
        if (field->get && kind != "plain")
            Py_CLEAR(field->from_native);
        // What Python converts before it is set, it also checks: so a plain member is then set by it alone
        if (kind == "plain" && field->to_native)
            field->set = nullptr;
        return made;
    }

    // Takes what nanobind itself would for a type, giving whether it did
    template <class V>
    bool taken(PyObject* from, V& value)
    {
        nanobind::detail::make_caster<V> caster;
        if (!caster.from_python(from, static_cast<std::uint8_t>(nanobind::detail::cast_flags::convert), nullptr))
        {
            PyErr_Clear();
            return false;
        }
        value = caster.operator nanobind::detail::cast_t<V>();
        return true;
    }

    // What Python has of a value which is read by its caster alone
    template <class V>
    PyObject* given(const V& value)
    {
        return nanobind::detail::make_caster<V>::from_cpp(value, nanobind::rv_policy::copy, nullptr).ptr();
    }

    // Whether a member is read by its caster alone, which needs nothing of nanobind's to keep what it reads alive
    template <class M>
    constexpr bool plain = std::is_arithmetic_v<M>;
    template <>
    inline constexpr bool plain<std::string> = true;
    template <>
    inline constexpr bool plain<Bytes> = true;
    template <>
    inline constexpr bool plain<Date> = true;
    template <>
    inline constexpr bool plain<TimeOfDay> = true;
    template <>
    inline constexpr bool plain<DateTime> = true;
    template <>
    inline constexpr bool plain<NaiveDateTime> = true;
    template <>
    inline constexpr bool plain<TimeDelta> = true;
    template <>
    inline constexpr bool plain<Uuid> = true;
    template <int Places>
    constexpr bool plain<Decimal<Places>> = true;
    template <class T, std::size_t N, bool W>
    constexpr bool plain<Array<T, N, W>> = true;
    template <class M>
    constexpr bool plain<std::optional<M>> = plain<M>;

    // What a member is, or may be: itself, or what it is an optional of
    template <class M>
    struct Held
    {
        using type = M;
    };

    template <class M>
    struct Held<std::optional<M>>
    {
        using type = M;
    };

    // Which kind of member each is, of those read or set without nanobind
    template <class M>
    constexpr bool is_enum = Enum<typename Held<M>::type>;

    template <class M>
    constexpr bool is_tuple = false;
    template <class E>
    constexpr bool is_tuple<std::vector<E>> = plain<E>;

    template <class M>
    constexpr bool is_set = false;
    template <class E>
    constexpr bool is_set<std::set<E>> = plain<E>;

    template <class M>
    constexpr bool is_map = false;
    template <class K, class V>
    constexpr bool is_map<std::map<K, V>> = plain<K> && plain<V>;

    // A struct held by value, in line or not
    template <class M>
    constexpr bool is_struct = Struct<M>;
    template <class S>
    constexpr bool is_struct<Indirect<S>> = Struct<S>;

    template <class M>
    struct StructOf
    {
        using type = M;
    };

    template <class S>
    struct StructOf<Indirect<S>>
    {
        using type = S;
    };

    template <class M>
    constexpr bool is_structs = false;
    template <class S>
    constexpr bool is_structs<std::vector<S>> = Struct<S>;

    // The type of the field of a struct which is at an index of its Reflect, and that member of a native object
    template <class T, std::size_t I>
    using FieldType = typename arrow::detail::MemberOf<
        std::remove_cvref_t<std::tuple_element_t<I, std::remove_const_t<decltype(Reflect<T>::fields)>>>>::type;

    template <class T, std::size_t I>
    auto& member_of(PyObject* handle)
    {
        return nanobind::inst_ptr<T>(handle)->*std::get<I>(Reflect<T>::fields).member;
    }

    // Reads a member which may be None with read, and sets it with set unless it is to be None
    template <class M, class Read>
    PyObject* read_held(const M& member, const Read& read)
    {
        if constexpr (requires { member.has_value(); })
            return member ? read(*member) : Py_NewRef(Py_None);
        else
            return read(member);
    }

    template <class M, class Set>
    bool set_held(M& member, PyObject* value, const Set& set)
    {
        if constexpr (requires { member.has_value(); })
            if (value == Py_None)
            {
                member = std::nullopt;
                return true;
            }
        typename Held<M>::type made;
        if (!set(made))
            return false;
        member = std::move(made);
        return true;
    }

    template <class T, std::size_t I>
    PyObject* get_plain(PyObject* handle, const FieldObject&)
    {
        return given(member_of<T, I>(handle));
    }

    template <class T, std::size_t I>
    bool set_plain(PyObject* handle, PyObject* value, const FieldObject&)
    {
        return taken(value, member_of<T, I>(handle));
    }

    // An enum's member, which the field has in the order of its Reflect: set from that, as one given as its value
    // is left to Python
    template <class T, std::size_t I>
    PyObject* get_enum(PyObject* handle, const FieldObject& field)
    {
        return read_held(member_of<T, I>(handle),
                         [&]<class E>(E value) -> PyObject*
                         {
                             Py_ssize_t index = 0;
                             for (const auto& member : Reflect<E>::members)
                             {
                                 if (member.value == value && index < PyTuple_GET_SIZE(field.members))
                                     return Py_NewRef(PyTuple_GET_ITEM(field.members, index));
                                 ++index;
                             }
                             PyErr_Format(PyExc_ValueError, "%s has no such member",
                                          std::string(Reflect<E>::name).c_str());
                             return nullptr;
                         });
    }

    template <class T, std::size_t I>
    bool set_enum(PyObject* handle, PyObject* value, const FieldObject& field)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class E>(E& made)
                        {
                            const auto& described = Reflect<E>::members;
                            const auto count = std::min(static_cast<std::size_t>(PyTuple_GET_SIZE(field.members)),
                                                        described.size());
                            for (std::size_t index = 0; index != count; ++index)
                                if (PyTuple_GET_ITEM(field.members, static_cast<Py_ssize_t>(index)) == value)
                                {
                                    made = described[index].value;
                                    return true;
                                }
                            return false;
                        });
    }

    // A tuple, which nanobind would read as a list for Python to make one of: set from a tuple alone
    template <class T, std::size_t I>
    PyObject* get_tuple(PyObject* handle, const FieldObject&)
    {
        return read_held(member_of<T, I>(handle),
                         []<class E>(const std::vector<E>& elements) -> PyObject*
                         {
                             PyObject* made = PyTuple_New(static_cast<Py_ssize_t>(elements.size()));
                             for (std::size_t index = 0; made && index != elements.size(); ++index)
                             {
                                 const E& element = elements[index];
                                 if (PyObject* item = given(element))
                                     PyTuple_SET_ITEM(made, static_cast<Py_ssize_t>(index), item);
                                 else
                                     Py_CLEAR(made);
                             }
                             return made;
                         });
    }

    template <class T, std::size_t I>
    bool set_tuple(PyObject* handle, PyObject* value, const FieldObject&)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class E>(std::vector<E>& made)
                        {
                            if (!PyTuple_CheckExact(value))
                                return false;
                            const Py_ssize_t count = PyTuple_GET_SIZE(value);
                            made.reserve(static_cast<std::size_t>(count));
                            for (Py_ssize_t index = 0; index != count; ++index)
                            {
                                E element{};
                                if (!taken(PyTuple_GET_ITEM(value, index), element))
                                    return false;
                                made.push_back(std::move(element));
                            }
                            return true;
                        });
    }

    // A frozenset, which nanobind would read as a set: set from a frozenset alone
    template <class T, std::size_t I>
    PyObject* get_set(PyObject* handle, const FieldObject&)
    {
        return read_held(member_of<T, I>(handle),
                         []<class E>(const std::set<E>& elements) -> PyObject*
                         {
                             PyObject* made = PyFrozenSet_New(nullptr);
                             for (const E& element : elements)
                             {
                                 PyObject* item = made ? given(element) : nullptr;
                                 if (!item || PySet_Add(made, item) < 0)
                                     Py_CLEAR(made);
                                 Py_XDECREF(item);
                             }
                             return made;
                         });
    }

    template <class T, std::size_t I>
    bool set_set(PyObject* handle, PyObject* value, const FieldObject&)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class E>(std::set<E>& made)
                        {
                            PyObject* items = PyFrozenSet_CheckExact(value) ? PyObject_GetIter(value) : nullptr;
                            bool all = items != nullptr;
                            while (all)
                            {
                                PyObject* item = PyIter_Next(items);
                                if (!item)
                                    break;
                                E element{};
                                all = taken(item, element);
                                Py_DECREF(item);
                                if (all)
                                    made.insert(std::move(element));
                            }
                            Py_XDECREF(items);
                            return all;
                        });
    }

    // A Mapping, set from a dict alone: nanobind reads it as one
    template <class T, std::size_t I>
    bool set_map(PyObject* handle, PyObject* value, const FieldObject&)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class K, class V>(std::map<K, V>& made)
                        {
                            if (!PyDict_CheckExact(value))
                                return false;
                            Py_ssize_t at = 0;
                            PyObject* key = nullptr;
                            PyObject* item = nullptr;
                            while (PyDict_Next(value, &at, &key, &item))
                            {
                                K taken_key{};
                                V taken_item{};
                                if (!taken(key, taken_key) || !taken(item, taken_item))
                                    return false;
                                made.insert_or_assign(std::move(taken_key), std::move(taken_item));
                            }
                            return true;
                        });
    }

    // The struct which an object of a class holds, if it is exactly of the class and holds one: else null
    template <class S>
    const S* struct_of(PyObject* value, PyObject* cls)
    {
        if (reinterpret_cast<PyObject*>(Py_TYPE(value)) != cls)
            return nullptr;
        PyObject* held = handle_of(value);
        return held && reinterpret_cast<PyObject*>(Py_TYPE(held)) == nanobind::type<S>().ptr()
                   ? nanobind::inst_ptr<S>(held)
                   : nullptr;
    }

    // A struct held by value: read by nanobind, as a view or a copy, and made an object of its class here. Set
    // from an object of exactly its class, which is copied
    template <class T, std::size_t I>
    PyObject* get_struct(PyObject* handle, const FieldObject& field)
    {
        PyObject* value = PyObject_GetAttr(handle, field.name);
        if (!value || value == Py_None)
            return value;
        PyObject* wrapped = wrap(field.wraps, value);
        Py_DECREF(value);
        return wrapped;
    }

    template <class T, std::size_t I>
    bool set_struct(PyObject* handle, PyObject* value, const FieldObject& field)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class M>(M& made)
                        {
                            const auto* held = struct_of<typename StructOf<M>::type>(value, field.wraps);
                            if (held)
                                made = M(*held);
                            return held != nullptr;
                        });
    }

    // A tuple of structs held by value: read by nanobind and Python, and set from a tuple of objects of exactly
    // their class
    template <class T, std::size_t I>
    bool set_structs(PyObject* handle, PyObject* value, const FieldObject& field)
    {
        return set_held(member_of<T, I>(handle), value,
                        [&]<class S>(std::vector<S>& made)
                        {
                            if (!PyTuple_CheckExact(value))
                                return false;
                            const Py_ssize_t count = PyTuple_GET_SIZE(value);
                            made.reserve(static_cast<std::size_t>(count));
                            for (Py_ssize_t index = 0; index != count; ++index)
                            {
                                const S* held = struct_of<S>(PyTuple_GET_ITEM(value, index), field.wraps);
                                if (!held)
                                    return false;
                                made.push_back(*held);
                            }
                            return true;
                        });
    }

    // Makes an object of a bound class, with its native object: as the Python __new__ which it is in place of, and
    // which it calls for a subclass, which is not of its native class. Its state is the class, the native class and
    // that __new__
    inline PyObject* object_new(PyObject* state, PyObject* const* arguments, Py_ssize_t count, PyObject* names)
    {
        auto* type = reinterpret_cast<PyTypeObject*>(PyTuple_GET_ITEM(state, 0));
        if (count < 1 || arguments[0] != reinterpret_cast<PyObject*>(type) || (type->tp_flags & Py_TPFLAGS_IS_ABSTRACT))
            return PyObject_Vectorcall(PyTuple_GET_ITEM(state, 2), arguments, static_cast<std::size_t>(count), names);

        PyObject* obj = type->tp_alloc(type, 0);
        PyObject* handle = obj ? PyObject_Vectorcall(PyTuple_GET_ITEM(state, 1), nullptr, 0, nullptr) : nullptr;
        PyObject* attributes = handle ? PyObject_GenericGetDict(obj, nullptr) : nullptr;
        const bool held = attributes && PyDict_SetItem(attributes, handle_key(), handle) == 0;
        Py_XDECREF(attributes);
        Py_XDECREF(handle);
        if (!held)
            Py_CLEAR(obj);
        return obj;
    }

    // maker(cls, native, new): the __new__ of a bound class
    inline PyObject* object_maker(PyObject*, PyObject* arguments)
    {
        static PyMethodDef made{"__new__", reinterpret_cast<PyCFunction>(reinterpret_cast<void (*)()>(object_new)),
                                METH_FASTCALL | METH_KEYWORDS, nullptr};
        if (PyTuple_GET_SIZE(arguments) != 3 || !PyType_Check(PyTuple_GET_ITEM(arguments, 0)))
        {
            PyErr_SetString(PyExc_TypeError, "maker(cls, native, new)");
            return nullptr;
        }
        return PyCFunction_New(&made, arguments);
    }

    inline nanobind::object maker()
    {
        static PyMethodDef definition{"maker", object_maker, METH_VARARGS, nullptr};
        return nanobind::steal(PyCFunction_New(&definition, nullptr));
    }

    // Whether a member is what it is of a struct newly made
    template <class T, std::size_t I>
    bool unset(PyObject* handle)
    {
        static const T fresh{};
        return member_of<T, I>(handle) == fresh.*std::get<I>(Reflect<T>::fields).member;
    }

    // By name, the descriptor of each field of a struct: for dataclass_native._runtime to bind to its class
    template <class T>
    nanobind::dict fields()
    {
        nanobind::dict result;
        auto* native = reinterpret_cast<PyTypeObject*>(nanobind::type<T>().ptr());
        const auto add = [&]<std::size_t I>(std::integral_constant<std::size_t, I>)
        {
            using M = FieldType<T, I>;
            using H = typename Held<M>::type;
            const std::string_view name = std::get<I>(Reflect<T>::fields).name;
            const nanobind::str key(name.data(), name.size());
            PyObject* field = nullptr;
            if constexpr (plain<M>)
                field = field_new(key.ptr(), native, &get_plain<T, I>, &set_plain<T, I>, "plain");
            else if constexpr (is_enum<M>)
                field = field_new(key.ptr(), native, &get_enum<T, I>, &set_enum<T, I>, "enum");
            else if constexpr (is_tuple<H>)
                field = field_new(key.ptr(), native, &get_tuple<T, I>, &set_tuple<T, I>, "tuple");
            else if constexpr (is_set<H>)
                field = field_new(key.ptr(), native, &get_set<T, I>, &set_set<T, I>, "set");
            else if constexpr (is_map<H>)
                field = field_new(key.ptr(), native, nullptr, &set_map<T, I>, "map");
            else if constexpr (is_struct<H>)
                field = field_new(key.ptr(), native, &get_struct<T, I>, &set_struct<T, I>, "struct");
            else if constexpr (is_structs<H>)
                field = field_new(key.ptr(), native, nullptr, &set_structs<T, I>, "structs");
            else
                field = field_new(key.ptr(), native, nullptr, nullptr, "other");
            if (!field)
                throw nanobind::python_error();
            if constexpr (std::equality_comparable<M>)
                reinterpret_cast<FieldObject*>(field)->unset = &unset<T, I>;
            result[key] = nanobind::steal(field);
        };
        [&]<std::size_t... I>(std::index_sequence<I...>)
        {
            (add(std::integral_constant<std::size_t, I>{}), ...);
        }(std::make_index_sequence<std::tuple_size_v<std::remove_const_t<decltype(Reflect<T>::fields)>>>{});
        return result;
    }
} // namespace dataclass_native::python
