"""The types of 4D, and how SQLAlchemy's own ones map to them."""

# pyright: reportIncompatibleMethodOverride=false, reportIncompatibleVariableOverride=false
from __future__ import annotations

import datetime
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy.sql import sqltypes
from sqlalchemy.sql.type_api import NativeForEmulated
from sqlalchemy.types import BLOB, BOOLEAN, REAL, SMALLINT, TEXT, TIMESTAMP, UUID, VARCHAR

__all__ = [
    "BLOB",
    "BOOLEAN",
    "INT32",
    "INT64",
    "INTERVAL",
    "OBJECT",
    "PICTURE",
    "REAL",
    "SMALLINT",
    "TEXT",
    "TIMESTAMP",
    "UUID",
    "VARCHAR",
]

INT32 = sqltypes.INTEGER
INT64 = sqltypes.BIGINT
Processor = Callable[[Any], Any]
_DAY = datetime.date(2000, 1, 1)
_MIDNIGHT = datetime.datetime(2000, 1, 1)


class PICTURE(sqltypes._Binary):
    """A picture field, as the bytes of the image. SQL can only read it."""

    __visit_name__ = "PICTURE"


class OBJECT(sqltypes._Binary):
    """An object field, in 4D's internal format. SQL can only read it."""

    __visit_name__ = "OBJECT"


# 4D compares a text with a date as expected in x = '2024-05-06', but in
# x IN ('2024-05-06') it finds nothing. A CAST works everywhere.


def _timestamp_literal(value: datetime.date) -> str:
    if isinstance(value, datetime.datetime):
        return f"CAST('{value.isoformat(' ', 'milliseconds')}' AS TIMESTAMP)"
    return f"CAST('{value.isoformat()}' AS TIMESTAMP)"


def _duration_literal(value: datetime.timedelta) -> str:
    seconds = value // datetime.timedelta(milliseconds=1) / 1000
    return f"CAST({seconds:.3f} AS INTERVAL)"


def _date(value: Any) -> Any:
    return value.date() if isinstance(value, datetime.datetime) else value


class INTERVAL(NativeForEmulated, sqltypes._AbstractInterval):  # type: ignore[misc]
    """A time field as a ``timedelta``. It may exceed a day."""

    __visit_name__ = "INTERVAL"
    native = True

    @classmethod
    def adapt_emulated_to_native(cls, interval: Any, **kw: Any) -> INTERVAL:
        return cls()

    @property
    def python_type(self) -> type[Any]:
        return datetime.timedelta

    def literal_processor(self, dialect: Any) -> Processor:
        return _duration_literal


class FourDDate(sqltypes.Date):
    def bind_processor(self, dialect: Any) -> Processor:
        return _date  # the column would store the time as well

    def result_processor(self, dialect: Any, coltype: Any) -> Processor:
        return _date

    def literal_processor(self, dialect: Any) -> Processor:
        return lambda value: _timestamp_literal(_date(value))


class FourDDateTime(sqltypes.DateTime):
    def result_processor(self, dialect: Any, coltype: Any) -> Processor:
        # The driver returns a date for midnight, as 4D's date fields are the same type.
        def process(value: Any) -> Any:
            if isinstance(value, datetime.date) and not isinstance(value, datetime.datetime):
                return datetime.datetime(value.year, value.month, value.day)
            return value

        return process

    def literal_processor(self, dialect: Any) -> Processor:
        return _timestamp_literal


class FourDTime(sqltypes.Time):
    def result_processor(self, dialect: Any, coltype: Any) -> Processor:
        def process(value: Any) -> Any:
            if isinstance(value, datetime.timedelta):
                return (datetime.datetime.min + value % datetime.timedelta(days=1)).time()
            return value.time() if isinstance(value, datetime.datetime) else value

        return process

    def literal_processor(self, dialect: Any) -> Processor:
        return lambda value: _duration_literal(datetime.datetime.combine(_DAY, value) - _MIDNIGHT)


class FourDUuid(sqltypes.Uuid[Any]):
    def bind_processor(self, dialect: Any) -> Processor | None:
        return None  # the driver takes both UUID and str

    def result_processor(self, dialect: Any, coltype: Any) -> Processor:
        as_uuid = self.as_uuid

        def process(value: Any) -> Any:
            if value is None:
                return None
            return uuid.UUID(value) if as_uuid else str(uuid.UUID(value))

        return process

    def literal_processor(self, dialect: Any) -> Processor:
        return lambda value: f"'{uuid.UUID(str(value)).hex.upper()}'"


class Count(sqltypes.Integer):
    """COUNT, which is NULL in 4D when there are no rows."""

    def result_processor(self, dialect: Any, coltype: Any) -> Processor:
        return lambda value: 0 if value is None else value


COLSPECS: dict[Any, Any] = {
    sqltypes.Date: FourDDate,
    sqltypes.DateTime: FourDDateTime,
    sqltypes.Time: FourDTime,
    sqltypes.Interval: INTERVAL,
    sqltypes.Uuid: FourDUuid,
}
