"""Types of columns and parameters."""

from __future__ import annotations

import datetime
import decimal
import enum
import time
import uuid
from typing import Any

from ._errors import DataError, NotSupportedError

Duration = tuple[int]
"""Milliseconds."""
Moment = tuple[int, int, int, int]
"""Year, month, day and milliseconds since midnight."""
Primitive = bool | int | float | str | bytes | Duration | Moment
_MILLISECOND = datetime.timedelta(milliseconds=1)


class TypeCode(enum.IntEnum):
    """What the server calls the type of a column, in ``Cursor.description``."""

    BOOLEAN = 1
    BYTE = 2
    INTEGER = 3
    LONG_INTEGER = 4
    INTEGER_64 = 5
    REAL = 6
    FLOAT = 7
    DATE = 8
    TIMESTAMP = 9
    TIME = 10
    TEXT = 11
    ALPHA = 12
    BLOB = 13
    PICTURE = 14
    OBJECT = 15


class DBAPIType:
    """Compares equal to each of several type codes, as PEP 249 asks."""

    def __init__(self, name: str, *codes: TypeCode) -> None:
        self._name = name
        self._codes = frozenset(codes)

    def __eq__(self, other: object) -> bool:
        if isinstance(other, DBAPIType):
            return self._codes == other._codes
        return other in self._codes if isinstance(other, int) else NotImplemented

    def __hash__(self) -> int:
        return hash(self._codes)

    def __repr__(self) -> str:
        return f"fourd.{self._name}"


STRING = DBAPIType("STRING", TypeCode.TEXT, TypeCode.ALPHA)
BINARY = DBAPIType("BINARY", TypeCode.BLOB, TypeCode.PICTURE, TypeCode.OBJECT)
NUMBER = DBAPIType(
    "NUMBER",
    TypeCode.BOOLEAN,
    TypeCode.BYTE,
    TypeCode.INTEGER,
    TypeCode.LONG_INTEGER,
    TypeCode.INTEGER_64,
    TypeCode.REAL,
    TypeCode.FLOAT,
)
DATETIME = DBAPIType("DATETIME", TypeCode.DATE, TypeCode.TIMESTAMP, TypeCode.TIME)
ROWID = DBAPIType("ROWID")

Date = datetime.date
Time = datetime.time
Timestamp = datetime.datetime
Binary = bytes


def DateFromTicks(ticks: float) -> datetime.date:
    return Date(*time.localtime(ticks)[:3])


def TimeFromTicks(ticks: float) -> datetime.time:
    return Time(*time.localtime(ticks)[3:6])


def TimestampFromTicks(ticks: float) -> datetime.datetime:
    return Timestamp(*time.localtime(ticks)[:6])


def _milliseconds(value: datetime.time) -> int:
    return ((value.hour * 60 + value.minute) * 60 + value.second) * 1000 + value.microsecond // 1000


def _from_numpy(value: Any) -> Any:
    """Turn scalars of numpy and pandas into those of Python, if that can be done."""
    if type(value).__name__ in ("NaTType", "NAType"):
        return None
    if type(value).__name__ in ("datetime64", "timedelta64"):
        value = value.astype(f"{type(value).__name__}[ms]")
    return value.item() if hasattr(value, "item") and getattr(value, "ndim", 1) == 0 else value


def to_primitive(value: Any) -> Primitive | None:
    """Turn a parameter into one of the types that the native module sends."""
    if value is None or type(value) in (str, int, float, bool, bytes):
        return value  # type: ignore[no-any-return]
    if type(value).__module__.partition(".")[0] in ("numpy", "pandas"):
        plain = _from_numpy(value)
        if type(plain) is not type(value):
            return to_primitive(plain)
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            raise DataError("4D stores no time zone; convert the datetime first", sqlstate="22009")
        return value.year, value.month, value.day, _milliseconds(value.time())
    if isinstance(value, datetime.date):
        return value.year, value.month, value.day, 0
    if isinstance(value, datetime.time):
        if value.tzinfo is not None:
            raise DataError("4D stores no time zone; convert the time first", sqlstate="22009")
        return (_milliseconds(value),)
    if isinstance(value, datetime.timedelta):
        return (value // _MILLISECOND,)
    if isinstance(value, uuid.UUID):
        return value.hex.upper()
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value)
    # Subclasses, such as enumerations
    if isinstance(value, str):
        return str.__str__(value)
    if isinstance(value, bytes):
        return bytes(value)
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    raise NotSupportedError(
        f"A value of type {type(value).__name__} cannot be a parameter; "
        "4D objects and pictures cannot be bound",
        sqlstate="HYC00",
    )
