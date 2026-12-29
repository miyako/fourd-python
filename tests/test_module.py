"""What needs no server at all."""

import datetime
import pickle
import time

import pytest

import fourd
from fourd import _types


def test_globals():
    assert (fourd.apilevel, fourd.threadsafety, fourd.paramstyle) == ("2.0", 1, "qmark")
    assert all(hasattr(fourd, name) for name in fourd.__all__)


def test_error_tree():
    assert issubclass(fourd.Error, Exception) and issubclass(fourd.Warning, Exception)
    assert issubclass(fourd.InterfaceError, fourd.Error)
    assert issubclass(fourd.DatabaseError, fourd.Error)
    names = "DataError OperationalError IntegrityError InternalError ProgrammingError NotSupportedError"
    for name in names.split():
        assert issubclass(getattr(fourd, name), fourd.DatabaseError)
        assert getattr(fourd.Connection, name) is getattr(fourd, name)


def test_errors_can_be_pickled():
    error = pickle.loads(pickle.dumps(fourd.DataError("bad", sqlstate="22003", code=1214)))
    assert (type(error), str(error), error.sqlstate, error.code) == (fourd.DataError, "bad", "22003", 1214)


def test_type_objects():
    assert fourd.TypeCode.ALPHA == fourd.STRING
    assert fourd.TypeCode.ALPHA != fourd.NUMBER
    assert fourd.TypeCode.TIME == fourd.DATETIME
    assert fourd.TypeCode.BLOB in (fourd.BINARY,)
    assert {fourd.STRING: 1}[fourd.STRING] == 1


def test_constructors():
    assert fourd.Date(2024, 2, 29) == datetime.date(2024, 2, 29)
    assert fourd.Time(1, 2, 3) == datetime.time(1, 2, 3)
    assert fourd.Timestamp(2024, 2, 29, 1, 2, 3) == datetime.datetime(2024, 2, 29, 1, 2, 3)
    ticks = time.mktime((2024, 2, 29, 1, 2, 3, 0, 0, -1))
    assert fourd.DateFromTicks(ticks) == datetime.date(2024, 2, 29)
    assert fourd.TimeFromTicks(ticks) == datetime.time(1, 2, 3)
    assert fourd.TimestampFromTicks(ticks) == datetime.datetime(2024, 2, 29, 1, 2, 3)
    assert fourd.Binary(b"x") == b"x"


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime.date(2024, 2, 29), (2024, 2, 29, 0)),
        (datetime.datetime(2024, 2, 29, 1, 2, 3, 4999), (2024, 2, 29, 3723004)),
        (datetime.time(23, 59, 59, 999999), (86399999,)),
        (datetime.timedelta(hours=100), (360000000,)),
        (datetime.timedelta(milliseconds=-1), (-1,)),
        (bytearray(b"x"), b"x"),
        (memoryview(b"x"), b"x"),
        (fourd.TypeCode.TIME, 10),
    ],
)
def test_parameter_conversion(value, expected):
    converted = _types.to_primitive(value)
    assert converted == expected
    assert type(converted) is type(expected)


def test_numpy_parameters():
    numpy = pytest.importorskip("numpy")
    assert _types.to_primitive(numpy.int64(5)) == 5
    assert _types.to_primitive(numpy.float32(0.5)) == 0.5
    assert _types.to_primitive(numpy.bool_(True)) is True
    assert _types.to_primitive(numpy.datetime64("2024-02-29T01:02:03.004")) == (2024, 2, 29, 3723004)
    assert _types.to_primitive(numpy.datetime64("2024-02-29T01:02:03.004005006")) == (2024, 2, 29, 3723004)
    assert _types.to_primitive(numpy.datetime64("NaT", "ms")) is None
    with pytest.raises(fourd.NotSupportedError):
        _types.to_primitive(numpy.array([1]))


def test_pandas_parameters():
    pandas = pytest.importorskip("pandas")
    assert _types.to_primitive(pandas.Timestamp("2024-02-29 01:02:03.004")) == (2024, 2, 29, 3723004)
    assert _types.to_primitive(pandas.NaT) is None
    assert _types.to_primitive(pandas.NA) is None


@pytest.mark.parametrize("value", [object(), [1], {"a": 1}, 1j])
def test_unsupported_parameters(value):
    with pytest.raises(fourd.NotSupportedError):
        _types.to_primitive(value)


def test_time_zones_are_refused():
    now = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
    for value in (now, now.timetz()):
        with pytest.raises(fourd.DataError):
            _types.to_primitive(value)


@pytest.mark.parametrize(
    "options",
    [
        {"port": 0},
        {"port": True},
        {"port": "1"},
        {"page_size": 0},
        {"connect_timeout": 0},
        {"read_timeout": -1},
        {"read_timeout": float("nan")},
        {"sslmode": "yes"},
        {"image_types": "png\r\n"},
        {"host": ""},
        {"host": "a\0b"},
        {"user": 5},
    ],
)
def test_wrong_options(options):
    with pytest.raises(fourd.InterfaceError):
        fourd.connect(**options)
