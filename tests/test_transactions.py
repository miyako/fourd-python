import pytest

import fourd


@pytest.fixture
def seen(db, table):
    """Create a table and return a function that reads it from outside."""
    table("Trans", "id INT32 NOT NULL, PRIMARY KEY (id)")
    return lambda: [row[0] for row in db.execute("SELECT id FROM Trans ORDER BY id")]


def insert(connection, number):
    connection.execute("INSERT INTO Trans (id) VALUES (?)", (number,))


def test_commit_and_rollback(seen, connect):
    db = connect()
    assert not db.in_transaction
    db.commit()
    db.rollback()
    insert(db, 1)
    assert db.in_transaction
    assert seen() == []
    db.commit()
    assert not db.in_transaction
    assert seen() == [1]
    insert(db, 2)
    db.rollback()
    assert seen() == [1]


def test_with(seen, connect):
    with connect() as db:
        insert(db, 1)
    assert db.closed
    assert seen() == [1]
    with pytest.raises(ZeroDivisionError), connect() as db:
        insert(db, 2)
        _ = 1 / 0
    assert db.closed
    assert seen() == [1]


def test_close_rolls_back(seen, connect):
    db = connect()
    insert(db, 1)
    db.close()
    assert seen() == []


@pytest.mark.parametrize(
    "statement", ["INSERT INTO Trans (id) VALUES (1)", "SELECT nothing FROM Trans", "NONSENSE"]
)
def test_a_failed_statement_undoes_the_transaction(seen, connect, statement):
    db = connect()
    insert(db, 1)
    with pytest.raises(fourd.DatabaseError):
        db.execute(statement)
    # 4D would run this outside of any transaction, so the driver refuses.
    with pytest.raises(fourd.InternalError) as caught:
        insert(db, 2)
    assert caught.value.sqlstate == "25P02"
    with pytest.raises(fourd.InternalError):
        db.commit()
    db.rollback()
    insert(db, 3)
    db.commit()
    assert seen() == [3]


def test_a_wrong_parameter_does_not(seen, connect):
    db = connect()
    insert(db, 1)
    with pytest.raises(fourd.ProgrammingError):
        db.execute("INSERT INTO Trans (id) VALUES (?)", ())
    db.commit()
    assert seen() == [1]


def test_autocommit(seen, connect):
    db = connect(autocommit=True)
    insert(db, 1)
    assert not db.in_transaction
    assert seen() == [1]
    with pytest.raises(fourd.ProgrammingError):
        db.execute("SELECT nothing FROM Trans")
    insert(db, 2)
    db.execute("START TRANSACTION")
    insert(db, 3)
    db.execute("ROLLBACK TRANSACTION")
    assert seen() == [1, 2]
    db.autocommit = False
    with pytest.raises(fourd.ProgrammingError):
        db.execute("START TRANSACTION")
    insert(db, 4)
    with pytest.raises(fourd.ProgrammingError):
        db.autocommit = True
    db.rollback()
    db.autocommit = True


def test_what_starts_one(seen, connect):
    db = connect()
    # Rows for a table created in the same transaction would be refused.
    db.execute("DROP TABLE IF EXISTS TransTable")
    db.execute("CREATE TABLE TransTable (id INT32 NOT NULL, PRIMARY KEY (id))")
    db.execute("SELECT id FROM TransTable")
    assert not db.in_transaction
    db.execute("INSERT INTO TransTable (id) VALUES (1)")
    assert db.in_transaction
    db.rollback()
    assert db.execute("SELECT id FROM TransTable").fetchall() == []
    db.execute("SELECT id FROM Trans FOR UPDATE")
    assert db.in_transaction
    db.rollback()
    with pytest.raises(fourd.ProgrammingError):
        db.execute("SELECT nothing FROM Trans")
    insert(db, 1)  # nothing was undone, so there is nothing to roll back
    db.commit()
    db.execute("DROP TABLE TransTable")


# ---- transactions started in SQL ----

BAD = {
    "duplicate": "INSERT INTO Trans (id) VALUES (2)",
    "syntax": "SELEC",
    "column": "SELECT nothing FROM Trans",
}


@pytest.fixture
def auto(seen, connect):
    """A connection with autocommit, and one row.

    The tests do not repeat its key in a transaction. 4D would refuse that key
    from then on, even once the row is gone.
    """
    db = connect(autocommit=True)
    insert(db, 0)
    return db


@pytest.mark.parametrize("bad", BAD)
def test_sql_transaction_fails(seen, auto, bad):
    auto.execute("/* by hand */ start transaction")
    assert auto.in_transaction
    insert(auto, 2)
    with pytest.raises(fourd.DatabaseError):
        auto.execute(BAD[bad])
    # 4D would store this at once, and ROLLBACK would not undo it.
    with pytest.raises(fourd.InternalError) as caught:
        insert(auto, 3)
    assert caught.value.sqlstate == "25P02"
    with pytest.raises(fourd.InternalError):
        auto.execute("COMMIT TRANSACTION")
    assert auto.in_transaction
    auto.execute("ROLLBACK TRANSACTION")
    assert not auto.in_transaction
    assert seen() == [0]
    insert(auto, 4)
    assert seen() == [0, 4]


def test_sql_transaction_ended_by_methods(seen, auto):
    auto.execute("START TRANSACTION")
    insert(auto, 2)
    with pytest.raises(fourd.ProgrammingError):
        auto.autocommit = False
    auto.rollback()
    assert not auto.in_transaction
    assert seen() == [0]
    auto.execute("START TRANSACTION")
    insert(auto, 3)
    auto.commit()
    assert seen() == [0, 3]
    auto.execute("COMMIT TRANSACTION")  # one too many does no harm
    auto.execute("START TRANSACTION")
    insert(auto, 4)
    auto.execute("COMMIT TRANSACTION")
    assert not auto.in_transaction
    assert seen() == [0, 3, 4]


