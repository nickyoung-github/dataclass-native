"""Classes which are not frozen. Run in pure mode, and by test_bindings in strict and mixed modes: what a plain
dataclass does, a bound class does"""

import copy
import gc
import pickle
from dataclasses import FrozenInstanceError, replace
from typing import Any

import numpy as np
import pydantic
import pytest
from schemas.mutable import (
    Account,
    Address,
    Basket,
    Checked,
    Customer,
    Member,
    Node,
    Order,
    Path,
)

from dataclass_native import (
    ArrowTables,
    DiscriminatedUnion,
    Mode,
    Shared,
    from_arrow,
    from_msgpack,
    mode,
    to_arrow,
    to_msgpack,
)
from dataclass_native import schema as s
from dataclass_native._arrow import read as read_arrow
from dataclass_native._arrow import write as write_arrow
from dataclass_native._msgpack import unpack
from dataclass_native._wire import read, write
from dataclass_native.introspect import describe, resolve
from dataclass_native.schema import schema_hash

BOUND = mode() is not Mode.PURE
LONDON, PARIS = Address("London", ("1 High St",)), Address("Paris")


def _customer(name: str = "ann") -> Customer:
    return Customer(name, LONDON, 30, ("a",), (PARIS,))


def test_objects_held_by_reference_live_as_long_as_what_holds_them():
    def marked(name: str) -> Customer:
        """Whose object holds what no field does: so is lost with the object"""
        customer = _customer(name)
        vars(customer)["mark"] = name
        return customer

    def mark(customer: Any) -> str | None:
        gc.collect()
        return vars(customer).get("mark")

    order = Order(marked("a"), others=(marked("b"),), either=marked("c"))
    assert (mark(order.customer), mark(order.others[0]), mark(order.either)) == (
        "a",
        "b",
        "c",
    )
    # Within what is held by value
    basket = Basket((order,), marked("d"))
    del order
    assert (mark(basket.orders[0].customer), mark(basket.owner)) == ("a", "d")
    # What is set is kept, in place of what was
    basket.owner = marked("e")
    assert mark(basket.owner) == "e"
    node = Node("a", Node("b"))
    vars(node.next)["mark"] = "b"
    assert mark(node.next) == "b"


def test_schema():
    customer, order = describe(Customer), describe(Order)
    assert isinstance(customer, s.Struct) and isinstance(order, s.Struct)
    assert customer.mutable and not order.mutable
    held, address = order.fields[0].type, customer.fields[1].type
    assert isinstance(held, s.StructRef) and held.mutable
    assert isinstance(address, s.StructRef) and not address.mutable
    # Of its own class, with no need of indirection: it is held by reference
    node = describe(Node)
    assert isinstance(node, s.Struct)
    assert node.fields[1].type == s.Optional(node.ref) and node.ref.mutable
    # Which code generated for it depends on
    assert schema_hash(customer) != schema_hash(replace(customer, mutable=False))
    shared = s.Shared(s.StructRef(Address.__module__, "Address", Address))
    assert resolve(Shared[Address], "x") == shared
    # One which is not frozen is held by reference as it is: Shared says that it is written once too
    assert resolve(Customer, "x") == held
    assert resolve(Shared[Customer], "x") == s.Shared(held)
    assert resolve(Shared[Customer] | None, "x") == s.Optional(s.Shared(held))
    assert resolve(Shared[DiscriminatedUnion[Address, Customer]], "x") == s.Union(
        (shared, s.Shared(held)), discriminated=True
    )


