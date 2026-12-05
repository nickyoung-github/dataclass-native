//! What reads, sets and makes Python's objects of the bound classes without Python: the descriptor of each field,
//! which an extension gives as its `__fields__`, and what makes an object, its `__maker__`. As those of C++ are,
//! by dataclass_native/python.hpp: dataclass_native._runtime binds either alike.

use crate::python::{Changing, Frozen, Native};
use pyo3::exceptions::{PyAttributeError, PyOverflowError, PyTypeError, PyValueError};
use pyo3::prelude::*;
use pyo3::types::{PyCFunction, PyDict, PyString, PyTuple, PyType};
use pyo3::{ffi, intern, PyTraverseError, PyVisit};
use std::sync::{Arc, OnceLock};

/// What a field is told by dataclass_native._runtime, of what it could not know: with which a value is made as
/// Python is to have it, not as Python would convert it
pub struct Told<'a, 'py> {
    /// The members of the enum the field is of, in their order
    pub members: Option<&'a Bound<'py, PyTuple>>,
    /// The class of the struct which the field is by value, or is a tuple of
    pub wraps: Option<&'a Bound<'py, PyType>>,
    /// Whether what a container holds is as Python has it
    pub direct: bool,
}

impl<'py> Told<'_, 'py> {
    /// The member of the enum which is at a place among them
    pub fn member(&self, at: Option<usize>) -> PyResult<Option<Bound<'py, PyAny>>> {
        match (self.members, at) {
            (Some(members), Some(at)) => members.get_item(at).map(Some),
            _ => Ok(None),
        }
    }

    /// The place of a member of the enum: not of its value, which Python is left to find the member of
    pub fn place(&self, value: &Bound<'py, PyAny>) -> Option<usize> {
        self.members?.iter().position(|member| member.is(value))
    }

    /// An object of the class which the field is of, holding a native object
    pub fn wrapped(&self, handle: Bound<'py, PyAny>) -> PyResult<Option<Bound<'py, PyAny>>> {
        self.wraps.map(|class| instance(class, &handle)).transpose()
    }

    /// The native object of an object of exactly the class which the field is of, if it has one
    pub fn unwrapped(&self, value: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
        self.wraps.filter(|class| value.get_type().is(*class)).and_then(|_| handle_of(value))
    }
}

/// The native object of a Python one, if it has one
fn handle_of<'py>(obj: &Bound<'py, PyAny>) -> Option<Bound<'py, PyAny>> {
    let py = obj.py();
    let attributes = unsafe {
        let attributes = ffi::PyObject_GenericGetDict(obj.as_ptr(), std::ptr::null_mut());
        if attributes.is_null() {
            ffi::PyErr_Clear();
            return None;
        }
        Bound::from_owned_ptr(py, attributes).cast_into_unchecked::<PyDict>()
    };
    attributes.get_item(intern!(py, "__native__")).ok().flatten()
}

/// An object of a bound class, which holds a native object: as dataclass_native._runtime.wrap makes
fn instance<'py>(class: &Bound<'py, PyType>, handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
    let py = class.py();
    let (obj, attributes) = unsafe {
        let obj = Bound::from_owned_ptr_or_err(py, ffi::PyType_GenericAlloc(class.as_type_ptr(), 0))?;
        let attributes = ffi::PyObject_GenericGetDict(obj.as_ptr(), std::ptr::null_mut());
        (obj, Bound::from_owned_ptr_or_err(py, attributes)?.cast_into_unchecked::<PyDict>())
    };
    attributes.set_item(intern!(py, "__native__"), handle)?;
    Ok(obj)
}

/// What reads and sets a field of a native object, of the class it is of
trait Member: Send + Sync {
    /// As the extension gives it
    fn get<'py>(&self, handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>>;

    /// As Python is to have it, if that can be made with what was told
    fn give<'py>(&self, handle: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>>;

