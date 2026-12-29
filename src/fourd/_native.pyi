from typing import Any, final

from ._types import Primitive

library_version: str

class Error(Exception): ...

@final
class Result:
    def next_page(self) -> list[tuple[Any, ...]] | None: ...
    def close(self) -> None: ...

@final
class Connection:
    connected: bool
    tls_active: bool
    def execute(
        self, sql: str, parameters: tuple[Primitive, ...], /
    ) -> tuple[tuple[tuple[str, int], ...] | None, int, Result | None]: ...
    def close(self) -> None: ...
    def interrupt(self) -> None: ...

def connect(
    type: type[Connection],
    host: str,
    port: int,
    user: str,
    password: str,
    connect_timeout: int,
    read_timeout: int,
    page_size: int,
    image_types: str,
    sslmode: int,
    ssl_ca: str | None,
    ssl_cert: str | None,
    ssl_key: str | None,
    ssl_hostname: str | None,
    /,
) -> Connection: ...