def test_fields_are_set():
    customer = _customer()
    customer.name = "bob"
    customer.age += 1
    customer.tags = (*customer.tags, "b")
    assert (customer.name, customer.age, customer.tags) == ("bob", 31, ("a", "b"))
    node = Node("a")
    node.next = Node("b")
    assert node.next.name == "b"
    node.next = None
    assert node.next is None
    # A default is set as any other value is, once the field is of another: though not of an object being made
    for age in (0, 5, Customer.age):
        customer.age = age
        assert customer.age == age
    for tags in ((), ("c",), Customer.tags):
        customer.tags = tags
        assert customer.tags == tags
    customer.age, customer.tags = 31, ("a", "b")
    if BOUND:
        assert list(vars(customer)) == ["__native__"]
        invalid: Any = "old"
        with pytest.raises(TypeError, match="Customer.age cannot be 'old'"):
            customer.age = invalid
        with pytest.raises(TypeError, match="Customer.address cannot be "):
            customer.address = invalid
        assert customer.age == 31 and customer.address == LONDON

    # A frozen class is not set, though it holds what is
    order = Order(customer)
    with pytest.raises(FrozenInstanceError):
        order.amount = 1.0  # pyright: ignore[reportAttributeAccessIssue]


def test_held_by_reference():
    customer, other = _customer(), _customer("bob")
    order = Order(customer, 9.5, (other, customer), customer)
    # The object it was given, not a copy of it
    assert order.customer is customer and order.others == (other, customer)
    assert order.others[1] is customer and order.either is customer
    customer.name = "amy"
    assert order.customer.name == "amy" and order.others[1].name == "amy"
    order.customer.age = 40
    order.others[0].tags = ()
    assert customer.age == 40 and other.tags == ()

    # As is one which another which is not frozen holds
    first, last = Node("a"), Node("c")
    middle = Node("b", last)
    first.next = middle
    assert first.next is middle and middle.next is last
    last.name = "z"
    assert first == Node("a", Node("b", Node("z")))
    basket = Basket((order,), customer)
    assert basket.owner is customer and basket.orders[0].customer is customer
    basket.owner = other
    assert basket.owner is other and customer.name == "amy"

    # However it is come by
    del customer, other
    kept = order.customer
    kept.name = "zoe"
    assert order.customer.name == "zoe" and order.others[1].name == "zoe"
    assert order.customer is order.customer


def test_frozen_fields_are_values():
    customer = _customer()
    address, previous = customer.address, customer.previous
    customer.address = PARIS
    customer.previous = (LONDON, PARIS)
    # What was read is what was held then, not what is held now
    assert address == LONDON and address.lines == ("1 High St",)
    assert previous == (PARIS,) and previous[0].city == "Paris"
    assert customer.address == PARIS and customer.previous[0] == LONDON
    for _ in range(3):
        customer.previous = (*customer.previous, Address("Rome", ("x" * 100,)))
    assert address.city == "London" and previous[0].city == "Paris"


def test_equality_and_hash():
    customer = _customer()
    assert customer == _customer() and customer != _customer("bob")
    assert Order(customer) == Order(_customer())
    # Neither it, nor what holds it, has a hash: it may be set
    with pytest.raises(TypeError, match="unhashable"):
        hash(customer)
    with pytest.raises(TypeError, match="unhashable"):
        hash(Order(customer))
    assert hash(LONDON) == hash(Address("London", ("1 High St",)))


def test_dataclass_functions():
    customer = _customer()
    order = Order(customer, 1.0, (customer,))
    # As a plain dataclass: a copy shares what it holds, and a deep copy does not
    for shallow in (copy.copy(order), replace(order, amount=2.0)):
        assert shallow.customer is customer and shallow.others[0] is customer
    for deep in (copy.deepcopy(order), pickle.loads(pickle.dumps(order))):
        assert deep == order and deep.customer is not customer
        deep.customer.name = "bob"
        assert customer.name == "ann"
    assert repr(customer).startswith("Customer(name='ann', address=Address(city=")


