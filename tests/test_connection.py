"""What may go wrong on the way to the server, played by the replay server."""

import base64
import contextlib
import gc
import random
import signal
import socket
import ssl
import sys
import threading
import time
import warnings
from pathlib import Path

import pytest
from server import Replay, read_recording

import fourd

CERTS = Path(__file__).parent / "certs"
LOGIN = [
    (
        "C",
        b"001 LOGIN\r\nUSER-NAME-BASE64:RGVzaWduZXI=\r\nUSER-PASSWORD-BASE64:\r\nPREFERRED-IMAGE-TYPES:\r\n"
        b"REPLY-WITH-BASE64-TEXT:Y\r\nPROTOCOL-VERSION:13.0\r\n\r\n",
    ),
    (
        "S",
        b"001 OK\r\nServer-Version:13.0\r\nServer-Name:4D SQL Server\r\nProtocol-Version:13.0\r\n"
        b"Session-ID:54D38E40E06C4777B0910812F5F99DA5\r\nMessage:Welcome to 4D SQL Server!\r\n\r\n",
    ),
]
LOGOUT = [("C", b"002 LOGOUT\r\n\r\n"), ("S", b"002 OK\r\n\r\n")]
SQL = "SELECT id FROM T"


def request(number, sql=SQL):
    return (
        "C",
        b"%03d EXECUTE-STATEMENT\r\nSTATEMENT-BASE64:%s\r\nOutput-Mode:release\r\nFIRST-PAGE-SIZE:100\r\n\r\n"
        % (number, base64.b64encode(sql.encode())),
    )


@contextlib.contextmanager
def playing(*connections, tls=None):
    server = Replay([list(steps) for steps in connections], tls)
    try:
        yield server
    finally:
        server.close()
    assert not server.problems, server.problems[0]


def connect(server, **options):
    return fourd.connect(
        "127.0.0.1", "Designer", port=server.port, **{"connect_timeout": 10, "autocommit": True, **options}
    )


def test_nobody_listens():
    with socket.create_server(("127.0.0.1", 0)) as unused:
        port = unused.getsockname()[1]
    with pytest.raises(fourd.OperationalError) as caught:
        fourd.connect("127.0.0.1", port=port, connect_timeout=10)
    assert caught.value.sqlstate.startswith("08")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows numbers its sockets differently")
def test_many_open_files():
    """A socket number of 1024 or more used to be written past the end of an fd_set."""
    import resource

    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    wanted = 1200
    if hard != resource.RLIM_INFINITY and hard < wanted:
        pytest.skip("not allowed to open that many files")
    resource.setrlimit(resource.RLIMIT_NOFILE, (max(soft, wanted), hard))
    files = []
    try:
        while not files or files[-1].fileno() < 1024:
            files.append(open("/dev/null", "rb"))  # noqa: SIM115
        with playing([*LOGIN, *LOGOUT]) as server:
            connect(server).close()
    finally:
        for file in files:
            file.close()
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))


def test_unknown_host():
    with pytest.raises(fourd.OperationalError):
        fourd.connect("host.invalid", connect_timeout=10)


def test_server_never_answers_the_login():
    with playing(LOGIN[:1]) as server:
        start = time.monotonic()
        with pytest.raises(fourd.OperationalError):
            connect(server, connect_timeout=0.3)
        assert time.monotonic() - start < 5


def test_server_never_answers_a_statement():
    with playing([*LOGIN, request(2)]) as server:
        db = connect(server, read_timeout=0.3)
        start = time.monotonic()
        with pytest.raises(fourd.OperationalError) as caught:
            db.execute(SQL)
        assert caught.value.sqlstate.startswith("08")
        assert time.monotonic() - start < 5
        assert not db.connected
        with pytest.raises(fourd.OperationalError):
            db.execute(SQL)
        db.close()


