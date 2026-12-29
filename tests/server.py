"""Stands between the tests and a 4D SQL server.

A recording is text: C (client) and S (server) lines with C-style escapes,
"--" between connections, "X" where the server hangs up by itself and "#" for
comments. When it is replayed the client has to send exactly what it sent when
it was recorded. The format is that of PDO_4D.
"""

from __future__ import annotations

import contextlib
import re
import socket
import ssl
import threading
from pathlib import Path

Step = tuple[str, bytes]

_NAMED = {7: r"\a", 8: r"\b", 9: r"\t", 10: r"\n", 11: r"\v", 12: r"\f", 13: r"\r", 92: r"\\"}
_ESCAPES = [_NAMED.get(b, chr(b) if 32 <= b < 127 else f"\\{b:03o}") for b in range(256)]
_BYTES = {text[1:].encode(): bytes([b]) for b, text in _NAMED.items()}
_ESCAPED = re.compile(rb"\\([0-7]{3}|.)")


def escape(data: bytes) -> str:
    return "".join([_ESCAPES[b] for b in data])


def unescape(text: str) -> bytes:
    def replace(match: re.Match[bytes]) -> bytes:
        token = match.group(1)
        return bytes([int(token, 8)]) if len(token) == 3 else _BYTES[token]

    return _ESCAPED.sub(replace, text.encode("ascii"))


def read_recording(path: Path) -> list[list[Step]]:
    connections: list[list[Step]] = [[]]
    for line in path.read_text("ascii").split("\n"):
        line = line.rstrip("\r")
        if line == "--":
            connections.append([])
        elif line and line[0] != "#":
            connections[-1].append((line[0], unescape(line[2:])))
    return connections


class _Server:
    def __init__(self) -> None:
        self.problems: list[str] = []
        self.accepted = 0
        self._sockets: list[socket.socket] = []
        self._threads: list[threading.Thread] = []
        self._stopping = False
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port: int = self._listener.getsockname()[1]
        self._start(self._accept)

    def _start(self, target, *args) -> None:
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _accept(self) -> None:
        while True:
            try:
                client, _ = self._listener.accept()
            except OSError:
                return
            if self._stopping:
                client.close()
                return
            self._sockets.append(client)
            number, self.accepted = self.accepted, self.accepted + 1
            self._start(self._serve, client, number)

    def _serve(self, client: socket.socket, number: int) -> None:
        raise NotImplementedError

    def close(self) -> None:
        self._stopping = True
        # Closing a listener does not wake accept() everywhere; connecting does.
        with contextlib.suppress(OSError):
            socket.create_connection(("127.0.0.1", self.port), 5).close()
        self._threads[0].join(10)
        self._listener.close()
        for thread in self._threads[1:]:
            thread.join(0.5)
        for client in self._sockets:
            with contextlib.suppress(OSError):
                client.shutdown(socket.SHUT_RDWR)
            client.close()
        for thread in self._threads:
            thread.join(10)


class Replay(_Server):
    """Plays the server's part from a recording, inside TLS if given a context."""

    def __init__(self, connections: list[list[Step]], tls: ssl.SSLContext | None = None) -> None:
        self._connections = connections
        self._tls = tls
        super().__init__()

    def _serve(self, client: socket.socket, number: int) -> None:
        if self._tls is not None:
            try:
                client = self._tls.wrap_socket(client, server_side=True)
            except (OSError, ssl.SSLError):
                client.close()
                return
            self._sockets.append(client)
        if number >= len(self._connections):
            self.problems.append("one connection more than was recorded")
            client.close()
            return
        with contextlib.suppress(OSError):  # the client may go away
            self._play(client, self._connections[number])

    def _play(self, client: socket.socket, steps: list[Step]) -> None:
        for kind, data in steps:
            if kind == "X":
                client.close()
                return
            if kind == "S":
                client.sendall(data)
                continue
            seen = b""
            while len(seen) < len(data):
                more = client.recv(min(65536, len(data) - len(seen)))
                if not more:
                    return
                seen += more
                if not data.startswith(seen):
                    self.problems.append(f"the client sent\n  {escape(seen)}\ninstead of\n  {escape(data)}")
                    client.close()
                    return
        if more := client.recv(65536):
            self.problems.append(f"the client sent more than was recorded\n  {escape(more)}")
            client.close()


class Record(_Server):
    """Forwards to a real server and writes the conversation down."""

    def __init__(self, path: Path, host: str, port: int) -> None:
        self._path = path
        self._address = (host, port)
        self._logs: list[list[Step]] = []
        self._lock = threading.Lock()
        super().__init__()

    def _serve(self, client: socket.socket, number: int) -> None:
        log: list[Step] = []
        self._logs.append(log)
        server = socket.create_connection(self._address)
        self._sockets.append(server)
        self._start(self._forward, server, client, "S", log)
        self._forward(client, server, "C", log)

    def _forward(self, source: socket.socket, target: socket.socket, kind: str, log: list[Step]) -> None:
        with contextlib.suppress(OSError):
            while data := source.recv(65536):
                with self._lock:
                    if log and log[-1][0] == kind:
                        log[-1] = (kind, log[-1][1] + data)
                    else:
                        log.append((kind, data))
                target.sendall(data)
        with contextlib.suppress(OSError):
            target.shutdown(socket.SHUT_WR)

    def close(self) -> None:
        super().close()
        text = "--\n".join("".join(f"{kind} {escape(data)}\n" for kind, data in log) for log in self._logs)
        self._path.write_text(text, "ascii", newline="\n")
