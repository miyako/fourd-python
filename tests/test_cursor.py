import pytest

import fourd


@pytest.fixture
def numbers(db, table):
    table("Numbers", "id INT32 NOT NULL, name VARCHAR(20), PRIMARY KEY (id)")
    db.execute("INSERT INTO Numbers (id, name) VALUES " + ", ".join(f"({n}, 'n{n}')" for n in range(25)))
    return db


def test_description_and_rowcount(numbers):
    cursor = numbers.cursor()
    assert (cursor.description, cursor.rowcount, cursor.lastrowid) == (None, -1, None)
    cursor.execute("SELECT id AS First, name FROM Numbers WHERE id < ?", (3,))
    assert [column[0] for column in cursor.description] == ["First", "NAME"]
    assert all(len(column) == 7 for column in cursor.description)
    assert cursor.rowcount == 3
    cursor.execute("UPDATE Numbers SET name = 'x' WHERE id < 2")
    assert (cursor.description, cursor.rowcount) == (None, 2)
    with pytest.raises(fourd.ProgrammingError):
        cursor.fetchone()
    with pytest.raises(fourd.ProgrammingError):
        cursor.fetchall()


@pytest.mark.parametrize("page_size", [1, 7, 25, 100])
def test_paging(numbers, connect, page_size):
    db = connect(page_size=page_size, autocommit=True)
    rows = [(n, f"n{n}") for n in range(25)]
    sql = "SELECT id, name FROM Numbers ORDER BY id"
    assert db.execute(sql).fetchall() == rows
    assert list(db.execute(sql)) == rows
    cursor = db.execute(sql)
    assert cursor.fetchone() == rows[0]
    assert cursor.fetchmany() == rows[1:2]
    assert cursor.fetchmany(10) == rows[2:12]
    assert cursor.fetchmany(0) == []
    assert cursor.fetchall() == rows[12:]
    assert (cursor.fetchone(), cursor.fetchmany(5), cursor.fetchall()) == (None, [], [])


def test_several_open_results(connect, numbers):
    db = connect(page_size=3, autocommit=True)
    sql = "SELECT id FROM Numbers WHERE id >= ? ORDER BY id"
    cursors = [db.execute(sql, (start,)) for start in (0, 5, 10)]
    assert [cursor.fetchmany(4) for cursor in cursors] == [
        [(n,) for n in range(start, start + 4)] for start in (0, 5, 10)
    ]
    cursors[1].close()
    assert len(cursors[0].fetchall()) == 21
    assert len(cursors[2].fetchall()) == 11


def test_empty_result(numbers):
    cursor = numbers.execute("SELECT id FROM Numbers WHERE id = 99")
    assert cursor.description is not None
    assert (cursor.rowcount, cursor.fetchall()) == (0, [])


def test_executemany(numbers):
    cursor = numbers.cursor()
    cursor.executemany("INSERT INTO Numbers (id, name) VALUES (?, ?)", [(100, "a"), (101, None)])
    assert cursor.rowcount == 2
    cursor.executemany("DELETE FROM Numbers WHERE id = :id", ({"id": n} for n in (100, 101, 102)))
    assert cursor.rowcount == 2
    cursor.executemany("DELETE FROM Numbers WHERE id = ?", [])
    assert cursor.rowcount == 0
    with pytest.raises(fourd.ProgrammingError):
        cursor.executemany("SELECT id FROM Numbers WHERE id = ?", [(1,)])


def test_null_in_a_condition(numbers):
    numbers.execute("UPDATE Numbers SET name = ? WHERE id = ?", (None, 3))
    assert numbers.execute("SELECT id FROM Numbers WHERE name IS NULL").fetchall() == [(3,)]


def test_row_factory(numbers, connect):
    db = connect(row_factory=fourd.dict_row)
    sql = "SELECT id, name AS Label FROM Numbers WHERE id < 2 ORDER BY id"
    rows = [{"ID": 0, "Label": "n0"}, {"ID": 1, "Label": "n1"}]
    assert db.execute(sql).fetchall() == rows
    assert db.execute(sql).fetchone() == rows[0]
    assert list(db.execute(sql)) == rows
    cursor = db.cursor(row_factory=lambda cursor: lambda row: None)
    assert list(cursor.execute(sql)) == [None, None]


def test_closed(db):
    with db.cursor() as cursor:
        cursor.execute("SELECT id FROM Types")
    assert cursor.closed
    cursor.close()
    for call in (cursor.fetchone, cursor.fetchall, lambda: cursor.execute("SELECT id FROM Types")):
        with pytest.raises(fourd.InterfaceError):
            call()
    cursor = db.execute("SELECT id FROM Types")
    db.close()
    db.close()
    for call in (cursor.fetchall, db.cursor, db.commit, db.rollback, db.__enter__):
        with pytest.raises(fourd.InterfaceError):
            call()
    cursor.close()