def test_server_hangs_up():
    with playing([*LOGIN, request(2), ("X", b"")]) as server:
        db = connect(server)
        with pytest.raises(fourd.OperationalError) as caught:
            db.execute(SQL)
        assert caught.value.sqlstate.startswith("08")
        assert not db.connected
        assert "lost" in repr(db)
        db.close()


def test_lost_in_a_transaction():
    with playing([*LOGIN, request(2, "START TRANSACTION"), ("X", b"")]) as server:
        with pytest.raises(fourd.OperationalError), connect(server, autocommit=False) as db:
            db.execute("DELETE FROM T")
        assert db.closed


def test_interrupt():
    with playing([*LOGIN, request(2)]) as server:
        db = connect(server)
        timer = threading.Timer(0.3, db.interrupt)
        timer.start()
        with pytest.raises(fourd.OperationalError):
            db.execute(SQL)
        timer.join()
        assert not db.connected
        db.close()
        db.interrupt()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no such signals")
def test_control_c():
    # A shell starts what runs in the background with the signal ignored.
    handler = signal.signal(signal.SIGINT, signal.default_int_handler)
    try:
        with playing([*LOGIN, request(2)]) as server:
            db = connect(server)
            # os.kill() may hand the signal to another thread, which would not end the wait.
            timer = threading.Timer(0.3, signal.pthread_kill, (threading.main_thread().ident, signal.SIGINT))
            timer.start()
            with pytest.raises(KeyboardInterrupt):
                db.execute(SQL)
            timer.join()
            assert not db.connected
            db.close()
    finally:
        signal.signal(signal.SIGINT, handler)


def test_other_threads_run_while_waiting():
    """If the call held the GIL, this thread could not run until the time limit, and not interrupt it."""
    with playing([*LOGIN, request(2)]) as server:
        db = connect(server, read_timeout=20)
        start = time.monotonic()
        waiting = threading.Thread(target=lambda: pytest.raises(fourd.OperationalError, db.execute, SQL))
        waiting.start()
        for _ in range(5):
            time.sleep(0.1)
        assert waiting.is_alive()
        db.interrupt()
        waiting.join()
        assert time.monotonic() - start < 15
        db.close()


def test_unclosed_connection_warns():
    with playing([*LOGIN, *LOGOUT]) as server:
        db = connect(server)
        with pytest.warns(ResourceWarning):
            del db
            gc.collect()


# ---- TLS ----


def tls(certificate, client_ca=None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERTS / certificate)
    if client_ca:
        context.load_verify_locations(CERTS / client_ca)
        context.verify_mode = ssl.CERT_REQUIRED
    return context


@pytest.mark.parametrize(
    ("certificate", "options", "works"),
    [
        ("server.pem", {"sslmode": "preferred"}, True),
        ("server.pem", {"sslmode": "required"}, True),
        ("expired.pem", {"sslmode": "required"}, True),
        ("server.pem", {"sslmode": "verify_ca", "ssl_ca": "ca.pem"}, True),
        ("server.pem", {"sslmode": "verify_ca", "ssl_ca": "other-ca.pem"}, False),
        ("server.pem", {"sslmode": "verify_ca"}, False),
        ("expired.pem", {"sslmode": "verify_ca", "ssl_ca": "ca.pem"}, False),
        ("server.pem", {"sslmode": "verify_full", "ssl_ca": "ca.pem", "ssl_hostname": "localhost"}, True),
        ("server.pem", {"sslmode": "verify-full", "ssl_ca": "ca.pem", "ssl_hostname": "localhost"}, True),
        ("server.pem", {"sslmode": "verify_full", "ssl_ca": "ca.pem", "ssl_hostname": "example.org"}, False),
        ("expired.pem", {"sslmode": "verify_full", "ssl_ca": "ca.pem", "ssl_hostname": "localhost"}, False),
        ("server.pem", {"sslmode": "verify_ca", "ssl_ca": "missing.pem"}, False),
    ],
)
def test_tls(certificate, options, works):
    if "ssl_ca" in options:
        options = {**options, "ssl_ca": CERTS / options["ssl_ca"]}
    with playing([*LOGIN, *LOGOUT], tls=tls(certificate)) as server:
        if works:
            db = connect(server, **options)
            assert db.tls_active
            db.close()
        else:
            with pytest.raises(fourd.OperationalError):
                connect(server, **options)