    /// From what the extension is given
    fn set(&self, handle: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()>;

    /// Whether the field is still what it is of a struct newly made: its default
    fn unset(&self, handle: &Bound<'_, PyAny>) -> PyResult<bool>;

    /// From what Python has, if it can be taken with what was told: giving whether it was
    fn take<'py>(&self, handle: &Bound<'py, PyAny>, value: &Bound<'py, PyAny>, told: &Told<'_, 'py>)
        -> PyResult<bool>;
}

/// A field of a frozen struct
struct OfFrozen<T, M> {
    read: fn(&T) -> &M,
    written: fn(&mut T) -> &mut M,
    /// A struct newly made, which is made when first needed
    fresh: OnceLock<T>,
}

impl<T: Frozen + Default, M: Native + PartialEq + 'static> Member for OfFrozen<T, M> {
    fn unset(&self, handle: &Bound<'_, PyAny>) -> PyResult<bool> {
        Ok((self.read)(&*T::unwrap(handle)?) == (self.read)(self.fresh.get_or_init(T::default)))
    }

    fn get<'py>(&self, handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        (self.read)(&*T::unwrap(handle)?).to_native(handle.py())
    }

    fn give<'py>(&self, handle: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        (self.read)(&*T::unwrap(handle)?).to_python(handle.py(), told)
    }

    fn set(&self, handle: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        // Read before the struct is written to, as it may be of the struct itself
        let value = M::from_native(value)?;
        T::write(handle, |held| *(self.written)(held) = value)
    }

    fn take<'py>(
        &self,
        handle: &Bound<'py, PyAny>,
        value: &Bound<'py, PyAny>,
        told: &Told<'_, 'py>,
    ) -> PyResult<bool> {
        let Some(value) = M::from_python(value, told)? else { return Ok(false) };
        T::write(handle, |held| *(self.written)(held) = value)?;
        Ok(true)
    }
}

/// A field of a frozen struct which is itself one: read where it is, not copied
struct Within<T, M>(OfFrozen<T, M>);

impl<T: Frozen + Default, M: Frozen + Native + PartialEq> Member for Within<T, M> {
    fn unset(&self, handle: &Bound<'_, PyAny>) -> PyResult<bool> {
        self.0.unset(handle)
    }

    fn get<'py>(&self, handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        M::wrap(handle.py(), T::unwrap(handle)?.member(self.0.read))
    }

    fn give<'py>(&self, handle: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        if told.wraps.is_none() {
            return Ok(None);
        }
        told.wrapped(self.get(handle)?)
    }

    fn set(&self, handle: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        self.0.set(handle, value)
    }

    fn take<'py>(
        &self,
        handle: &Bound<'py, PyAny>,
        value: &Bound<'py, PyAny>,
        told: &Told<'_, 'py>,
    ) -> PyResult<bool> {
        self.0.take(handle, value, told)
    }
}

/// A field of a struct which is not frozen
struct OfChanging<T, M> {
    read: fn(&T) -> &M,
    written: fn(&mut T) -> &mut M,
    fresh: OnceLock<T>,
}

impl<T: Changing + Default + Send + Sync + 'static, M: Native + PartialEq + 'static> Member for OfChanging<T, M> {
    fn unset(&self, handle: &Bound<'_, PyAny>) -> PyResult<bool> {
        Ok((self.read)(&T::unwrap(handle)?.read()) == (self.read)(self.fresh.get_or_init(T::default)))
    }

