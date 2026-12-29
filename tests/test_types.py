"""Every type, both ways."""

import datetime
import decimal
import uuid

import pytest

import fourd
from fourd import TypeCode

ANYTHING = object()


def name_of(sql_type):
    return "Type_" + sql_type.partition("(")[0]


def round_trip(db, table, sql_type, values):
    name = name_of(sql_type)
    table(name, f"id INT32 NOT NULL, v {sql_type}, PRIMARY KEY (id)")
    for number, value in enumerate(values):
        db.execute(f"INSERT INTO {name} (id, v) VALUES (?, ?)", (number, value))
    cursor = db.execute(f"SELECT v FROM {name} ORDER BY id")
    return cursor.description[0][1], [row[0] for row in cursor]


def same(got, expected):
    assert got == expected
    assert [type(value) for value in got] == [type(value) for value in expected]


NUMBERS = [
    ("SMALLINT", TypeCode.INTEGER, [0, 1, -32768, 32767, None]),
    ("INT32", TypeCode.LONG_INTEGER, [0, -(2**31), 2**31 - 1, None]),
    ("INT64", TypeCode.INTEGER_64, [0, -(2**63), 2**63 - 1, None]),
    ("BYTE", TypeCode.BYTE, [0, 1, 127, None]),
    ("REAL", TypeCode.REAL, [0.0, -0.5, 1e308, 5e-324, 0.1, float("inf"), None]),
    ("BOOLEAN", TypeCode.BOOLEAN, [True, False, None]),
]


@pytest.mark.parametrize(("sql_type", "code", "values"), NUMBERS, ids=[n[0] for n in NUMBERS])
def test_numbers(db, table, sql_type, code, values):
    got_code, got = round_trip(db, table, sql_type, values)
    assert got_code is code
    same(got, values)


def test_decimal(db, table):
    same(round_trip(db, table, "REAL", [decimal.Decimal("12.25")])[1], [12.25])


@pytest.mark.parametrize("sql_type", ["VARCHAR(100)", "TEXT"])
def test_text(db, table, sql_type):
    values = [
        "a",
        "é 漢字 𝄞 👩‍👩‍👧",
        "line\r\nline\ttab",
        "'quoted' [x] ? :y",
        "nul\0inside",
        " spaces ",
        None,
    ]
    _, got = round_trip(db, table, sql_type, values)
    same(got, values)


def test_empty_text(db, table):
    # 4D itself stores an empty Text as NULL.
    same(round_trip(db, table, "VARCHAR(100)", [""])[1], [""])
    assert round_trip(db, table, "TEXT", [""])[1] == [None]


def test_long_text(db, table):
    values = ["𝄞é" * 50_000]
    same(round_trip(db, table, "TEXT", values)[1], values)


@pytest.mark.parametrize("size", [1, 255, 65_536, 1_000_000])
def test_blob(db, table, size):
    values = [(bytes(range(256)) * (size // 256 + 1))[:size], None]
    code, got = round_trip(db, table, "BLOB", values)
    assert code == fourd.BINARY
    same(got, values)


def test_empty_blob(db, table):
    assert round_trip(db, table, "BLOB", [b""])[1] in ([None], [b""])


def test_timestamp(db, table):
    values = [
        datetime.date(2024, 2, 29),
        datetime.datetime(2024, 2, 29, 10, 11, 12, 123000),
        datetime.date(1, 1, 1),
        datetime.datetime(9999, 12, 31, 23, 59, 59, 999000),
        None,
    ]
    code, got = round_trip(db, table, "TIMESTAMP", values)
    assert code == fourd.DATETIME
    same(got, values)


def test_midnight_is_a_date(db, table):
    same(
        round_trip(db, table, "TIMESTAMP", [datetime.datetime(2024, 2, 29)])[1], [datetime.date(2024, 2, 29)]
    )


def test_duration(db, table):
    values = [
        datetime.timedelta(0),
        datetime.timedelta(hours=23, minutes=59, seconds=59, milliseconds=999),
        datetime.timedelta(hours=100),
        datetime.timedelta(hours=-1),
        None,
    ]
    code, got = round_trip(db, table, "INTERVAL", values)
    assert code is TypeCode.TIME
    same(got, values)
    got = round_trip(db, table, "INTERVAL", [datetime.time(8, 30)])[1]
    same(got, [datetime.timedelta(hours=8, minutes=30)])


def test_dates_in_conditions(db, table):
    day, moment = datetime.date(2024, 2, 29), datetime.datetime(2024, 2, 29, 10, 11, 12, 123000)
    round_trip(db, table, "TIMESTAMP", [day, moment])
    assert db.execute("SELECT id FROM Type_TIMESTAMP WHERE v = ?", (day,)).fetchall() == [(0,)]
    assert db.execute("SELECT id FROM Type_TIMESTAMP WHERE v = ?", (moment,)).fetchall() == [(1,)]
    assert db.execute("SELECT id FROM Type_TIMESTAMP WHERE v > ?", (day,)).fetchall() == [(1,)]


def test_uuid(db, table):
    value = uuid.UUID("12345678-9abc-def0-1234-56789abcdef0")
    same(round_trip(db, table, "UUID", [value, str(value)])[1], [value.hex.upper()] * 2)
    assert db.execute("SELECT id FROM Type_UUID WHERE v = ? ORDER BY id", (value,)).fetchall() == [(0,), (1,)]


def test_picture_and_object(db):
    # Neither can be written through SQL; the fixture has made them.
    cursor = db.execute("SELECT label, photo, extra FROM Types")
    label, photo, extra = cursor.fetchone()
    assert label == "seed"
    assert photo.startswith(b"\x89PNG\r\n\x1a\n")
    assert isinstance(extra, bytes) and extra
    assert [column[1] for column in cursor.description] == [TypeCode.ALPHA, TypeCode.PICTURE, TypeCode.OBJECT]


def test_picture_in_no_wanted_format(connect):
    db = connect(autocommit=True, image_types="jpg")
    assert db.execute("SELECT photo FROM Types").fetchone() in [(None,), (ANYTHING,)]
