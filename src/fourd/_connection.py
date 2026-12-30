"""Connections."""

from __future__ import annotations

import contextlib
import os
import warnings
from types import TracebackType
from typing import TYPE_CHECKING, Literal

from . import _errors, _native
from ._cursor import Cursor, Parameters
from ._errors import InterfaceError, InternalError, ProgrammingError
from ._rows import RowFactory
from ._sql import Statement
from ._tls import default_ca_file
from ._types import Primitive

if TYPE_CHECKING:
    from typing_extensions import Self

SSLMode = Literal["disabled", "preferred", "required", "verify_ca", "verify_full"]
_SSL_MODES: dict[str, int] = {"disabled": 0, "preferred": 1, "required": 2, "verify_ca": 3, "verify_full": 4}
# Columns, number of rows and result, as _native.Connection.execute() returns them.
_Outcome = tuple[tuple[tuple[str, int], ...] | None, int, _native.Result | None]
_MAX_INT = 2**31 - 1
_MAX_SECONDS = _MAX_INT // 1000


class Connection:
    """A session with a 4D SQL server. Create it with :func:`fourd.connect`.

    Used in a ``with`` statement it commits, or rolls back after an exception,
    and is closed in both cases.
    """

    Warning = _errors.Warning
    Error = _errors.Error
    InterfaceError = _errors.InterfaceError
    DatabaseError = _errors.DatabaseError
    DataError = _errors.DataError
    OperationalError = _errors.OperationalError
    IntegrityError = _errors.IntegrityError
    InternalError = _errors.InternalError
    ProgrammingError = _errors.ProgrammingError
    NotSupportedError = _errors.NotSupportedError

    def __init__(
        self,
        native: _native.Connection,
        *,
        address: str,
        autocommit: bool = False,
        row_factory: RowFactory | None = None,
    ) -> None:
        self._native = native
        self._address = address
        self._closed = False
        self._autocommit = autocommit
        # Transactions that were started and not ended; those started in SQL can be nested.
        self._depth = 0
        # Whether 4D may have undone one of them. An error ends the innermost in most cases,
        # but not in all, and 4D does not tell.
        self._failed = False
        self.row_factory = row_factory

    def __repr__(self) -> str:
        state = "closed" if self._closed else "open" if self._native.connected else "lost"
        return f"<fourd.Connection to {self._address}, {state}>"

    # ---- state ----

    @property
    def closed(self) -> bool:
        """Whether :meth:`close` was called."""
        return self._closed

    @property
    def connected(self) -> bool:
        """Whether the connection was usable when it was last used."""
        return self._native.connected

    @property
    def tls_active(self) -> bool:
        """Whether the connection is encrypted."""
        return self._native.tls_active

    @property
    def in_transaction(self) -> bool:
        """Whether there is something to commit or to roll back."""
        return self._depth > 0 and self._native.connected

    @property
    def autocommit(self) -> bool:
        """Whether each statement takes effect at once, unless a transaction was started in SQL."""
        return self._autocommit

    @autocommit.setter
    def autocommit(self, value: bool) -> None:
        if value != self._autocommit and self.in_transaction:
            raise ProgrammingError("autocommit cannot be changed inside a transaction")
        self._autocommit = bool(value)

    # ---- PEP 249 ----

    def cursor(self, *, row_factory: RowFactory | None = None) -> Cursor:
        """Return a new cursor, with a row factory of its own if one is given."""
        self._check_open()
        return Cursor(self, row_factory=row_factory or self.row_factory)

    def execute(self, operation: str, parameters: Parameters | None = None) -> Cursor:
        """Execute a statement on a new cursor and return that."""
        return self.cursor().execute(operation, parameters)

    def commit(self) -> None:
        """Commit the transaction, if there is one, together with those nested in it.

        After a statement failed there is nothing left to commit, as 4D has
        undone the transaction by then. This raises :class:`InternalError`
        until :meth:`rollback` is called.
        """
        self._check_open()
        self._check_not_failed()
        self._end_transaction("COMMIT TRANSACTION")

    def rollback(self) -> None:
        """Undo the transaction, if there is one, together with those nested in it."""
        self._end_transaction("ROLLBACK TRANSACTION")

    def close(self) -> None:
        """Close the connection. An open transaction is rolled back."""
        if not self._closed:
            self._closed = True
            self._depth = 0
            self._native.close()

    def interrupt(self) -> None:
        """Break the connection, from any thread.

        A call that is waiting for the server in another thread raises
        :class:`OperationalError`. The connection cannot be used afterwards.
        """
        self._native.interrupt()

    # ---- with ----

    def __enter__(self) -> Self:
        self._check_open()
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        try:
            if not self._closed:
                if exc_type is None:
                    self.commit()
                elif self.in_transaction:
                    # Closing undoes it as well, and the first exception matters.
                    with contextlib.suppress(_errors.Error):
                        self.rollback()
        finally:
            self.close()

    def __del__(self) -> None:
        if not getattr(self, "_closed", True):
            warnings.warn(f"unclosed {self!r}", ResourceWarning, source=self, stacklevel=2)

    # ---- internals ----

    def _check_open(self) -> None:
        if self._closed:
            raise InterfaceError("The connection is closed")

    def _check_not_failed(self) -> None:
        # 4D ends a transaction when a statement in it fails, and would run
        # what follows outside of any.
        if self._failed and self._native.connected:
            raise InternalError(
                "4D has undone this transaction because a statement in it failed; call rollback() first",
                sqlstate="25P02",
            )

    def _run(self, sql: str, values: tuple[Primitive, ...]) -> _Outcome:
        try:
            return self._native.execute(sql, values)
        except _native.Error as e:
            self._failed = self._depth > 0
            raise _errors.from_native(e) from None
        except UnicodeEncodeError:
            raise ProgrammingError(
                "The statement contains a lone surrogate; pass such text as a parameter", sqlstate="42000"
            ) from None

    def _execute(self, statement: Statement, sql: str, values: tuple[Primitive, ...]) -> _Outcome:
        """Run a statement of the program, with the transaction that it needs."""
        word = statement.controls_transaction
        if word is not None and not self._autocommit:
            raise ProgrammingError(
                "Use commit() and rollback(); the driver starts transactions itself unless autocommit is on"
            )
        if word != "ROLLBACK":
            self._check_not_failed()
        if word is not None:
            outcome = self._run(sql, values)
            if word == "START":
                self._depth += 1
            elif self._depth:
                self._ended_one()
            return outcome
        if self._depth or not (statement.changes_many if self._autocommit else statement.needs_transaction):
            return self._run(sql, values)
        self._run("START TRANSACTION", ())
        self._depth = 1
        if not self._autocommit:
            return self._run(sql, values)
        # Outside of a transaction 4D would keep the rows that were changed before an error.
        try:
            outcome = self._run(sql, values)
            self._end_transaction("COMMIT TRANSACTION")
        except BaseException:
            with contextlib.suppress(_errors.Error):
                self._end_transaction("ROLLBACK TRANSACTION")
            raise
        return outcome

    def _ended_one(self) -> None:
        self._depth -= 1
        if not self._depth:
            self._failed = False

    def _end_transaction(self, sql: str) -> None:
        self._check_open()
        while self._depth:
            self._run(sql, ())
            self._ended_one()