def test_sql_transaction_in_with(seen, connect):
    with connect(autocommit=True) as db:
        db.execute("START TRANSACTION")
        insert(db, 1)
    assert seen() == [1]
    with pytest.raises(ZeroDivisionError), connect(autocommit=True) as db:
        db.execute("START TRANSACTION")
        insert(db, 2)
        _ = 1 / 0
    assert seen() == [1]


def test_nested_sql_transactions(seen, auto):
    auto.execute("START TRANSACTION")
    insert(auto, 2)
    auto.execute("START TRANSACTION")
    insert(auto, 3)
    auto.execute("ROLLBACK TRANSACTION")
    assert auto.in_transaction
    auto.execute("START TRANSACTION")
    insert(auto, 4)
    auto.execute("COMMIT TRANSACTION")
    assert auto.in_transaction
    assert seen() == [0]
    auto.execute("COMMIT TRANSACTION")
    assert not auto.in_transaction
    assert seen() == [0, 2, 4]
    for number, end in ((5, auto.commit), (6, auto.rollback)):
        auto.execute("START TRANSACTION")
        auto.execute("START TRANSACTION")
        insert(auto, number)
        end()  # ends both
        assert not auto.in_transaction
        assert seen() == [0, 2, 4, 5]
    insert(auto, 7)
    assert seen() == [0, 2, 4, 5, 7]


@pytest.mark.parametrize("bad", BAD)
def test_nested_sql_transaction_fails(seen, auto, bad):
    auto.execute("START TRANSACTION")
    auto.execute("START TRANSACTION")
    insert(auto, 2)
    auto.execute("COMMIT TRANSACTION")
    auto.execute("START TRANSACTION")
    insert(auto, 3)
    with pytest.raises(fourd.DatabaseError):
        auto.execute(BAD[bad])
    # Some errors end the inner transaction and some do not, so this may have ended the outer one.
    auto.execute("ROLLBACK TRANSACTION")
    with pytest.raises(fourd.InternalError):
        insert(auto, 4)
    auto.execute("ROLLBACK TRANSACTION")
    assert not auto.in_transaction
    assert seen() == [0]
    insert(auto, 5)
    assert seen() == [0, 5]


# ---- statements outside of a transaction ----


@pytest.fixture
def rows(db, table):
    """Rows whose n makes ``100 / n`` fail halfway, and a function that reads v from outside."""
    table("TransRows", "id INT32 NOT NULL, n INT32, v INT32, PRIMARY KEY (id)")
    db.cursor().executemany(
        "INSERT INTO TransRows (id, n, v) VALUES (?, ?, 7)", [(1, 1), (2, 2), (3, 0), (4, 5)]
    )
    return lambda: [row[0] for row in db.execute("SELECT v FROM TransRows ORDER BY id")]


def test_all_rows_or_none(rows, connect):
    db = connect(autocommit=True)
    for statement, parameters in (
        ("UPDATE TransRows SET v = 100 / n", ()),
        ("-- all\nupdate TransRows SET v = :x / n", {"x": 100}),
    ):
        with pytest.raises(fourd.DataError) as caught:
            db.execute(statement, parameters)
        assert caught.value.code == 1113
        assert rows() == [7, 7, 7, 7]
        assert not db.in_transaction
    assert db.execute("UPDATE TransRows SET v = ? WHERE id < 3", (8,)).rowcount == 2
    assert rows() == [8, 8, 7, 7]
    with pytest.raises(fourd.DataError):
        db.execute("DELETE FROM TransRows WHERE 100 / n > 0")
    assert rows() == [8, 8, 7, 7]
    assert db.execute("DELETE FROM TransRows WHERE id > 2").rowcount == 2
    assert rows() == [8, 8]


def test_all_of_a_copy_or_nothing(rows, db, table, connect):
    # This table has never held a record.
    table("TransCopy", "id INT32 NOT NULL, PRIMARY KEY (id)")
    auto = connect(autocommit=True)
    with pytest.raises(fourd.DatabaseError):
        auto.execute("INSERT INTO TransCopy (id) SELECT v FROM TransRows")
    assert db.execute("SELECT id FROM TransCopy").fetchall() == []
    assert auto.execute("INSERT INTO TransCopy (id) SELECT id FROM TransRows").rowcount == 4
    assert [row[0] for row in db.execute("SELECT id FROM TransCopy ORDER BY id")] == [1, 2, 3, 4]


def test_all_of_several_new_rows_or_none(seen, auto):
    with pytest.raises(fourd.DatabaseError):
        auto.execute("INSERT INTO Trans (id) VALUES (?), (?), (?)", (21, 22, 21))
    assert seen() == [0]
    assert auto.execute("INSERT INTO Trans (id) VALUES (?), (?)", (4, 5)).rowcount == 2
    assert seen() == [0, 4, 5]


def test_executemany_outside_of_a_transaction(rows, connect):
    db = connect(autocommit=True)
    with pytest.raises(fourd.DataError):
        db.cursor().executemany("UPDATE TransRows SET v = ? / n WHERE id >= ?", [(50, 4), (100, 1), (9, 4)])
    # Each execution is a statement of its own: the first stays, the second is undone.
    assert rows() == [7, 7, 7, 10]


def test_all_rows_or_none_inside_a_transaction(rows, connect):
    db = connect()
    db.execute("UPDATE TransRows SET v = 1 WHERE id = 4")
    with pytest.raises(fourd.DataError):
        db.execute("UPDATE TransRows SET v = 100 / n")
    with pytest.raises(fourd.InternalError):
        db.commit()
    db.rollback()
    assert rows() == [7, 7, 7, 7]
