# SQLAlchemy's own test suite

SQLAlchemy comes with a test suite for third-party dialects. This folder runs it against 4D. It needs a
real server, and drops and creates many tables, so use the fixture rather than a database of your own:

```sh
tests/fixture/serve.sh &      # 4D 21 on port 19832
cd suite
python -m pytest test_suite.py --dburi "fourd://Designer@127.0.0.1:19832/"
```

It takes a few seconds. After a run that was interrupted, restart the fixture.

What 4D cannot do is left out in two places, each line with its reason:

- [`requirements.py`](../src/fourd/sqlalchemy/requirements.py): the switches that the suite has for this;
- [`excluded.py`](excluded.py): single tests that no switch covers.

[`conftest.py`](conftest.py) also lets `CHECK`, `UNIQUE` over nullable columns and unique indexes pass
in the tables of the suite, which the dialect refuses.