def _check_number(name: str, value: float, least: float, most: int) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not least <= value <= most:
        raise InterfaceError(f"{name} must be a number from {least} to {most}")


def _check_text(name: str, value: str) -> str:
    if not isinstance(value, str):
        raise InterfaceError(f"{name} must be a str")
    if "\0" in value:
        raise InterfaceError(f"{name} contains a NUL character")
    return value


def _path(name: str, value: str | os.PathLike[str] | None) -> str | None:
    return None if not value else _check_text(name, os.fspath(value))


def connect(
    host: str = "localhost",
    user: str = "",
    password: str = "",
    *,
    port: int = 19812,
    connect_timeout: float = 30,
    read_timeout: float = 0,
    page_size: int = 100,
    image_types: str = "",
    sslmode: SSLMode = "disabled",
    ssl_ca: str | os.PathLike[str] | None = None,
    ssl_cert: str | os.PathLike[str] | None = None,
    ssl_key: str | os.PathLike[str] | None = None,
    ssl_hostname: str | None = None,
    autocommit: bool = False,
    row_factory: RowFactory | None = None,
) -> Connection:
    """Connect to a 4D SQL server.

    Unless ``sslmode`` says otherwise the password and all data travel
    unencrypted, and only ``verify_full`` proves the identity of the server.

    :param port: the port of the SQL server, set in 4D's settings
    :param connect_timeout: seconds for connecting, for TLS and for the login each
    :param read_timeout: longest wait for one answer in seconds, 0 for no limit
    :param page_size: rows that are fetched at a time
    :param image_types: formats wanted for pictures, such as ``"png jpg"``; a
        picture in none of them arrives as None. Empty for all, as stored.
    :param sslmode: ``disabled``, ``preferred``, ``required`` (encrypted, but the
        certificate is not checked), ``verify_ca`` or ``verify_full``
    :param ssl_ca: PEM file with the certificates to trust; the system's if None
    :param ssl_cert: PEM file with a client certificate
    :param ssl_key: PEM file with its key, if that is not in ``ssl_cert``
    :param ssl_hostname: name expected in the certificate, if it is not ``host``
    """
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise InterfaceError("port must be a number from 1 to 65535")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= _MAX_INT:
        raise InterfaceError(f"page_size must be a number from 1 to {_MAX_INT}")
    _check_number("connect_timeout", connect_timeout, 0.001, _MAX_SECONDS)
    _check_number("read_timeout", read_timeout, 0, _MAX_SECONDS)
    mode = _SSL_MODES.get(sslmode.replace("-", "_") if isinstance(sslmode, str) else "")
    if mode is None:
        raise InterfaceError(f"sslmode must be one of {', '.join(_SSL_MODES)}")
    if not all(
        c.isascii() and (c.isalnum() or c in " .-+/") for c in _check_text("image_types", image_types)
    ):
        raise InterfaceError('image_types must be names separated by spaces, such as "png jpg"')
    if not _check_text("host", host):
        raise InterfaceError("host must not be empty")

    ca = _path("ssl_ca", ssl_ca)
    cert = _path("ssl_cert", ssl_cert)
    key = _path("ssl_key", ssl_key) or cert

    def open_native(ca_file: str | None) -> _native.Connection:
        return _native.connect(
            _native.Connection,
            host,
            port,
            _check_text("user", user),
            _check_text("password", password),
            max(1, round(connect_timeout * 1000)),
            max(1, round(read_timeout * 1000)) if read_timeout else 0,
            page_size,
            image_types,
            mode,
            ca_file,
            cert,
            key,
            _check_text("ssl_hostname", ssl_hostname) if ssl_hostname else None,
        )

    try:
        if mode >= _SSL_MODES["verify_ca"] and ca is None:
            with default_ca_file() as ca_file:
                native = open_native(ca_file)
        else:
            native = open_native(ca)
    except _native.Error as e:
        raise _errors.from_native(e) from None
    return Connection(native, address=f"{host}:{port}", autocommit=autocommit, row_factory=row_factory)
