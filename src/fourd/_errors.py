"""The PEP 249 exceptions, and what 4D's error numbers mean."""

from __future__ import annotations

from . import _native

__all__ = [
    "DataError",
    "DatabaseError",
    "Error",
    "IntegrityError",
    "InterfaceError",
    "InternalError",
    "NotSupportedError",
    "OperationalError",
    "ProgrammingError",
    "Warning",
]


class Warning(Exception):  # the name is required by PEP 249
    """Important warnings. The driver raises none."""


class Error(Exception):
    """Base class of all errors of this driver.

    ``sqlstate`` is the five-character SQLSTATE, ``code`` the error number of
    4D, or 0 if the error did not come from the server.
    """

    sqlstate: str
    code: int

    def __init__(self, message: str = "", *, sqlstate: str = "HY000", code: int = 0) -> None:
        super().__init__(message)
        self.sqlstate = sqlstate
        self.code = code

    def __reduce__(self) -> tuple[object, ...]:
        return type(self), self.args, {"sqlstate": self.sqlstate, "code": self.code}


class InterfaceError(Error):
    """Misuse of the driver itself, such as using a closed cursor."""


class DatabaseError(Error):
    """Errors that are related to the database."""


class DataError(DatabaseError):
    """A value is out of range or malformed."""


class OperationalError(DatabaseError):
    """The connection failed, or the server could not do its work."""


class IntegrityError(DatabaseError):
    """A constraint was violated."""


class InternalError(DatabaseError):
    """The server is in an unexpected state."""


class ProgrammingError(DatabaseError):
    """The statement or its parameters are wrong."""


class NotSupportedError(DatabaseError):
    """4D or the driver cannot do this."""


# 4D describes most failures as "Failed to execute statement."; the number is
# what tells them apart.
_KNOWN: dict[int, tuple[str, str]] = {
    1058: ("42000", "invalid name"),
    1101: ("42S02", "table does not exist"),
    1102: ("42S22", "column does not exist"),
    1103: ("42S02", "table is not in the FROM clause"),
    1104: ("42000", "ambiguous column name"),
    1105: ("42000", "table alias is the name of a table"),
    1106: ("42000", "duplicate table alias"),
    1107: ("42000", "duplicate table in the FROM clause"),
    1108: ("HY004", "incompatible types"),
    1109: ("42000", "invalid ORDER BY index"),
    1110: ("07002", "wrong number of parameters"),
    1111: ("HY105", "incompatible parameter type"),
    1112: ("42000", "unknown function"),
    1113: ("22012", "division by zero"),
    1114: ("42000", "ORDER BY index is not allowed here"),
    1115: ("42000", "DISTINCT is not allowed here"),
    1116: ("42000", "nested aggregate functions"),
    1117: ("42000", "aggregate function is not allowed here"),
    1118: ("42000", "columns and scalar operations cannot be mixed"),
    1119: ("42000", "invalid GROUP BY index"),
    1120: ("42000", "GROUP BY index is not allowed here"),
    1121: ("42000", "GROUP BY is not allowed with SELECT *"),
    1122: ("42000", "not a column expression"),
    1123: ("42000", "ORDER BY column is not in GROUP BY"),
    1124: ("HY004", "values of different types in one predicate"),
    1125: ("22019", "ESCAPE is not one character"),
    1126: ("22019", "invalid ESCAPE character"),
    1127: ("22025", "unknown escape sequence in LIKE"),
    1128: ("42000", "aggregate function with columns of several queries"),
    1129: ("42000", "scalar expression with GROUP BY"),
    1130: ("42000", "subquery has more than one column"),
    1131: ("21000", "not exactly one match"),
    1132: ("21S01", "number of values does not match number of columns"),
    1133: ("42000", "duplicate column in INSERT"),
    1134: ("23000", "column does not allow NULL"),
    1135: ("42000", "duplicate column in UPDATE"),
    1136: ("42S01", "table already exists"),
    1137: ("42S21", "duplicate column in CREATE TABLE"),
    1138: ("42S21", "duplicate column"),
    1139: ("42000", "more than one primary key"),
    1140: ("42000", "ambiguous foreign key name"),
    1141: ("42000", "number of columns differs in foreign key"),
    1142: ("42000", "column types differ in foreign key"),
    1143: ("42S22", "no matching primary key column"),
    1144: ("42000", "UPDATE and DELETE rules must be the same"),
    1145: ("42000", "foreign key does not exist"),
    1146: ("42000", "invalid LIMIT"),
    1147: ("42000", "invalid OFFSET"),
    1148: ("42000", "primary key does not exist"),
    1149: ("42000", "foreign key could not be created"),
    1150: ("42000", "field is not in the primary key"),
    1151: ("42000", "field cannot be updated"),
    1153: ("42000", "invalid length of a data type"),
    1203: ("HYC00", "not implemented by 4D"),
    1204: ("HY000", "record could not be created"),
    1205: ("HY000", "field could not be updated"),
    1206: ("HY000", "record could not be deleted"),
    1208: ("HY000", "table could not be created"),
    1209: ("HY000", "table could not be dropped"),
    1213: ("HY000", "column could not be dropped"),
    1214: ("22003", "value out of range"),
    1217: ("HY000", "table is locked"),
    1218: ("HY000", "table is locked"),
    1219: ("HY000", "table structure has changed"),
    1220: ("HY000", "record could not be loaded"),
    1221: ("HY000", "record is locked"),
    1222: ("HY000", "table is locked"),
    1248: ("23000", "a unique, foreign key or NOT NULL constraint is violated"),
    1301: ("42000", "syntax error, or a reserved word that needs [brackets]"),
    1415: ("07002", "a parameter has no value"),
    1417: ("42000", "empty statement"),
    1605: ("42000", "unknown character or operator"),
}
# The server could not do now what may well work at another time.
_OPERATIONAL = frozenset({1204, 1205, 1206, 1208, 1209, 1213, 1217, 1218, 1219, 1220, 1221, 1222})
_BY_CLASS: dict[str, type[DatabaseError]] = {
    "07": ProgrammingError,
    "08": OperationalError,
    "21": ProgrammingError,
    "22": DataError,
    "23": IntegrityError,
    "28": OperationalError,
    "42": ProgrammingError,
}
_BY_STATE: dict[str, type[DatabaseError]] = {
    "HY004": ProgrammingError,
    "HY010": ProgrammingError,
    "HY105": ProgrammingError,
    "HYC00": NotSupportedError,
}


def from_native(error: _native.Error) -> DatabaseError:
    """Turn what the native module raised into a PEP 249 exception."""
    sqlstate: str | None
    code: int
    message: str
    sqlstate, code, message = error.args
    if sqlstate is None:
        detail = ""
        if 1500 < code < 1600:
            sqlstate, detail = "22007", "invalid date or time"
        else:
            sqlstate, detail = _KNOWN.get(code, ("HY000", ""))
        message = f"{message} ({code}: {detail})" if detail else f"{message} ({code})"
    if code in _OPERATIONAL:
        kind: type[DatabaseError] = OperationalError
    else:
        kind = _BY_STATE.get(sqlstate) or _BY_CLASS.get(sqlstate[:2], DatabaseError)
    return kind(message, sqlstate=sqlstate, code=max(code, 0))