def test_msgpack():
    customer = _customer()
    order = Order(customer, 9.5, (customer,), customer)
    data = to_msgpack(order)
    plain = unpack(data)
    # As one which is frozen is
    assert (
        plain["customer"]["name"] == "ann" and plain["others"][0] == plain["customer"]
    )
    assert plain["either"] == {"t": "schemas.mutable.Customer", "v": plain["customer"]}
    assert write(order) == data
    for reading in (from_msgpack, read):
        result = reading(Order, data)
        assert result == order and result.customer is not customer
        # What was one object is read as one for each time it was held
        assert result.others[0] is not result.customer
        result.customer.name = "amy"
        assert result.others[0].name == "ann" and customer.name == "ann"

    basket = Basket((order, Order(_customer("cat"))), customer)
    assert from_msgpack(Basket, to_msgpack(basket)) == basket
    assert write(basket) == to_msgpack(basket)
    # One which holds itself, as only an object which is not frozen may, is not written
    held = Node("a", Node("b"))
    assert held.next is not None
    held.next.next = held
    for writing in (to_msgpack, write):
        with pytest.raises(ValueError, match="An object which holds itself"):
            writing(held)
    held.next = None
    nodes = Node("a", Node("b", Node("c")))
    assert unpack(to_msgpack(nodes))["next"]["next"] == {"name": "c", "next": None}
    assert from_msgpack(Node, to_msgpack(nodes)) == nodes == read(Node, write(nodes))
    # And what it now holds is what is written
    customer.name = "amy"
    assert unpack(to_msgpack(order))["others"][0]["name"] == "amy"


def test_arrow():
    customer = _customer()
    orders = (
        Order(customer, 9.5, (customer, _customer("bob")), LONDON),
        Order(_customer("cat")),
    )
    tables = to_arrow(orders)
    tables.root.validate(full=True)
    rows = tables.root.to_pylist()
    assert rows[0]["customer"]["name"] == "ann" and rows[1]["others"] == []
    assert rows[0]["others"][0] == rows[0]["customer"]
    reference = write_arrow(orders)
    assert reference.root.schema.equals(tables.root.schema, check_metadata=True)
    assert reference.root.to_pylist() == rows
    for reading in (from_arrow, read_arrow):
        result = reading(Order, tables)
        assert result == orders and result[0].customer is not customer
        result[0].customer.age = 99
        assert result[0].others[0].age == 30

    baskets = (Basket(orders, customer), Basket())
    assert from_arrow(Basket, to_arrow(baskets)) == baskets
    customers = (customer, _customer("bob"))
    assert from_arrow(Customer, to_arrow(customers)) == customers
    assert read_arrow(Customer, write_arrow(customers)) == customers


def test_shared_is_written_once():
    ann, bob = _customer(), _customer("bob")
    member = Member("a", Member("b"))
    account = Account(ann, ann, (ann, bob), ann, (member, member.sponsor))  # pyright: ignore[reportArgumentType]

    data = to_msgpack(account)
    assert [(tag, len(rows)) for tag, rows in unpack(data)["shared"]] == [
        ("schemas.mutable.Customer", 2),
        ("schemas.mutable.Member", 2),
    ]
    assert write(account) == data
    for reading in (from_msgpack, read):
        result = reading(Account, data)
        assert result == account and result.owner is not ann
        # What was one object is one, as it is of a class which is frozen
        assert result.owner is result.joint is result.others[0] is result.either
        assert result.others[1] is not result.owner
        assert result.members[0].sponsor is result.members[1]
        result.owner.name = "amy"
        assert result.others[0].name == "amy" and ann.name == "ann"

    accounts = (account, Account(bob))
    tables = to_arrow(accounts)
    assert {tag: table.num_rows for tag, table in tables.shared.items()} == {
        "schemas.mutable.Customer": 2,
        "schemas.mutable.Address": 0,
        "schemas.mutable.Member": 2,
    }
    reference = write_arrow(accounts)
    assert reference.root.to_pylist() == tables.root.to_pylist()
    for tag, table in tables.shared.items():
        assert reference.shared[tag].to_pylist() == table.to_pylist()
    for reading in (from_arrow, read_arrow):
        result = reading(Account, tables)
        assert result == accounts
        assert result[0].owner is result[0].joint is result[0].others[0]
        # Across the objects read
        assert result[1].owner is result[0].others[1]
        result[1].owner.age = 99
        assert result[0].others[1].age == 99

    # One which holds itself, as only an object which is not frozen may, is not written
    assert member.sponsor is not None
    member.sponsor.sponsor = member
    looped = Account(ann, members=(member,))
    for writing in (to_msgpack, write):
        with pytest.raises(ValueError, match="An object which holds itself"):
            writing(looped)
    for writing in (to_arrow, write_arrow):
        with pytest.raises(ValueError, match="An object which holds itself"):
            writing([looped])


