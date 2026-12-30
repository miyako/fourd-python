import pytest

import fourd
from fourd._sql import arrange, join, parse


@pytest.mark.parametrize(
    ("sql", "count"),
    [
        ("SELECT ? FROM t", 1),
        ("SELECT '?' FROM t WHERE a = ?", 1),
        ("SELECT 'it''s ?' FROM t", 0),
        ('SELECT "?" FROM t', 0),
        ("SELECT [a?b] FROM [c:d] WHERE x = ?", 1),
        ("SELECT a -- ?\n FROM t WHERE b = ?", 1),
        ("SELECT a /* ? ' */ FROM t WHERE b = ?", 1),
        ("SELECT a FROM t WHERE b = '12:30' AND c = ?", 1),
        ("SELECT a FROM t; -- done?", 0),
        ("SELECT 'open ?", 0),
    ],
)
def test_question_marks(sql, count):
    statement = parse(sql)
    assert len(statement.pieces) - 1 == count
    assert join(statement, [False] * count) == sql


def test_names():
    statement = parse("SELECT a FROM t WHERE b = :b AND c = :c AND d = :b AND e = ':x'")
    assert arrange(statement, {"b": 1, "c": 2, "unused": 3}) == [1, 2, 1]
    assert join(statement, [False, True, False]) == (
        "SELECT a FROM t WHERE b = ? AND c = NULL AND d = ? AND e = ':x'"
    )


@pytest.mark.parametrize(
    ("sql", "parameters"),
    [
        ("SELECT ? FROM t", None),
        ("SELECT ? FROM t", (1, 2)),
        ("SELECT ? FROM t", {"a": 1}),
        ("SELECT ? FROM t", "a"),
        ("SELECT ? FROM t", 5),
        ("SELECT :a FROM t", (1,)),
        ("SELECT :a FROM t", {"b": 1}),
    ],
)
def test_wrong_parameters(sql, parameters):
    with pytest.raises(fourd.ProgrammingError) as caught:
        arrange(parse(sql), parameters)
    assert caught.value.sqlstate == "07002"


@pytest.mark.parametrize(
    ("sql", "error"),
    [
        ("", fourd.ProgrammingError),
        (" -- only a comment", fourd.ProgrammingError),
        ("SELECT ?, :a FROM t", fourd.ProgrammingError),
        ("SELECT 1 FROM t\0", fourd.ProgrammingError),
        ("DELETE FROM a; DELETE FROM b", fourd.NotSupportedError),
    ],
)
def test_wrong_statements(sql, error):
    with pytest.raises(error):
        parse(sql)


@pytest.mark.parametrize(
    ("sql", "many"),
    [
        ("/* a */ -- b\n update t SET a = 1", True),
        ("DELETE FROM t", True),
        ("INSERT INTO t (a, b) SELECT a, b FROM u", True),
        ("INSERT INTO t (a) VALUES (1), (2)", True),
        ("INSERT INTO t (a, b) VALUES (UPPER('x'), ?)", False),
        ("INSERT INTO [select] (a) VALUES ('),(SELECT')", False),
        ("INSERT INTO t (a) VALUES (1) -- , SELECT", False),
        ("SELECT a, b FROM t", False),
        ("CREATE TABLE t (a INT32, b INT32)", False),
    ],
)
def test_statements_that_change_many_rows(sql, many):
    assert parse(sql).changes_many is many
