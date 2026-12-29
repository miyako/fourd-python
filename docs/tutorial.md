# From a 4D database to a data frame

This walks through a small analysis as in a notebook. Each block can be pasted into a cell; the tests run
them in this order. It needs `pip install 'fourd[sqlalchemy]' pandas` and a 4D whose SQL server is running.

## Connect

```python
import datetime

import pandas as pd
import sqlalchemy as sa

engine = sa.create_engine("fourd://Designer@localhost:19812/")
```

With a password it is `fourd://name:password@host/`. Over a network, add `?sslmode=verify_full`, or
everything travels in the clear. Better than writing the password down:

```python
import os

url = sa.URL.create(
    "fourd",
    username=os.environ.get("FOURD_USER", "Designer"),
    password=os.environ.get("FOURD_PASSWORD"),
    host="localhost",
    port=19812,
)
engine = sa.create_engine(url)
```

## Put something in

A table to play with. `if_exists="replace"` drops one of that name, so choose the name with care.

```python
orders = pd.DataFrame(
    {
        "id": [1, 2, 3, 4, 5],
        "customer": ["Ada", "Bob", "Ada", "Cleo", "Bob"],
        "amount": [120.0, 80.5, 42.25, None, 19.5],
        "ordered": pd.to_datetime(["2026-01-05", "2026-01-20", "2026-02-03", "2026-02-14", "2026-02-28"]),
        "paid": [True, False, True, False, True],
    }
)
orders.to_sql("DocOrders", engine, index=False, if_exists="replace")
```

## Read it back

```python
frame = pd.read_sql("SELECT * FROM DocOrders ORDER BY id", engine)
assert frame.dtypes.astype(str).to_dict()["ordered"].startswith("datetime64")
assert frame.amount.sum() == 262.25
```

Dates are dates, numbers are numbers, and a missing amount is `NaN`. Values go in as parameters, never by
pasting text together:

```python
since = datetime.date(2026, 2, 1)
query = sa.text("SELECT customer, amount FROM DocOrders WHERE ordered >= :since AND paid = :paid ORDER BY id")
february = pd.read_sql(query, engine, params={"since": since, "paid": True})
assert february.customer.tolist() == ["Ada", "Bob"]
```

## Let 4D do the work

Sums over a large table are better made by the server than by fetching every row.

```python
table = sa.Table("DocOrders", sa.MetaData(), autoload_with=engine)  # columns as 4D has them

totals = (
    sa.select(table.c.customer, sa.func.sum(table.c.amount).label("total"))
    .where(table.c.amount.is_not(None))
    .group_by(table.c.customer)
    .order_by(table.c.customer)
)
by_customer = pd.read_sql(totals, engine, index_col="customer")
assert by_customer.total.to_dict() == {"Ada": 162.25, "Bob": 100.0}
```

What 4D has no SQL for, such as window functions, is done in pandas:

```python
frame["running"] = frame.groupby("customer").amount.cumsum()
assert frame.running.dropna().tolist() == [120.0, 80.5, 162.25, 100.0]
```

A statement that needs something 4D lacks says so before it is sent:

```python
try:
    with engine.connect() as connection:
        connection.execute(sa.select(totals.subquery()))
except sa.exc.CompileError as error:
    assert "4D's SQL has no subqueries in FROM" in str(error)
```

## Large results

`chunksize` gives a frame at a time. The driver keeps one page of rows in memory.

```python
rows = 0
with engine.connect().execution_options(stream_results=True) as connection:
    for part in pd.read_sql("SELECT * FROM DocOrders", connection, chunksize=2):
        rows += len(part)
assert rows == 5
```

4D reads each row when its page is fetched. If somebody changes the data in between, a long result can mix
old and new rows.

## Clean up

```python
table.drop(engine)
engine.dispose()
```
