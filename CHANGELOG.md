# Changelog

## 0.1.0

First version.

- DB-API 2.0 driver for the SQL server of 4D: transactions, `?` and `:name`
  placeholders, all types, paging, TLS, timeouts, `interrupt()`, row factories.
- `fourd.aio` for asyncio.
- SQLAlchemy dialect `fourd://` with Core, reflection and the ORM, for 2.0.30
  and later. `pandas.read_sql` and `to_sql` work with it.
- An error in a single row, such as a division by zero, is reported and leaves
  the connection usable (lib4d_sql 2.0.1).
