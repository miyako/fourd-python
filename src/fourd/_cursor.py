"""Cursors."""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping, Sequence
from types import TracebackType
from typing import TYPE_CHECKING, Any

from . import _errors, _native
from ._errors import InterfaceError, ProgrammingError
from ._rows import RowFactory, RowMaker
from ._sql import arrange, join, parse
from ._types import TypeCode, to_primitive

if TYPE_CHECKING:
    from typing_extensions import Self

    from ._connection import Connection

Column = tuple[str, TypeCode, None, None, None, None, None]
Parameters = Sequence[Any] | Mapping[str, Any]


class Cursor:
    """Executes statements and reads their results, one page at a time."""

    def __init__(self, connection: Connection, *, row_factory: RowFactory | None = None) -> None:
        self._connection = connection
        self._closed = False
        self._result: _native.Result | None = None
        self._page: list[tuple[Any, ...]] = []
        self._position = 0
        self._make_row: RowMaker | None = None
        self._description: tuple[Column, ...] | None = None
        self._rowcount = -1
        self.arraysize = 1
        self.row_factory = row_factory

    def __repr__(self) -> str:
        return f"<fourd.Cursor {'closed' if self._closed else 'open'} at {id(self):#x}>"

    @property
    def connection(self) -> Connection:
        return self._connection

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def description(self) -> tuple[Column, ...] | None:
        """One tuple of name, type code and five times None for each column."""
        return self._description

    @property
    def rowcount(self) -> int:
        """Rows of a SELECT, or rows changed; -1 if nothing was executed."""
        return self._rowcount

    @property
    def lastrowid(self) -> None:
        """Always None, as 4D does not tell generated keys."""
        return None

    @property
    def rownumber(self) -> None:
        return None

    # ---- executing ----

    def execute(self, operation: str, parameters: Parameters | None = None) -> Self:
        """Execute a statement with ``?`` or ``:name`` placeholders."""
        self._check_open()
        self._reset()
        statement = parse(operation)
        values = [to_primitive(value) for value in arrange(statement, parameters)]
        self._connection._prepare_to_execute(statement)
        columns, self._rowcount, self._result = self._connection._run(
            join(statement, [value is None for value in values]),
            tuple(value for value in values if value is not None),
        )
        if columns is not None:
            self._description = tuple(
                (name, TypeCode(code), None, None, None, None, None) for name, code in columns
            )
            if self.row_factory is not None:
                self._make_row = self.row_factory(self)
        return self

    def executemany(self, operation: str, seq_of_parameters: Iterable[Parameters]) -> Self:
        """Execute the statement once for each set of parameters."""
        self._check_open()
        self._reset()
        total = 0
        for parameters in seq_of_parameters:
            self.execute(operation, parameters)
            if self._description is not None:
                self._reset()
                raise ProgrammingError("executemany() is not for statements that return rows")
            total += self._rowcount
        self._rowcount = total
        return self

    def setinputsizes(self, sizes: Sequence[Any]) -> None:
        """Do nothing, as PEP 249 allows."""

    def setoutputsize(self, size: int, column: int | None = None) -> None:
        """Do nothing, as PEP 249 allows."""

    # ---- fetching ----

    def fetchone(self) -> Any:
        """Return the next row, or None at the end."""
        if self._position >= len(self._page) and not self._next_page():
            return None
        row = self._page[self._position]
        self._position += 1
        return row if self._make_row is None else self._make_row(row)

    def fetchmany(self, size: int | None = None) -> list[Any]:
        """Return up to ``size`` rows; the default is ``arraysize``."""
        wanted = self.arraysize if size is None else size
        if wanted < 0:
            raise InterfaceError("The number of rows cannot be negative")
        rows: list[Any] = []
        while len(rows) < wanted:
            if self._position >= len(self._page) and not self._next_page():
                break
            taken = self._page[self._position : self._position + wanted - len(rows)]
            self._position += len(taken)
            rows += taken if self._make_row is None else map(self._make_row, taken)
        self._check_has_rows()
        return rows

    def fetchall(self) -> list[Any]:
        """Return all remaining rows."""
        rows: list[Any] = []
        while self._position < len(self._page) or self._next_page():
            taken = self._page[self._position :] if self._position else self._page
            self._position = len(self._page)
            rows += taken if self._make_row is None else map(self._make_row, taken)
        return rows

    def __iter__(self) -> Iterator[Any]:
        return self

    def __next__(self) -> Any:
        # Not "row is None", which a row factory may return.
        if self._position >= len(self._page) and not self._next_page():
            raise StopIteration
        return self.fetchone()

    # ---- closing ----

    def close(self) -> None:
        """Release the result. The cursor cannot be used afterwards."""
        if not self._closed:
            try:
                self._reset()
            finally:
                self._closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    # ---- internals ----

    def _check_open(self) -> None:
        if self._closed:
            raise InterfaceError("The cursor is closed")
        self._connection._check_open()

    def _check_has_rows(self) -> None:
        self._check_open()
        if self._description is None:
            raise ProgrammingError("There is no result to fetch from; the last statement was not a SELECT")

    def _reset(self) -> None:
        result, self._result = self._result, None
        self._page = []
        self._position = 0
        self._make_row = None
        self._description = None
        self._rowcount = -1
        if result is not None:
            result.close()

    def _next_page(self) -> bool:
        self._check_has_rows()
        self._page = []
        self._position = 0
        if self._result is None:
            return False
        try:
            self._page = self._result.next_page() or []
        except _native.Error as e:
            raise _errors.from_native(e) from None
        return bool(self._page)