def test_client_certificate():
    options = {"sslmode": "verify_ca", "ssl_ca": CERTS / "ca.pem"}
    with playing([*LOGIN, *LOGOUT], [], tls=tls("server.pem", "ca.pem")) as server:
        db = connect(server, ssl_cert=CERTS / "client.pem", **options)
        assert db.tls_active
        db.close()
        with pytest.raises(fourd.OperationalError):
            connect(server, **options)


@pytest.mark.parametrize(("sslmode", "works"), [("disabled", True), ("preferred", True), ("required", False)])
def test_server_without_tls(sslmode, works):
    with socket.create_server(("127.0.0.1", 0)) as listener:
        listener.settimeout(10)

        def serve():
            for _ in range(2 if sslmode == "preferred" else 1):
                client, _ = listener.accept()
                with client:
                    client.settimeout(10)
                    with contextlib.suppress(OSError):
                        if client.recv(4096).startswith(b"001 LOGIN"):
                            client.sendall(LOGIN[1][1])
                            client.recv(4096)
                            client.sendall(LOGOUT[1][1])

        thread = threading.Thread(target=serve)
        thread.start()
        try:
            db = fourd.connect(
                "127.0.0.1",
                "Designer",
                port=listener.getsockname()[1],
                sslmode=sslmode,
                connect_timeout=10,
            )
            assert works and not db.tls_active
            db.close()
        except fourd.OperationalError:
            assert not works
        thread.join()


# ---- damaged answers ----


def test_damaged_answers():
    """Whatever arrives, the result is a value or an error and never a crash."""
    recording = read_recording(Path(__file__).parent / "recordings" / "types-picture_and_object.txt")[0]
    answer = next(data for kind, data in recording if kind == "S" and b"Result-Set" in data)
    sql = "SELECT label, photo, extra FROM Types"
    chance = random.Random(4)
    outcomes = set()
    for _ in range(150):
        damaged = bytearray(answer)
        for _ in range(chance.randrange(1, 4)):
            # The headers and the first cells matter more than the picture's inside.
            place = chance.randrange(min(len(damaged), 450))
            action = chance.randrange(3)
            if action == 0:
                damaged[place] = chance.randrange(256)
            elif action == 1:
                del damaged[place : place + chance.randrange(1, 9)]
            else:
                damaged[place:place] = chance.randbytes(chance.randrange(1, 5))
        steps = [*LOGIN, request(2, sql), ("S", bytes(damaged)), ("X", b"")]
        server = Replay([steps])
        db = connect(server, read_timeout=5)
        try:
            db.execute(sql).fetchall()
            outcomes.add("value")
        except (fourd.Error, UnicodeError) as error:
            assert isinstance(error, fourd.Error), error
            outcomes.add("error")
        db.close()
        server.close()
    assert outcomes == {"value", "error"}


# ---- memory ----


@pytest.mark.skipif(not hasattr(sys, "gettotalrefcount"), reason="needs a debug build of Python")
def test_references():
    recording = read_recording(Path(__file__).parent / "recordings" / "types-picture_and_object.txt")[0]
    sql = "SELECT label, photo, extra FROM Types"

    def work():
        server = Replay([recording])
        db = connect(server)
        db.execute(sql).fetchall()
        db.close()
        server.close()
        with contextlib.suppress(fourd.Error):
            fourd.connect("127.0.0.1", port=server.port, connect_timeout=5)

    for _ in range(10):
        work()
    gc.collect()
    before = sys.gettotalrefcount()
    for _ in range(50):
        work()
    gc.collect()
    assert sys.gettotalrefcount() - before < 50


def test_no_warnings_on_import():
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        __import__("fourd")
