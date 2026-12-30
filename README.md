# fourd: 4D for Python

A [DB-API 2.0](https://peps.python.org/pep-0249/) driver and a SQLAlchemy dialect for the SQL server of [4D](https://www.4d.com).
It speaks 4D's own protocol through [SQLlib_4D](https://github.com/miyako/SQLlib_4D): no ODBC driver, nothing to install next to it.

```python
import fourd

with fourd.connect("localhost", "Designer", "secret") as db:
    db.execute("INSERT INTO Customers (id, name) VALUES (?, ?)", (1, "Ada"))
    for id, name in db.execute("SELECT id, name FROM Customers WHERE id < :limit", {"limit": 10}):
        print(id, name)
# committed and closed
```

Python 3.10 or later on macOS 13+, Windows x64 and Linux (x86_64, arm64). Tested with 4D 21.

## Installing

```sh
pip install fourd                # the driver
pip install 'fourd[sqlalchemy]'  # with SQLAlchemy
```

Until it is on PyPI, take a wheel from the [releases](https://github.com/miyako/fourd-python/releases), or build it. That needs a C compiler, CMake and OpenSSL:

```sh
pip install 'git+https://github.com/miyako/fourd-python'
```

In 4D the SQL server has to run (`START SQL SERVER`, or the setting that starts it), and the user needs access to SQL.

## Connecting

```python
fourd.connect(
    host="localhost", user="", password="", *, port=19812,
    connect_timeout=30, read_timeout=0, page_size=100, image_types="",
    sslmode="disabled", ssl_ca=None, ssl_cert=None, ssl_key=None, ssl_hostname=None,
    autocommit=False, row_factory=None,
)
```

| | |
|---|---|
| `connect_timeout` | Seconds for connecting, for TLS and for the login each. |
| `read_timeout` | Longest wait for one answer in seconds. 0: no limit. The connection is lost afterwards. |
| `page_size` | Rows fetched at a time. |
| `image_types` | Formats wanted for pictures, such as `"png jpg"`; other pictures arrive as `None`. Empty: as stored. |
| `sslmode` | `disabled`, `preferred`, `required` (encrypted, certificate not checked), `verify_ca`, `verify_full`. |
| `ssl_ca` | PEM file with the certificates to trust. The system's if not given. |
| `ssl_cert`, `ssl_key` | A client certificate. |
| `ssl_hostname` | The name expected in the certificate, if it is not `host`. |
| `autocommit` | Each statement takes effect at once, on all of its rows or on none. |
| `row_factory` | What rows look like: `fourd.dict_row`, or your own. |

**The default is unencrypted, password included.** Only `verify_full` proves that the server is the right one.

## Types

| 4D | Python |
|---|---|
| Boolean | `bool` |
| Integer, Long Integer, Integer 64 bits, Byte | `int` |
| Real, Float | `float` |
| Alpha, Text | `str` |
| Date | `datetime.date`, or `datetime.datetime` if it has a time. 4D's empty date `!00-00-00!` is `None`. |
| Time | `datetime.timedelta`, as it may exceed a day or be negative. A `datetime.time` can be bound too. |
| Blob, Picture, Object | `bytes`. An object arrives in 4D's internal format. Pictures and objects can only be read. |
| UUID | `str` of 32 hexadecimal digits. A `uuid.UUID` can be bound. |

numpy and pandas scalars can be bound as well. 4D stores milliseconds, so microseconds are cut off, and no time zones, so aware values are refused.

## Transactions

A transaction starts with the first statement that changes data and ends with `commit()` or `rollback()`. `with` commits, or rolls back after an exception, *and closes the connection*. Some things are special about 4D:

- **A failed statement undoes the whole transaction** on the server. The driver then refuses everything with `InternalError` until `rollback()`, as 4D would run what follows without any transaction.
- With `autocommit` you can start one yourself, with `START TRANSACTION`, and end it with SQL or with the methods. They can be nested; `commit()` and `rollback()` end all of them. The same rule holds: after an error nothing runs until each is rolled back.
- Outside of a transaction 4D keeps the rows that a statement changed before it failed. So with `autocommit` the driver puts `UPDATE`, `DELETE`, `INSERT ... SELECT` and an `INSERT` of several rows into a transaction of their own. That takes two more round trips, about 0.4 ms on the same machine. `executemany()` does so for each set of parameters; to undo them all together, use a transaction.
- `CREATE`, `ALTER` and `DROP` cannot be rolled back. A table created inside an open transaction accepts no rows until that has ended.
- A record that somebody else has locked fails at once, with `OperationalError` and `code` 1221.

## Errors

The exceptions of PEP 249, also as attributes of the connection. Each has `sqlstate` and `code`, the number that 4D gave.

`connection.interrupt()` ends a call that waits in another thread, and the connection with it.

## asyncio

```python
from fourd import aio

async with await aio.connect("localhost", "Designer", "secret") as db:
    async for row in await db.execute("SELECT id, name FROM Customers"):
        print(row)
```

Each connection has a thread of its own. Cancelling a task that waits for the server breaks its connection.

## SQLAlchemy

```python
import uuid
import sqlalchemy as sa
from sqlalchemy import orm

engine = sa.create_engine("fourd://Designer:secret@localhost:19812/?sslmode=verify_full")

class Base(orm.DeclarativeBase):
    pass

class Customer(Base):
    __tablename__ = "Customers"
    id: orm.Mapped[uuid.UUID] = orm.mapped_column(primary_key=True, default=uuid.uuid4)
    name: orm.Mapped[str] = orm.mapped_column(sa.String(80))

Base.metadata.create_all(engine)
with orm.Session(engine) as session:
    session.add(Customer(name="Ada"))
    session.commit()
```

SQLAlchemy 2.0.30 or later, tested with 2.0 and 2.1. The settings above go into the URL, except `autocommit` (use `isolation_level="AUTOCOMMIT"`) and `row_factory`. The dialect passes SQLAlchemy's own test suite, less [what 4D cannot do](https://github.com/miyako/fourd-python/tree/main/suite).

- **Make keys in the program**, as `default=uuid.uuid4` does. 4D cannot tell which number `AUTO_INCREMENT` gave, so the ORM cannot use such keys; Core can insert with them.
- What 4D has no SQL for raises `CompileError` with an explanation, before anything is sent.
- **Unique constraints** work on one column with `nullable=False`. 4D accepts `CREATE UNIQUE INDEX` but then lets duplicates in, so the dialect refuses it.
- An **outer join** needs a comparison like `a.x = b.y` in its `ON`. 4D turns others into inner joins, so the dialect refuses them.
- **Foreign keys** are created with `ON DELETE RESTRICT`, or `CASCADE` if you ask for it. Without a rule 4D would cascade.
- `String` up to 255 becomes `VARCHAR`, everything longer `TEXT`, which cannot be indexed. `Numeric` is stored as a double.
- In the ORM prefer `selectinload()`; `Query.count()` and `joinedload()` with a `LIMIT` need subqueries that 4D lacks.

### pandas

`read_sql`, `read_sql_table` and `to_sql` (with the default `method=None`) work with an engine, and columns get their proper dtypes. The [tutorial](https://github.com/miyako/fourd-python/blob/main/docs/tutorial.md) shows them.

Use the engine rather than a bare connection: 4D has one type for dates with and without a time, and only the dialect turns a whole column into `datetime64`.

### Superset

Does not work: Superset 6.1 requires SQLAlchemy 1.4, and wraps queries in subqueries that 4D cannot parse.

## What to know about 4D's SQL

- Names that are reserved words or contain spaces need `[brackets]`. Double quotes do not work.
- No `UNION`, no `WITH`, no subquery in `FROM` or in the select list, no window functions, no `||` (use `CONCAT`), no `!=` (use `<>`), no `ORDER BY` of an expression (use its number).
- `SELECT` always needs a `FROM`.
- `CREATE UNIQUE INDEX` makes an ordinary index; only `NOT NULL UNIQUE` after a column is enforced.
- `LEFT JOIN` without an `a.x = b.y` in `ON` gives the result of an inner join.
- `x IN ('2024-05-06')` finds no dates. Use parameters, or `CAST('2024-05-06' AS TIMESTAMP)`.
- Name the columns of a view, `CREATE VIEW v (id, name) AS SELECT t.id, t.name …`, or it cannot be used by column.
- **4D 21.2 crashes, the whole server,** on `INSERT INTO … SELECT ? … FROM …`, a parameter among the selected columns. (The dialect writes the value into the statement instead.) It also crashes when a value cannot be calculated, such as by dividing by zero, in a row after the first page; a larger `page_size` avoids that.
- In a transaction that adds two rows, deletes them and adds one, reading the table fails with error 1220.
- `COUNT(*)` of no rows is `NULL`, not 0.
- A key that was once refused as a duplicate can stay refused after the row with it is deleted. If it was refused in a transaction, 4D 21 soon refuses it for good; if outside of one, it refuses it in transactions until it was added outside of one.

## Developing

```sh
git clone --recurse-submodules https://github.com/miyako/fourd-python && cd fourd-python
uv sync --group lint
uv run pytest
```

`src/fourd/_wire.c` is the only file that uses internals of lib4d_sql. SQLAlchemy's suite is in [`suite/`](suite/README.md).

The tests play back recorded conversations with a real 4D, byte for byte, so none is needed. With one, started by `tests/fixture/serve.sh`:

```sh
FOURD_TEST_HOST=127.0.0.1 uv run pytest                      # against the server
FOURD_TEST_HOST=127.0.0.1 FOURD_TEST_RECORD=1 uv run pytest  # and replace the recordings
```

## License

[MIT](LICENSE). The wheels contain SQLlib_4D and OpenSSL, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