    fn get<'py>(&self, handle: &Bound<'py, PyAny>) -> PyResult<Bound<'py, PyAny>> {
        (self.read)(&T::unwrap(handle)?.read()).to_native(handle.py())
    }

    fn give<'py>(&self, handle: &Bound<'py, PyAny>, told: &Told<'_, 'py>) -> PyResult<Option<Bound<'py, PyAny>>> {
        (self.read)(&T::unwrap(handle)?.read()).to_python(handle.py(), told)
    }

    fn set(&self, handle: &Bound<'_, PyAny>, value: &Bound<'_, PyAny>) -> PyResult<()> {
        let value = M::from_native(value)?;
        *(self.written)(&mut T::unwrap(handle)?.write()) = value;
        Ok(())
    }

    fn take<'py>(
        &self,
        handle: &Bound<'py, PyAny>,
        value: &Bound<'py, PyAny>,
        told: &Told<'_, 'py>,
    ) -> PyResult<bool> {
        let Some(value) = M::from_python(value, told)? else { return Ok(false) };
        *(self.written)(&mut T::unwrap(handle)?.write()) = value;
        Ok(true)
    }
}

/// The descriptors of a native class's fields, by name: what an extension's `__fields__` has for it
pub struct Fields<'py> {
    native: Bound<'py, PyType>,
    fields: Bound<'py, PyDict>,
}

impl<'py> Fields<'py> {
    pub fn new(native: Bound<'py, PyType>) -> Self {
        let fields = PyDict::new(native.py());
        Self { native, fields }
    }

    pub fn into_dict(self) -> Bound<'py, PyDict> {
        self.fields
    }

    fn add(&self, name: &str, member: impl Member + 'static) -> PyResult<()> {
        let py = self.native.py();
        let field = Field {
            name: PyString::intern(py, name).unbind(),
            native: self.native.clone().unbind(),
            member: Arc::new(member),
            bound: None,
        };
        self.fields.set_item(name, Bound::new(py, field)?)
    }

    /// A field of a frozen struct, by what gives it of one
    pub fn frozen<T: Frozen + Default, M: Native + PartialEq + 'static>(
        &self,
        name: &str,
        read: fn(&T) -> &M,
        written: fn(&mut T) -> &mut M,
    ) -> PyResult<()> {
        self.add(name, OfFrozen { read, written, fresh: OnceLock::new() })
    }

    /// A field of a frozen struct which is itself a frozen struct
    pub fn within<T: Frozen + Default, M: Frozen + Native + PartialEq>(
        &self,
        name: &str,
        read: fn(&T) -> &M,
        written: fn(&mut T) -> &mut M,
    ) -> PyResult<()> {
        self.add(name, Within(OfFrozen { read, written, fresh: OnceLock::new() }))
    }

    /// A field of a struct which is not frozen
    pub fn changing<T: Changing + Default + Send + Sync + 'static, M: Native + PartialEq + 'static>(
        &self,
        name: &str,
        read: fn(&T) -> &M,
        written: fn(&mut T) -> &mut M,
    ) -> PyResult<()> {
        self.add(name, OfChanging { read, written, fresh: OnceLock::new() })
    }
}

/// What bound() gave a field: the Python descriptor it is in place of, with what that has, and what it was told
struct Bound_ {
    fallback: Py<PyAny>,
    default: Option<Py<PyAny>>,
    to_native: Option<Py<PyAny>>,
    from_native: Option<Py<PyAny>>,
    members: Option<Py<PyTuple>>,
    wraps: Option<Py<PyType>>,
    direct: bool,
    /// The field's default in Python, if a native object newly made already holds it: so that it need not be set
    /// again. Told by what it is: or by what it equals, if it is made anew for each object
    fresh: Option<Py<PyAny>>,
    made: bool,
}

/// The descriptor of a field of a bound class: reads and sets the member of the native object of an instance
#[pyclass(frozen, module = "dataclass_native", name = "Field")]
pub struct Field {
    name: Py<PyString>,
    native: Py<PyType>,
    member: Arc<dyn Member>,
    bound: Option<Bound_>,
}

/// An attribute, or None if it is
fn held(from: &Bound<'_, PyAny>, name: &str) -> PyResult<Option<Py<PyAny>>> {
    let value = from.getattr(name)?;
    Ok((!value.is_none()).then(|| value.unbind()))
}

