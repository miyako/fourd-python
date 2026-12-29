import asyncio
import time

import pytest
from server import Replay
from test_connection import LOGIN, SQL, request

import fourd
from fourd import aio


async def open_aio(address, **options):
    return await aio.connect(address[0], "Designer", port=address[1], connect_timeout=10, **options)


def test_queries(address):
    async def main():
        async with await open_aio(address) as db:
            await db.execute("CREATE TABLE IF NOT EXISTS Aio (id INT32 NOT NULL, PRIMARY KEY (id))")
            await db.execute("DELETE FROM Aio")
            async with db.cursor() as cursor:
                await cursor.executemany("INSERT INTO Aio (id) VALUES (?)", [(1,), (2,), (3,)])
                assert cursor.rowcount == 3
            await db.commit()
            await db.execute("DELETE FROM Aio")
            assert db.in_transaction
            await db.rollback()
            cursor = await db.execute("SELECT id FROM Aio ORDER BY id")
            assert await cursor.fetchone() == (1,)
            assert await cursor.fetchmany(1) == [(2,)]
            assert [row async for row in cursor] == [(3,)]
            assert await (await db.execute("SELECT id FROM Aio WHERE id = 1")).fetchall() == [(1,)]
        assert db.closed
        with pytest.raises(fourd.InterfaceError):
            await db.commit()

    asyncio.run(main())


@pytest.mark.parametrize("how", ["cancel", "timeout"])
def test_cancelling(how):
    server = Replay([[*LOGIN, request(2)]])

    async def main():
        db = await open_aio(("127.0.0.1", server.port), autocommit=True)
        start = time.monotonic()
        with pytest.raises((asyncio.CancelledError, asyncio.TimeoutError)):
            if how == "timeout":
                await asyncio.wait_for(db.execute(SQL), 0.2)
            else:
                task = asyncio.create_task(db.execute(SQL))
                await asyncio.sleep(0.2)
                task.cancel()
                await task
        assert time.monotonic() - start < 5
        assert not db.connected
        await db.close()

    asyncio.run(main())
    server.close()


def test_failed_connection():
    async def main():
        with pytest.raises(fourd.OperationalError):
            await aio.connect("host.invalid", connect_timeout=5)

    asyncio.run(main())