def _depth(member: Member | None) -> int:
    depth = 0
    while member is not None:
        depth, member = depth + 1, member.sponsor
    return depth


def test_shared_however_many_are_within_one_another():
    # Rows are in the order met: an object's own shared objects after those of what met it
    account = Account(_customer(), members=(Member("a", Member("c")), Member("b")))
    tag = "schemas.mutable.Member"
    rows = dict(unpack(to_msgpack(account))["shared"])[tag]
    assert [row["name"] for row in rows] == ["a", "b", "c"]
    assert write(account) == to_msgpack(account)
    tables = to_arrow([account])
    assert [row["name"] for row in tables.shared[tag].to_pylist()] == ["a", "b", "c"]
    assert (
        write_arrow([account]).shared[tag].to_pylist() == tables.shared[tag].to_pylist()
    )

    # More than could be written, or read, each within the last
    member = Member("0")
    for index in range(1, 1000):
        member = Member(str(index), member)
    data = to_msgpack(member)
    assert write(member) == data
    for reading in (from_msgpack, read):
        result = reading(Member, data)
        assert _depth(result) == 1000 and result.name == "999"
    account = Account(_customer(), members=(member,))
    tables = to_arrow([account])
    assert tables.shared[tag].num_rows == 1000
    assert (
        write_arrow([account]).shared[tag].to_pylist() == tables.shared[tag].to_pylist()
    )
    for reading in (from_arrow, read_arrow):
        (result,) = reading(Account, tables)
        assert _depth(result.members[0]) == 1000

    # One which holds itself through as many is not written
    last = member
    while last.sponsor is not None:
        last = last.sponsor
    last.sponsor = member
    for writing in (to_msgpack, write):
        with pytest.raises(ValueError, match="An object which holds itself"):
            writing(member)
    for writing in (to_arrow, write_arrow):
        with pytest.raises(ValueError, match="An object which holds itself"):
            writing([account])
    last.sponsor = None


def test_arrow_given_what_has_been_read():
    ann, bob = _customer(), _customer("bob")
    accounts = (Account(ann, ann, (ann, bob), LONDON), Account(bob, either=bob))
    tables = to_arrow(accounts)
    customer, address = "schemas.mutable.Customer", "schemas.mutable.Address"
    for reading in (from_arrow, read_arrow):
        # Read as the objects of their own tables, and then given: they are those which the accounts hold
        customers = reading(Customer, tables.shared[customer])
        addresses = reading(Address, tables.shared[address])
        result = reading(Account, tables, {customer: customers, address: addresses})
        assert result == accounts
        assert result[0].owner is customers[0] and result[0].joint is customers[0]
        assert result[0].others[1] is customers[1] and result[1].owner is customers[1]
        assert result[0].either is addresses[0] and result[1].either is customers[1]

        # Their tables are not needed
        root = ArrowTables(tables.root, {})
        result = reading(Account, root, {customer: customers, address: addresses})
        assert result == accounts and result[0].owner is customers[0]

        # Those which are not given are read
        result = reading(Account, tables, {customer: [None, customers[1]]})
        assert result == accounts and result[0].owner is not customers[0]
        assert result[0].owner is result[0].joint and result[1].owner is customers[1]
        # Unless of no table
        with pytest.raises(ValueError, match="Account.owner cannot be read"):
            reading(Account, root, {customer: [None, customers[1]], address: addresses})

    # Only what is of the class of its tag, which the class shares
    with pytest.raises(TypeError, match="is not a Customer"):
        from_arrow(Account, tables, {customer: [LONDON]})
    with pytest.raises(ValueError, match="Account shares no objects of"):
        from_arrow(Account, tables, {"schemas.mutable.Order": []})