#[pymethods]
impl Field {
    /// A descriptor as this, in place of the Python one of the field: which it is as, for what has no native
    /// object. The rest is what it is told, by which it need not call Python's converters
    fn bound<'py>(
        &self,
        py: Python<'py>,
        fallback: Bound<'py, PyAny>,
        missing: Bound<'py, PyAny>,
        members: Option<Bound<'py, PyTuple>>,
        wraps: Option<Bound<'py, PyType>>,
        direct: bool,
    ) -> PyResult<Field> {
        let default = fallback.getattr("default")?;
        // What the runtime found a native object newly made to hold: nothing, of a runtime before it looked
        let fresh = fallback.getattr("fresh").ok().filter(|fresh| !fresh.is(&missing));
        let made = fallback.getattr("made").is_ok_and(|made| made.is_truthy().unwrap_or(false));
        Ok(Field {
            name: self.name.clone_ref(py),
            native: self.native.clone_ref(py),
            member: Arc::clone(&self.member),
            bound: Some(Bound_ {
                // A default which is None is one: only what is missing is not
                default: (!default.is(&missing)).then(|| default.unbind()),
                to_native: held(&fallback, "to_native")?,
                from_native: held(&fallback, "from_native")?,
                fallback: fallback.unbind(),
                members: members.map(Bound::unbind),
                wraps: wraps.map(Bound::unbind),
                direct,
                made: made && fresh.is_some(),
                fresh: fresh.map(Bound::unbind),
            }),
        })
    }

    fn __get__<'py>(
        &self,
        py: Python<'py>,
        obj: Option<&Bound<'py, PyAny>>,
        owner: Option<&Bound<'py, PyAny>>,
    ) -> PyResult<Bound<'py, PyAny>> {
        let bound = self.bound.as_ref();
        let Some(obj) = obj else {
            // As the dataclass's own attribute: its default, if any
            return match bound.and_then(|bound| bound.default.as_ref()) {
                Some(default) => Ok(default.bind(py).clone()),
                None => Err(PyAttributeError::new_err(self.name.clone_ref(py))),
            };
        };
        let Some(bound) = bound else { return Err(PyAttributeError::new_err(self.name.clone_ref(py))) };
        let Some(handle) = handle_of(obj) else {
            // Made by pydantic, or of a subclass which is not bound: as the Python has it
            return bound.fallback.bind(py).call_method1(intern!(py, "__get__"), (obj, owner));
        };

        let from_native = bound.from_native.as_ref().map(|convert| convert.bind(py));
        let value = if !handle.get_type().is(&self.native) {
            handle.getattr(&self.name)?
        } else if from_native.is_none() {
            return self.member.get(&handle);
        } else {
            match self.member.give(&handle, &bound.told(py))? {
                Some(given) => return Ok(given),
                None => self.member.get(&handle)?,
            }
        };
        match from_native {
            Some(convert) => convert.call1((value,)),
            None => Ok(value),
        }
    }

    fn __set__<'py>(&self, py: Python<'py>, obj: &Bound<'py, PyAny>, value: &Bound<'py, PyAny>) -> PyResult<()> {
        let Some(bound) = self.bound.as_ref() else { return Err(PyAttributeError::new_err(self.name.clone_ref(py))) };
        let Some(handle) = handle_of(obj) else {
            return bound.fallback.bind(py).call_method1(intern!(py, "__set__"), (obj, value)).map(drop);
        };

        let of_native = handle.get_type().is(&self.native);
        // The default, of a field which holds it still: as all of an object being made are, so there is nothing
        // to set
        if let Some(fresh) = bound.fresh.as_ref().map(|fresh| fresh.bind(py)).filter(|_| of_native) {
            let equal = || value.get_type().is(&fresh.get_type()) && value.eq(fresh).unwrap_or(false);
            if (value.is(fresh) || (bound.made && equal())) && self.member.unset(&handle).unwrap_or(false) {
                return Ok(());
            }
        }
        let set = || -> PyResult<()> {
            let Some(to_native) = bound.to_native.as_ref() else {
                return if of_native { self.member.set(&handle, value) } else { handle.setattr(&self.name, value) };
            };
            // What it does not itself take, Python converts: and says why it cannot be, if it cannot
            if of_native && self.member.take(&handle, value, &bound.told(py)).unwrap_or(false) {
                return Ok(());
            }
            let converted = to_native.bind(py).call1((value,))?;
            if of_native {
                self.member.set(&handle, &converted)
            } else {
                handle.setattr(&self.name, converted)
            }
        };
        set().map_err(|error| {
            // A ValueError from bytes(), of ints which are not bytes: and an OverflowError of an int
            let rejected = error.is_instance_of::<PyTypeError>(py)
                || error.is_instance_of::<PyValueError>(py)
                || error.is_instance_of::<PyOverflowError>(py);
            match (rejected, obj.get_type().qualname(), value.repr()) {
                (true, Ok(class), Ok(given)) => {
                    // What Python says the value is not, is said
                    let raised = error.value(py);
                    let expected = raised.getattr("value").ok().filter(|of| of.is(value));
                    let why = expected
                        .and_then(|_| raised.getattr("expected").ok())
                        .map(|expected| format!(", which is not {expected}"))
                        .unwrap_or_default();
                    PyTypeError::new_err(format!("{class}.{} cannot be {given}{why}", self.name.bind(py)))
                }
                _ => error,
            }
        })
    }

    fn __delete__(&self, _obj: &Bound<'_, PyAny>) -> PyResult<()> {
        Err(PyAttributeError::new_err("__delete__"))
    }

    fn __traverse__(&self, visit: PyVisit<'_>) -> Result<(), PyTraverseError> {
        visit.call(&self.native)?;
        if let Some(bound) = &self.bound {
            visit.call(&bound.fallback)?;
            for held in [&bound.default, &bound.to_native, &bound.from_native, &bound.fresh].into_iter().flatten() {
                visit.call(held)?;
            }
            if let Some(members) = &bound.members {
                visit.call(members)?;
            }
            if let Some(wraps) = &bound.wraps {
                visit.call(wraps)?;
            }
        }
        Ok(())
    }
}

