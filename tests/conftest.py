"""Runs the tests against recordings, or against a real 4D.

FOURD_TEST_HOST       run against this server (tests/fixture/serve.sh) instead of the recordings
FOURD_TEST_PORT       default: 19832
FOURD_TEST_USER       default: Designer
FOURD_TEST_PASSWORD   default: empty
FOURD_TEST_RECORD=1   with a host: replace the recordings of the tests that run

Run one test at a time when a server is involved: 4D locks its schema for
CREATE TABLE.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from server import Record, Replay, read_recording

import fourd

RECORDINGS = Path(__file__).parent / "recordings"
LIVE_HOST = os.environ.get("FOURD_TEST_HOST", "")
LIVE_PORT = int(os.environ.get("FOURD_TEST_PORT", "19832"))
USER = os.environ.get("FOURD_TEST_USER", "Designer")
PASSWORD = os.environ.get("FOURD_TEST_PASSWORD", "")
RECORDING = bool(LIVE_HOST and os.environ.get("FOURD_TEST_RECORD"))

Connect = Callable[..., fourd.Connection]


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "live: needs a real 4D")
    config.addinivalue_line("markers", "replay: makes sense with a recording only")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if not LIVE_HOST and item.get_closest_marker("live"):
            item.add_marker(pytest.mark.skip(reason="needs a real 4D; set FOURD_TEST_HOST"))
        if LIVE_HOST and item.get_closest_marker("replay"):
            item.add_marker(pytest.mark.skip(reason="is for recordings only"))


@pytest.fixture
def address(request: pytest.FixtureRequest) -> Iterator[tuple[str, int]]:
    """Host and port of the server that this test talks to."""
    if LIVE_HOST and (not RECORDING or request.node.get_closest_marker("live")):
        yield LIVE_HOST, LIVE_PORT
        return
    test = f"{request.path.stem.removeprefix('test_')}-{request.node.name.removeprefix('test_')}"
    name = re.sub(r"\W+", "-", test)
    path = RECORDINGS / f"{name.strip('-')}.txt"
    if RECORDING:
        recorder = Record(path, LIVE_HOST, LIVE_PORT)
        yield "127.0.0.1", recorder.port
        recorder.close()
        return
    player = Replay(read_recording(path))
    yield "127.0.0.1", player.port
    player.close()
    assert not player.problems, player.problems[0]


@pytest.fixture
def connect(address: tuple[str, int]) -> Iterator[Connect]:
    """Opens connections that are closed after the test."""
    opened: list[fourd.Connection] = []

    def open_connection(**options: Any) -> fourd.Connection:
        options = {"connect_timeout": 10, "read_timeout": 30, **options}
        opened.append(fourd.connect(address[0], USER, PASSWORD, port=address[1], **options))
        return opened[-1]

    yield open_connection
    for connection in opened:
        connection.close()


@pytest.fixture
def db(connect: Connect) -> fourd.Connection:
    """A connection in which each statement takes effect at once."""
    return connect(autocommit=True)


@pytest.fixture
def table(db: fourd.Connection) -> Callable[[str, str], None]:
    """Makes an empty table. The definition has to be the same each time the name is used.

    It is emptied rather than dropped, as 4D now and then locks up for good
    when a table is dropped and created again while other sessions end.
    """

    def create(name: str, columns: str) -> None:
        db.execute(f"CREATE TABLE IF NOT EXISTS {name} ({columns})")
        db.execute(f"DELETE FROM {name}")

    return create
