"""Finds the placeholders in a statement and puts the parameters in order."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from functools import lru_cache
from typing import Any, Literal, NamedTuple

from ._errors import NotSupportedError, ProgrammingError

TransactionWord = Literal["START", "COMMIT", "ROLLBACK"]

# Whatever may hide a "?", ":name" or ";" comes first. An unterminated literal
# or comment runs to the end; 4D reports it better than the driver could.
_TOKEN = re.compile(
    r"""
      (?P<space>   \s+ | --[^\n]* | /\*.*?(?:\*/|\Z) )
    | (?P<quoted>  '[^']*(?:'|\Z) | "[^"]*(?:"|\Z) | \[[^\]]*(?:\]|\Z) )
    | (?P<mark>    \? )
    | :(?P<name>   [A-Za-z0-9_]+ )
    | (?P<end>     ; )
    | (?P<word>    [A-Za-z_][A-Za-z0-9_]* )
    | (?P<other>   . )
    """,
    re.VERBOSE | re.DOTALL,
)
_TRANSACTION_WORDS: dict[str, TransactionWord] = {
    "START": "START",
    "COMMIT": "COMMIT",
    "ROLLBACK": "ROLLBACK",
}
_DDL_WORDS = frozenset({"CREATE", "ALTER", "DROP"})


class Statement(NamedTuple):
    pieces: tuple[str, ...]
    """The text around the placeholders, one piece more than there are of them."""
    names: tuple[str, ...] | None
    """The name of each placeholder, or None if they are question marks."""
    controls_transaction: TransactionWord | None
    """The first word, if the statement starts or ends a transaction."""
    needs_transaction: bool
    """Whether it takes part in a transaction.

    A plain SELECT reads what is committed, inside of a transaction or not. 4D
    does not undo changes of the schema, and refuses rows for a table that was
    created in the same transaction.
    """
    changes_many: bool
    """Whether it can fail when some of its rows are changed already."""


@lru_cache(maxsize=512)
def parse(sql: str) -> Statement:
    if "\0" in sql:
        raise ProgrammingError("The statement contains a NUL character", sqlstate="42000")
    pieces: list[str] = []
    names: list[str] = []
    named: bool | None = None
    ended = False
    first_word: str | None = None
    harmless = True
    many_rows = False
    parentheses = 0
    done = 0
    for match in _TOKEN.finditer(sql):
        kind = match.lastgroup
        if kind == "space":
            continue
        if kind == "end":
            ended = True
            continue
        if ended:
            raise NotSupportedError("Statements have to be executed one at a time", sqlstate="HYC00")
        if first_word is None:
            first_word = match.group().upper() if kind == "word" else ""
        # INSERT ... SELECT, or a comma as in VALUES (1), (2)
        if kind == "word" and match.group().upper() == "SELECT":
            many_rows = True
        elif kind == "other":
            parentheses += {"(": 1, ")": -1}.get(match.group(), 0)
            many_rows = many_rows or (match.group() == "," and parentheses == 0)
        # SELECT ... FOR UPDATE locks records; {fn ...} calls a method of the database.
        if match.group() == "{" or (kind == "word" and match.group().upper() == "UPDATE"):
            harmless = False
        if kind in ("mark", "name"):
            if named is not None and named != (kind == "name"):
                raise ProgrammingError("? and :name placeholders cannot be mixed", sqlstate="07002")
            named = kind == "name"
            pieces.append(sql[done : match.start()])
            names.append(match.group("name") or "")
            done = match.end()
    if first_word is None:
        raise ProgrammingError("The statement is empty", sqlstate="42000")
    pieces.append(sql[done:])
    return Statement(
        tuple(pieces),
        tuple(names) if named else None,
        _TRANSACTION_WORDS.get(first_word),
        first_word not in _DDL_WORDS and not (first_word == "SELECT" and harmless),
        first_word in ("UPDATE", "DELETE") or (first_word == "INSERT" and many_rows),
    )


def arrange(statement: Statement, parameters: Sequence[Any] | Mapping[str, Any] | None) -> Sequence[Any]:
    """Return one value for each placeholder, in the order of the text."""
    count = len(statement.pieces) - 1
    if parameters is None:
        parameters = ()
    if isinstance(parameters, Mapping):
        if statement.names is None:
            if count:
                raise ProgrammingError("? placeholders need a sequence, not a mapping", sqlstate="07002")
            return ()
        try:
            return [parameters[name] for name in statement.names]
        except KeyError as e:
            raise ProgrammingError(f"No value for the placeholder :{e.args[0]}", sqlstate="07002") from None
    if isinstance(parameters, (str, bytes, bytearray)) or not isinstance(parameters, Sequence):
        raise ProgrammingError("Parameters have to be a sequence or a mapping", sqlstate="07002")
    if statement.names is not None:
        raise ProgrammingError(":name placeholders need a mapping", sqlstate="07002")
    if len(parameters) != count:
        raise ProgrammingError(
            f"The statement has {count} placeholders, but {len(parameters)} parameters were given",
            sqlstate="07002",
        )
    return parameters


def join(statement: Statement, is_null: Sequence[bool]) -> str:
    """Write the statement as 4D takes it: it accepts no NULL as a parameter."""
    parts = [statement.pieces[0]]
    for null, piece in zip(is_null, statement.pieces[1:], strict=True):
        parts.append("NULL" if null else "?")
        parts.append(piece)
    return "".join(parts)