impl Bound_ {
    fn told<'a, 'py>(&'a self, py: Python<'py>) -> Told<'a, 'py> {
        Told {
            members: self.members.as_ref().map(|members| members.bind(py)),
            wraps: self.wraps.as_ref().map(|wraps| wraps.bind(py)),
            direct: self.direct,
        }
    }
}

/// What an extension's `__maker__` is: maker(cls, native, new) gives the `__new__` of a bound class, which makes an
/// object with its native object. As the Python `__new__` which it is in place of, and which it calls for a
/// subclass: which is not of its native class
pub fn maker(py: Python<'_>) -> PyResult<Bound<'_, PyCFunction>> {
    PyCFunction::new_closure(py, Some(c"maker"), None, |given: &Bound<'_, PyTuple>, _: Option<&Bound<'_, PyDict>>| {
        let (class, native, new): (Bound<'_, PyType>, Bound<'_, PyAny>, Bound<'_, PyAny>) = given.extract()?;
        let (class, native, new) = (class.unbind(), native.unbind(), new.unbind());
        let made = move |taken: &Bound<'_, PyTuple>, named: Option<&Bound<'_, PyDict>>| -> PyResult<Py<PyAny>> {
            let py = taken.py();
            let class = class.bind(py);
            let is_abstract = unsafe { ffi::PyType_GetFlags(class.as_type_ptr()) } & ffi::Py_TPFLAGS_IS_ABSTRACT != 0;
            if is_abstract || !taken.get_item(0).is_ok_and(|first| first.is(class)) {
                return Ok(new.bind(py).call(taken, named)?.unbind());
            }
            Ok(instance(class, &native.bind(py).call0()?)?.unbind())
        };
        PyCFunction::new_closure(given.py(), Some(c"__new__"), None, made).map(Bound::unbind)
    })
}
