# Changelog

## Unreleased

With `autocommit=True`, which includes SQLAlchemy's `AUTOCOMMIT`:

- A transaction started with `START TRANSACTION` is now as safe as one of the
  driver's own. After an error 4D stored what followed at once, and `ROLLBACK`
  undid nothing. The driver now raises `InternalError` until each open
  transaction is rolled back.
- `in_transaction` knows of such a transaction, `commit()` and `rollback()` end
  it, and `autocommit` cannot be changed inside of it. Leaving `with` without an
  exception commits it; it used to be lost.
- `UPDATE`, `DELETE`, `INSERT ... SELECT` and an `INSERT` of several rows change
  all rows or none. 4D kept the rows changed before an error. This costs two
  more round trips. One side effect: when such an `INSERT` fails because of a
  duplicate key, 4D may refuse that key for good once the row that has it is
  deleted, as it does after any duplicate in a transaction.

In general:

- After a `COMMIT` that fails, the connection waits for `rollback()`.

## 0.1.1

- Connecting while the program has 1,024 or more files open no longer damages
  memory on macOS and Linux (lib4d_sql 2.0.2).
- On Windows a refused connection is reported at once, not after
  `connect_timeout`.

## 0.1.0

First version.

- DB-API 2.0 driver for the SQL server of 4D: transactions, `?` and `:name`
  placeholders, all types, paging, TLS, timeouts, `interrupt()`, row factories.
- `fourd.aio` for asyncio.
- SQLAlchemy dialect `fourd://` with Core, reflection and the ORM, for 2.0.30
  and later. `pandas.read_sql` and `to_sql` work with it.
- An error in a single row, such as a division by zero, is reported and leaves
  the connection usable (lib4d_sql 2.0.1).
