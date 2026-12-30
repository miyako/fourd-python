# fourd (repository fourd-python): Python DB-API and SQLAlchemy for 4D

Status: specification for 0.1.0. Live test port: **19832**.

## 1. Why

Python is where data goes to be analysed: pandas, Jupyter, Airflow, Superset. The one existing driver, [`p4d`](https://github.com/ibrewster/p4d), wraps the 2009 C library, was last released in 2023 as source only, and has no TLS and no SQLAlchemy dialect. The PyPI name `fourd` is free (checked 2026-12-29).

`pip install fourd` gives a typed, binary-wheel DB-API 2.0 driver; `pip install fourd[sqlalchemy]` adds a dialect, and with it `pandas.read_sql` and Superset.

First users: an analyst with a notebook and a 4D database; a team that schedules exports from 4D.

## 2. Scope

In 0.1: PEP 249 driver, SQLAlchemy 2.x dialect with Core, reflection and basic ORM, type stubs, an `fourd.aio` wrapper that runs calls in a worker thread. CPython 3.10 to 3.14 on macOS, Windows x64 and Linux (manylinux; musllinux if it costs nothing).

Not in 0.1: PyPy, free-threaded builds as a promise (declare them unsupported unless tested), Django, Alembic migrations beyond what the dialect gives for free, Arrow results (a later version; keep fetches column-friendly).

## 3. Architecture

- `src/fourd/_native.c`: a CPython extension on the **limited API (abi3, 3.10)**, so that one wheel per platform serves every version. Thin: connect, execute, fetch page into Python objects, close, cancel by closing the socket.
- `src/fourd/__init__.py`, `_connection.py`, `_cursor.py`, `_types.py`, `_errors.py`, `_sql.py` (placeholders).
- `src/fourd/sqlalchemy/`: the dialect, registered as entry point `fourd`.
- Build with scikit-build-core and CMake; wheels with cibuildwheel; OpenSSL linked statically.
- The GIL is released around every network call. A lock per connection; `threadsafety = 1`.

## 4. DB-API

```python
import fourd

with fourd.connect(host="db.example.com", user="reports", password=pw, sslmode="verify_full") as db:
    with db.cursor() as cur:
        cur.execute("SELECT ID, name FROM Customers WHERE city = ? AND active = ?", ("Paris", True))
        for row in cur:
            print(row)
```

- `apilevel = "2.0"`, `paramstyle = "qmark"`; `:name` with a mapping also works. Mixing them is a `ProgrammingError`.
- `connect(host, user, password, *, port, connect_timeout, read_timeout, page_size, image_types, sslmode, ssl_ca, ssl_cert, ssl_key, ssl_hostname, autocommit=False)`. No DSN string in the driver; URLs belong to the dialect.
- `with connection` commits, or rolls back on an exception, **and closes**, as shown above. This differs from `sqlite3`; say so.
- `autocommit=False` as PEP 249 asks: a transaction starts before the first statement, not on connecting. DDL inside a transaction is not rolled back, and a table made in one takes no rows (1248) until it ends. So `CREATE`, `ALTER`, `DROP` and plain `SELECT` start no transaction. A failed statement undoes the transaction on the server without a word; the driver then raises `InternalError` until `rollback()`. With `autocommit=True` the driver counts the transactions started and ended in SQL and applies the same rule until each is rolled back. A single statement that changes many rows gets a transaction of its own there; a plain `INSERT` of one row does not.
- Cursor: `description` with type codes, `rowcount` (known for SELECT as well), `arraysize`, `execute`, `executemany` (one execution each; `rowcount` is the sum), `fetchone/many/all`, iteration, `close`, `setinputsizes`, `setoutputsize`. `lastrowid` is `None`. `row_factory` on connection and cursor, with `fourd.dict_row` supplied.
- Results are read page by page; an open cursor holds one page.
- Errors: the full PEP 249 tree, also as connection attributes, with `sqlstate`, `code` and a message. 08xxx `OperationalError`, 23xxx `IntegrityError`, 22xxx `DataError`, 42xxx `ProgrammingError`, HYC00 `NotSupportedError`.
- `Connection.interrupt()` closes the socket from another thread; the waiting call raises `OperationalError`.

## 5. Types

| 4D | Python out | Python in |
| --- | --- | --- |
| Boolean | `bool` | `bool` |
| Integer types | `int` | `int` (over 64 bits: `DataError`) |
| Real, Float | `float` | `float`; `Decimal` accepted and documented as rounded |
| Alpha, Text | `str` | `str` |
| UUID | `str` | `uuid.UUID`, `str` |
| Date | `datetime.date`; `datetime.datetime` if it has a time; empty date is `None` | `date`, `datetime` |
| Time | `datetime.timedelta`, as it may exceed a day | `timedelta`, `time` |
| BLOB, Picture | `bytes` | `bytes`, `bytearray`, `memoryview` |
| Object | `bytes`; JSON through `CAST` | not bindable: `NotSupportedError` |

Lone surrogates in stored text do not lose the row: decode with `surrogatepass`, documented.

## 6. SQLAlchemy dialect

URL `fourd://user:password@host:19812/?sslmode=verify_full`.

- Compiler: `[name]` quoting, a reserved-word list verified against 4D, `LIMIT/OFFSET`, no derived tables. A construct that would need one raises `CompileError` with an explanation instead of sending SQL that 4D rejects. The case of result names is handled so that `row.name` works.
- `supports_statement_cache = True`; `insertmanyvalues` off; no RETURNING; primary keys have to be supplied by the program or by `AUTO_INCREMENT`/`AUTO_GENERATE`, whose values cannot be read back. The ORM documentation shows the client-side UUID default.
- `count()` returns 0 rather than NULL.
- Reflection of tables, views, columns, primary and foreign keys, indexes, unique constraints.
- DDL for the types above; `CREATE TABLE`, `DROP TABLE`, foreign keys.
- `is_disconnect` from 08xxx; `do_ping` with a cheap statement.
- SQLAlchemy's own dialect test suite runs, with each exclusion in `requirements.py` justified by a line that names the 4D limit.

pandas: `read_sql`, and `to_sql` with `method=None`, through an engine. The driver returns a date for midnight and a datetime otherwise, so the dialect makes every such column `datetime`.

Superset does not work: 6.1 requires `sqlalchemy<2`, and it wraps queries in derived tables.

Found while building it (4D 21.2), and what the dialect does:

- `CREATE UNIQUE INDEX` parses and lets duplicates in. Only `NOT NULL UNIQUE` after a column is enforced. Other unique constraints and unique indexes raise `CompileError`.
- An outer join whose `ON` has no `a.x = b.y` gives an inner join. It raises `CompileError`.
- A foreign key without a rule cascades. `RESTRICT` is written unless `CASCADE` is asked for. It needs a name, so one is made up.
- A condition is no value (`SELECT a = b`) and a Boolean no condition (`WHERE active`): `CASE` and `= TRUE` are written. There is no `IS TRUE`.
- `ORDER BY` and `GROUP BY` take columns and positions, no expressions and no aliases. Positions are written.
- A literal date in `IN (…)` finds nothing unless it is `CAST(… AS TIMESTAMP)`. A literal time is `CAST(seconds AS INTERVAL)`.
- `CAST(x AS NUMERIC)` gives an integer. `Numeric` is `REAL`.
- `INSERT … SELECT ? …` crashes the server. Parameters among the columns are written out.
- A view needs a list of column names, and the catalogue's `NULLABLE` for its columns is always false.
- Not there at all: `UNION`, `WITH`, window functions, subqueries in `FROM` or among the columns, `NULLS FIRST`, savepoints, `CHECK`, `DEFAULT`, arithmetic with dates and times, `CREATE TABLE AS`.

## 7. Tests

pytest, with a replay server in Python. `mypy --strict` and `pyright` on the public interface, `ruff`. Reference counts: a loop under a debug build of CPython.

## 8. Distribution

`cp310-abi3` wheels for macOS arm64 and x86_64, `win_amd64`, `manylinux_2_28` x86_64 and aarch64, plus an sdist that builds with a system OpenSSL. The release is attached to GitHub; PyPI through Trusted Publishing once the owner has set it up.

## 9. Milestones

1. Native module and connect/execute/fetch of all types.
2. The whole DB-API, transactions, errors, timeouts, interrupt.
3. Dialect: compile, reflection, suite, pandas.
4. Wheels, documentation with a notebook-style tutorial, 0.1.0.

Accepted when: the suites pass on Python 3.10 and 3.14 on all five platforms from the built wheels; the SQLAlchemy suite passes with its documented exclusions; `pandas.read_sql` returns correct dtypes.

---

# Appendix A. Rules shared by all SQLlib_4D siblings

## A.1 Foundation

- Built on [SQLlib_4D](https://github.com/miyako/SQLlib_4D) (`lib4d_sql`, C, multi-licensed, used under BSD), as a git submodule at `third_party/SQLlib_4D`, pinned to a release tag. It is at **v2.0.2**. The release workflow insists on a tag. Nothing in the submodule is edited here; defects go upstream.
- `FOURD_OPTIONS` (host, TLS, page size, protocol version) and the public `FOURD_API` functions in `lib4d_sql/fourd.h` are the only interface used, wherever that is enough. Where it is not, isolate the use of internals in one file and list it in the README's developer section.
- The library is linked statically into the binary. Only the entry points the host needs are exported (macOS `-exported_symbol`, Linux version script, Windows `.def`), so that names never clash with other modules in the process.
- A connection is not thread safe. The binding serialises calls on one connection, and never holds a runtime-wide lock (GIL and the like) while waiting for the network.
- New code is written from scratch under the MIT licence, "Copyright (c) 2026 Keisuke Miyako". Code is not copied from other drivers. `THIRD_PARTY_NOTICES.md` covers SQLlib_4D and, in binaries, OpenSSL.
- [PDO_4D](https://github.com/miyako/PDO_4D) (MIT, same owner) is the reference implementation for behaviour, tests, build scripts and release workflow. Read it first; its solutions may be reused.

## A.2 Connection settings, the same in every sibling

| Setting | Default | Meaning |
| --- | --- | --- |
| host, port | `localhost`, `19812` | |
| user, password | | |
| connect timeout | 30 s | Covers TCP, TLS and LOGIN |
| read timeout | 0 = none | Longest wait for one answer |
| page size | 100 | Rows per FETCH-RESULT |
| image types | empty | Formats wanted for pictures; empty = as stored |
| sslmode | `disabled` | `disabled`, `preferred`, `required`, `verify_ca`, `verify_full` |
| ssl ca / cert / key / hostname | | PEM paths; name expected in the certificate |

The documentation states plainly that password and data travel unencrypted unless `sslmode` says otherwise, and that only `verify_full` proves the server's identity. Secrets never appear in error messages, logs, or a connection's printed form.

## A.3 What is known about 4D

From PDO_4D (tested against 4D 21.2) and tabularis-4d. Confirm each point against the live fixture when the project first depends on it, and correct this file where 4D disagrees.

**SQL**

- Identifiers are quoted with brackets: `[order date]`. Double quotes and backticks are errors. Strings use single quotes, doubled inside; a backslash is an ordinary character.
- Column names come back in capitals, unless `*` or an alias is used: `SELECT name AS [name]`.
- `SELECT … LIMIT n OFFSET m` works. Derived tables (`FROM (SELECT …)`) cannot be parsed. Joins, subqueries in predicates, views and `CAST` exist. Probe anything else before relying on it, and record the result in the repository.
- Placeholders are `?`. A scanner that rewrites named ones has to skip strings, `[names]`, `--` and `/* */` comments.
- One statement per request. No generated-key retrieval: there is no equivalent of last insert id.
- `COUNT(*)` can be NULL instead of 0 when nothing matches.
- Transactions: `START TRANSACTION`, `COMMIT TRANSACTION`, `ROLLBACK TRANSACTION`. Isolation levels cannot be chosen. A server has one database; there is no `USE`.
- If the first record a table ever had is read inside the transaction that added it, and then rolled back, 4D cannot read the table (error 1220) until another record is added (21.2, 21.3 LTS, 21 R5). Without the read it is fine.
- A `UNIQUE` column in a table without a primary key rejects every insert with 1248; `PRIMARY KEY` works.
- DDL locks the schema: parallel DDL fails with 1208 or 1167. Dropping and creating the same table over and over while other sessions end can lock 4D up until it is restarted.
- A table cannot be dropped (1209) in the transaction that added rows to it.
- A key that was once refused as a duplicate can stay refused after the row with it is deleted. If it was refused in a transaction, 4D 21 soon refuses it for good; if outside of one, it refuses it in transactions until it was added outside of one.
- After most errors 4D ends the innermost transaction. 1301, 1110, 1058 and an error in a row while fetching leave it open, and 1113 does both, so the number does not tell. A `COMMIT` or `ROLLBACK` too many does no harm. `START`, `COMMIT` and `ROLLBACK` also work without `TRANSACTION`.
- Outside of a transaction, a statement that fails halfway keeps the rows it has changed. This includes `INSERT ... VALUES (1), (2)` with several rows.
- An error in a row after the first page crashes the server. In the first page it is reported properly (row status 0xFF; lib4d_sql 2.0.1 or later).
- Reals are compared with a tolerance: `NULLIF(0.0000000000001, 0)` is NULL.
- A result is no snapshot: rows are read when their page is fetched.

**Values**

| 4D | Wire type | Notes |
| --- | --- | --- |
| Boolean | `VK_BOOLEAN` | |
| Integer, Long Integer | `VK_BYTE`, `VK_WORD`, `VK_LONG` | |
| Integer 64 bits | `VK_LONG8` | |
| Real | `VK_REAL` | IEEE double; there is no exact decimal |
| Alpha, Text, UUID | `VK_STRING`, `VK_TEXT` | UTF-16LE from the library, with a length in code units |
| Date | `VK_TIME` in the library's naming | Has a time part, normally zero. A zero date (year, month and day 0) is 4D's empty date |
| Time | `VK_DURATION` | Milliseconds; may exceed 24 h |
| BLOB, Picture | `VK_BLOB`, `VK_IMAGE` | Bytes. A picture whose format is not requested arrives as NULL |
| Object | `VK_BLOB_OBJ` | 4D's own binary encoding; `CAST(field AS VARCHAR)` gives JSON |
| (float) | `VK_FLOAT` | Not decoded; report it as unsupported and suggest a CAST |

**Parameters**

- NULL has to be sent with a type 4D accepts in that place; `WHERE x = NULL` is not a match, as in all SQL.
- 4D does not convert between text and numbers (1108, 1111, 1124). A typed host language sends native types and leaves it at that. A driver that receives everything as text retries with the other type, as PDO_4D does.
- `IMAGE` and object values cannot be bound. Dates are bound as `VK_TIMESTAMP` and times as `VK_DURATION`, which work everywhere, also over 24 hours and below zero. As text, `IN` fails and `T` is refused (1501).

**Catalogue**

- `_USER_TABLES(TABLE_NAME, TEMPORARY, …)`, `_USER_VIEWS(VIEW_NAME, …)`
- `_USER_COLUMNS(TABLE_NAME, COLUMN_NAME, DATA_TYPE, DATA_LENGTH, NULLABLE, AUTOINCREMENT, AUTOGENERATE, COLUMN_ID)`; DATA_TYPE is 1 BOOLEAN, 2 BYTE, 3 SMALLINT, 4 INT, 5 INT64, 6 REAL, 7 FLOAT, 8 DATE, 9 TIME, 10 VARCHAR, 12 PICTURE, 13 UUID, 14 TEXT, 18 BLOB, 21 OBJECT
- `_USER_CONSTRAINTS(CONSTRAINT_ID, CONSTRAINT_NAME, CONSTRAINT_TYPE, TABLE_NAME, RELATED_TABLE_NAME, DELETE_RULE)`; type P primary, R foreign
- `_USER_CONS_COLUMNS(CONSTRAINT_ID, TABLE_NAME, COLUMN_NAME, COLUMN_POSITION, RELATED_COLUMN_NAME)`
- `_USER_INDEXES(INDEX_ID, INDEX_NAME, TABLE_NAME, UNIQUENESS)`, `_USER_IND_COLUMNS(INDEX_ID, TABLE_NAME, COLUMN_NAME, COLUMN_POSITION)`

**Errors.** The server's text is mostly "Failed to execute statement."; the number tells failures apart. Messages say what the number means. The library's own SQLSTATEs are partly PostgreSQL's; use the standard ones below.

| 4D | SQLSTATE | Meaning |
| --- | --- | --- |
| 1101 / 1102 | 42S02 / 42S22 | No such table / column |
| 1105 | 28000 at login; alias clash (42000) in a statement | |
| 1108, 1111, 1124 | HY004, HY105, HY004 | Incompatible types |
| 1110 | 07002 | Wrong number of parameters |
| 1113 | 22012 | Division by zero |
| 1134 | 23000 | Column does not allow NULL |
| 1136 | 42S01 | Table exists |
| 1203 | HYC00 | Not implemented by 4D |
| 1214 | 22003 | Out of range |
| 1220 | HY000 | A record could not be loaded |
| 1248 | 23000 | Unique, foreign key or NOT NULL constraint violated |
| 1301 | 42000 | Syntax error, often a reserved word that needs brackets |
| none (library −1) | 08001 / 08S01 | Cannot connect / connection lost. After 08S01 the connection is unusable |

## A.4 Tests

- **Replay.** The suite runs without 4D: recorded conversations with a real 4D are played back byte for byte, and the client must send exactly what it sent then. `tests/server.php` and `tests/recordings/` in PDO_4D define the format; port the player to the project's own language. Recording is a documented switch.
- **Live.** A 4D fixture (project, headless server) is copied from PDO_4D's `tests/fixture/`, with this project's own port (see the front page). tool4d has no SQL server; the full application is at `/Applications/4D 21.2/`. Live tests run one at a time.
- Every type both ways, NULL, empty and zero values, non-BMP text, 1 MB BLOBs, results over several pages, several open results, errors of each class, a server that hangs up or never answers, TLS in every mode with a good, a wrong and an expired certificate.
- Native code also runs under ASan and UBSan, and a loop of some thousand queries shows stable memory.

## A.5 Repository, CI and release

- Public repository `miyako/fourd-python`, default branch `main`, MIT. Files: `README.md`, `CHANGELOG.md`, `LICENSE`, `THIRD_PARTY_NOTICES.md`, `SPEC.md` (this file, kept true as decisions change), `.github/workflows/`.
- README: what it is in two sentences, a complete example, install, settings, types, what differs in 4D's SQL, errors, limits, developing. Plain words, no claims that a test does not back.
- GitHub Actions pinned by commit SHA, `permissions: contents: read` by default, checkouts without persisted credentials. Pull requests run the replay suite on macOS arm64 and x86_64, Windows x64, Linux x86_64 and arm64.
- macOS arm64 runners are scarce: one job per architecture that builds everything in turn, and older runs of a pull request are cancelled.
- macOS deployment target 13.0; Linux binaries built against glibc 2.28 where the toolchain allows (manylinux_2_28), otherwise the floor is stated.
- **Signing.** Published binaries are signed: macOS with Developer ID, hardened runtime and notarisation; Windows through `miyako/4d-windows-signing`. This needs Apple secrets in the new repository (the same six names as in PDO_4D) and an entry in the signing policy, both of which only the owner can grant. The release workflow is manual, checks for them, and fails before it publishes anything unsigned.
- The version lives in one place. 0.x until the owner calls it 1.0.0.
- Registries (PyPI, NuGet, npm, Maven Central, the DuckDB community repository) need the owner's accounts. The workflow is prepared; publishing there is the owner's step.
