import pytest

import fourd

CASES = [
    ("SELECT id FROM Missing", (), fourd.ProgrammingError, "42S02", 1101),
    ("SELECT missing FROM Errors", (), fourd.ProgrammingError, "42S22", 1102),
    ("SELECT id FROM Errors WHERE name = ?", (1,), fourd.ProgrammingError, "HY004", 1108),
    ("SELECT id FROM Errors WHERE", (), fourd.ProgrammingError, "42000", 1301),
    ("SELECT id FROM Errors WHERE name != 'a'", (), fourd.ProgrammingError, "42000", 1605),
    ("INSERT INTO Errors (name) VALUES ('b')", (), fourd.IntegrityError, "23000", 1248),
    ("INSERT INTO Errors (id, name) VALUES (2)", (), fourd.ProgrammingError, "21S01", 1132),
    ("UPDATE Errors SET born = ? WHERE id = 1", ("yesterday",), fourd.DataError, "22007", None),
    ("SELECT id FROM Errors WHERE id = 1 / 0", (), fourd.DataError, "22012", 1113),
    ("CREATE TABLE Errors (id INT32)", (), fourd.ProgrammingError, "42S01", 1136),
]


@pytest.mark.parametrize(
    ("sql", "parameters", "kind", "sqlstate", "code"), CASES, ids=[f"{c[3]}-{c[4]}" for c in CASES]
)
def test_statements(db, table, sql, parameters, kind, sqlstate, code):
    table("Errors", "id INT32 NOT NULL, name VARCHAR(20), born TIMESTAMP, PRIMARY KEY (id)")
    db.execute("INSERT INTO Errors (id, name) VALUES (1, 'a')")
    with pytest.raises(fourd.Error) as caught:
        db.execute(sql, parameters)
    error = caught.value
    assert (type(error), error.sqlstate) == (kind, sqlstate)
    assert error.code == code if code else 1500 < error.code < 1600
    assert str(error.code) in str(error)
    assert db.execute("SELECT id FROM Errors").fetchall() == [(1,)]


def test_lone_surrogate_in_a_statement(db):
    with pytest.raises(fourd.ProgrammingError):
        db.execute("SELECT id FROM Types WHERE label = '\ud800'")


def test_locked_record(db, table, connect):
    table("Locked", "id INT32 NOT NULL, name VARCHAR(20), PRIMARY KEY (id)")
    db.execute("INSERT INTO Locked (id, name) VALUES (1, 'a')")
    first = connect()
    first.execute("UPDATE Locked SET name = 'b' WHERE id = 1")
    with pytest.raises(fourd.OperationalError) as caught:
        db.execute("UPDATE Locked SET name = 'c' WHERE id = 1")
    assert caught.value.code == 1221
    first.rollback()


def test_wrong_password(address):
    with pytest.raises(fourd.OperationalError) as caught:
        fourd.connect(address[0], "Nobody", "wrong", port=address[1])
    assert caught.value.sqlstate[:2] in ("08", "28")
