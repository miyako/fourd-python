"""The driver for asyncio. Each connection does its work in a thread of its own.

Cancelling a task that waits for the server breaks the connection, as 4D has no
other way to stop a statement.
"""

from __future__ import annotations

import asyncio
import functools
from collections.abc import AsyncIterator, Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from types import TracebackType
from typing import TYPE_CHECKING, Any, TypeVar

from . import _connection, _cursor
from ._cursor import Column, Parameters
from ._rows import RowFactory

if TYPE_CHECKING:
    from typing_extensions import Self

__all__ = ["Connection", "Cursor", "connect"]

T = TypeVar("T")


async def _call(executor: ThreadPoolExecutor, cancel: Callable[[], None], function: Callable[[], T]) -> T:
    work = executor.submit(function)
    future = asyncio.wrap_future(work)
    try:
        return await asyncio.shield(future)
    except asyncio.CancelledError:
        # What has not begun yet is dropped; what runs is broken off.
        if not work.cancel():
            cancel()
            await asyncio.wait([future])
            if not future.cancelled():
                future.exception()  # was seen, and is replaced by the cancellation
        raise


class Cursor:
    """The asynchronous counterpart of :class:`fourd.Cursor`."""

    def __init__(self, connection: Connection, cursor: _cursor.Cursor) -> None:
        self._connection = connection
        self._cursor = cursor

    @property
    def connection(self) -> Connection:
        return self._connection

    @property
    def closed(self) -> bool:
        return self._cursor.closed

    @property
    def description(self) -> tuple[Column, ...] | None:
        return self._cursor.description

    @property
    def rowcount(self) -> int:
        return self._cursor.rowcount

    @property
    def lastrowid(self) -> None:
        return None

    @property
    def arraysize(self) -> int:
        return self._cursor.arraysize

    @arraysize.setter
    def arraysize(self, value: int) -> None:
        self._cursor.arraysize = value

    async def execute(self, operation: str, parameters: Parameters | None = None) -> Self:
        await self._connection._run(self._cursor.execute, operation, parameters)
        return self

    async def executemany(self, operation: str, seq_of_parameters: Iterable[Parameters]) -> Self:
        await self._connection._run(self._cursor.executemany, operation, seq_of_parameters)
        return self

    async def fetchone(self) -> Any:
        return await self._connection._run(self._cursor.fetchone)

    async def fetchmany(self, size: int | None = None) -> list[Any]:
        return await self._connection._run(self._cursor.fetchmany, size)

    async def fetchall(self) -> list[Any]:
        return await self._connection._run(self._cursor.fetchall)

    async def __aiter__(self) -> AsyncIterator[Any]:
        while rows := await self.fetchmany(100):
            for row in rows:
                yield row

    async def close(self) -> None:
        if not self.closed:
            await self._connection._run(self._cursor.close)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.close()


class Connection:
    """The asynchronous counterpart of :class:`fourd.Connection`."""

    def __init__(self, connection: _connection.Connection, executor: ThreadPoolExecutor) -> None:
        self._connection = connection
        self._executor = executor

    async def _run(self, function: Callable[..., T], *arguments: Any) -> T:
        self._connection._check_open()
        return await _call(
            self._executor, self._connection.interrupt, functools.partial(function, *arguments)
        )

    @property
    def closed(self) -> bool:
        return self._connection.closed

    @property
    def connected(self) -> bool:
        return self._connection.connected

    @property
    def tls_active(self) -> bool:
        return self._connection.tls_active

    @property
    def in_transaction(self) -> bool:
        return self._connection.in_transaction

    @property
    def autocommit(self) -> bool:
        return self._connection.autocommit

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        self._connection.autocommit = value

    def cursor(self, *, row_factory: RowFactory | None = None) -> Cursor:
        return Cursor(self, self._connection.cursor(row_factory=row_factory))

    async def execute(self, operation: str, parameters: Parameters | None = None) -> Cursor:
        return await self.cursor().execute(operation, parameters)

    async def commit(self) -> None:
        await self._run(self._connection.commit)

    async def rollback(self) -> None:
        await self._run(self._connection.rollback)

    async def close(self) -> None:
        if not self.closed:
            try:
                await self._run(self._connection.close)
            finally:
                self._executor.shutdown(wait=False)

    def interrupt(self) -> None:
        """Break the connection. Whoever waits for it gets an error."""
        self._connection.interrupt()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if not self.closed:
                await self._run(self._connection.__exit__, exc_type, exc, traceback)
        finally:
            self._executor.shutdown(wait=False)


async def connect(*arguments: Any, **options: Any) -> Connection:
    """Connect with the arguments of :func:`fourd.connect`."""
    executor = ThreadPoolExecutor(1, thread_name_prefix="fourd")
    opened: list[_connection.Connection] = []
    abandoned = False

    def open_connection() -> _connection.Connection:
        connection = _connection.connect(*arguments, **options)
        opened.append(connection)
        if abandoned:
            connection.close()
        return connection

    try:
        future = asyncio.get_running_loop().run_in_executor(executor, open_connection)
        return Connection(await asyncio.shield(future), executor)
    except BaseException:
        # A connection attempt cannot be broken off; it ends by its timeout.
        abandoned = True
        for connection in opened:
            executor.submit(connection.close)
        executor.shutdown(wait=False)
        raise
