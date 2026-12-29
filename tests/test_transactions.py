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
    # Not a duplicate key: outside of a transaction 4D would refuse it from then
    # on, even once the row is gone.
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