def test_held_in_arrow():
    # The methods of pydantic-addons' HeldInArrow, which a class is of by having them
    ann, bob = _customer(), _customer("bob")
    accounts = (Account(ann, ann, (ann, bob), LONDON), Account(bob))
    account: Any = Account
    root, shared = account.__arrow_tables__(accounts)
    tables = to_arrow(accounts)
    assert root.equals(tables.root) and shared.keys() == tables.shared.keys()
    # Those of no objects say how any are held
    empty, classes = account.__arrow_tables__(())
    assert empty.schema.equals(root.schema) and empty.num_rows == 0
    assert {tag: table.schema for tag, table in classes.items()} == {
        tag: table.schema for tag, table in shared.items()
    }

    assert tuple(account.__from_arrow_tables__(root, shared, {})) == accounts
    customer: Any = Customer
    tag, address = "schemas.mutable.Customer", "schemas.mutable.Address"
    customers = customer.__from_arrow_tables__(shared[tag], {}, {})
    result = account.__from_arrow_tables__(
        root, {address: shared[address]}, {tag: customers}
    )
    assert tuple(result) == accounts and result[0].owner is customers[0]


def test_pydantic_dataclass():
    made: Any = {"count": "3"}
    checked = Checked(**made)
    assert checked.count == 3
    # Validated and converted when set, as when made
    given: Any = "5"
    checked.count = given
    checked.name = "n"
    checked.address = LONDON
    assert (checked.count, checked.name, checked.address) == (5, "n", LONDON)
    with pytest.raises(pydantic.ValidationError):
        checked.count = -1
    assert checked.count == 5
    if BOUND:
        assert list(vars(checked)) == ["__native__"]
    assert from_msgpack(Checked, to_msgpack(checked)) == checked


def _path() -> Path:
    return Path(np.arange(3.0), np.arange(6, dtype=np.int32).reshape(2, 3))


def test_arrays_are_written_to():
    struct = describe(Path)
    assert isinstance(struct, s.Struct)
    assert struct.fields[0].type == s.Array(s.Float(), writeable=True)
    assert struct.fields[1].type == s.Optional(s.Array(s.Int(32), 2, writeable=True))

    path = _path()
    points, grid = path.points, path.grid
    assert grid is not None and points.flags.writeable and grid.flags.writeable
    points[0] = 9.0
    grid[1, 2] = -1
    path.points[1] += 0.5
    # What is written to what was read is written to what it was read from
    assert path.points.tolist() == [9.0, 1.5, 2.0] and points[1] == 1.5
    assert path.grid is not None and path.grid.tolist() == [[0, 1, 2], [3, 4, -1]]
    assert unpack(to_msgpack(path)) == {
        "points": [9.0, 1.5, 2.0],
        "grid": [[2, 3], [0, 1, 2, 3, 4, -1]],
    }
    assert path == Path(np.array([9.0, 1.5, 2.0]), grid.copy()) and path != _path()
    with pytest.raises(TypeError, match="unhashable"):
        hash(path)

    # An array which is set is another: what was read is still what was held
    path.points = np.zeros(2)
    points[2] = 7.0
    assert path.points.tolist() == [0.0, 0.0] and points.tolist() == [9.0, 1.5, 7.0]
    if BOUND:
        assert np.shares_memory(path.points, path.points)
        # Copied when given, though not when read
        given = np.ones(2)
        path.points = given
        given[0] = 5.0
        assert path.points.tolist() == [1.0, 1.0]
        invalid: Any = np.zeros(2, np.float32)
        with pytest.raises(TypeError, match="Path.points cannot be "):
            path.points = invalid

    # As are those read, by either implementation
    for result in (
        from_msgpack(Path, to_msgpack(_path())),
        read(Path, write(_path())),
        *from_arrow(Path, to_arrow((_path(),))),
        *read_arrow(Path, write_arrow((_path(),))),
    ):
        assert result == _path() and result.points.flags.writeable
        result.points[0] = 1.0
        assert result.points[0] == 1.0 and result != _path()
