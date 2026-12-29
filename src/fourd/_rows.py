"""What a row looks like."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ._cursor import Cursor

RowMaker = Callable[[tuple[Any, ...]], Any]
RowFactory = Callable[["Cursor"], RowMaker]
"""Called once per result with its cursor; returns what turns a tuple into a row."""


def dict_row(cursor: Cursor) -> RowMaker:
    """Rows as dictionaries, with the column names as 4D returns them."""
    names = [column[0] for column in cursor.description or ()]

    def make(row: tuple[Any, ...]) -> dict[str, Any]:
        return dict(zip(names, row, strict=True))

    return make
