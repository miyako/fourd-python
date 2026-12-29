"""The dialect: connections, result names and reflection."""

# pyright: reportIncompatibleMethodOverride=false, reportIncompatibleVariableOverride=false
from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from sqlalchemy import exc, pool, util
from sqlalchemy import types as sqltypes
from sqlalchemy.engine import default, reflection

from .._types import TypeCode
from .compiler import (
    MAX_NAME,
    FourDCompiler,
    FourDDDLCompiler,
    FourDIdentifierPreparer,
    FourDTypeCompiler,
)
from .types import (
    BLOB,
    BOOLEAN,
    COLSPECS,
    INT32,
    INT64,
    INTERVAL,
    OBJECT,
    PICTURE,
    REAL,
    SMALLINT,
    TEXT,
    TIMESTAMP,
    UUID,
    VARCHAR,
)

_TYPES: dict[int, Any] = {
    1: BOOLEAN,
    2: SMALLINT,  # a byte
    3: SMALLINT,
    4: INT32,
    5: INT64,
    6: REAL,
    7: sqltypes.FLOAT,
    8: TIMESTAMP,
    9: INTERVAL,
    10: VARCHAR,
    12: PICTURE,
    13: UUID,
    14: TEXT,
    18: BLOB,
    21: OBJECT,
}
_WORD = re.compile(r"'[^']*'|\[([^\]]*)\]|([A-Za-z_][A-Za-z0-9_]*)")
# What 4D appends to the name of a foreign key
_RELATION_SUFFIX = re.compile(r"M1R$")
_DATETIME = sqltypes.DateTime()
_INTEGERS = ("page_size",)
_NUMBERS = ("connect_timeout", "read_timeout")
_TEXTS = ("image_types", "sslmode", "ssl_ca", "ssl_cert", "ssl_key", "ssl_hostname")


class FourDExecutionContext(default.DefaultExecutionContext):
    @util.memoized_property
    def _spelling(self) -> dict[str, str]:
        names: dict[str, str] = {}
        for bracketed, word in _WORD.findall(self.statement or ""):
            name = bracketed or word
            names.setdefault(name.upper(), name)
        return names

    def _translate_colname(self, colname: str) -> tuple[str, str | None]:  # type: ignore[override]
        # SELECT id returns "ID". Give the name back as the statement has it.
        wanted = self._spelling.get(colname) if colname == colname.upper() else None
        return (colname, None) if wanted is None or wanted == colname else (wanted, colname)

    def get_result_processor(self, type_: Any, colname: str, coltype: Any) -> Any:
        # The driver returns a date for midnight and a datetime otherwise. In a
        # column that is a mixture, which pandas takes for objects.
        if type_._isnull and coltype in (TypeCode.DATE, TypeCode.TIMESTAMP):
            type_ = _DATETIME
        return super().get_result_processor(type_, colname, coltype)


class FourDDialect(default.DefaultDialect):
    name = "fourd"
    driver = "fourd"
    default_paramstyle = "qmark"

    statement_compiler = FourDCompiler
    ddl_compiler = FourDDDLCompiler
    type_compiler_cls = FourDTypeCompiler
    preparer = FourDIdentifierPreparer
    execution_ctx_cls = FourDExecutionContext
    colspecs = COLSPECS

    supports_statement_cache = True
    supports_native_boolean = True
    supports_native_uuid = True
    supports_native_decimal = False
    supports_default_values = False
    supports_default_metavalue = False
    supports_empty_insert = False
    supports_multivalues_insert = True
    supports_sane_rowcount = True
    supports_sane_multi_rowcount = True
    supports_sequences = False
    supports_schemas = False
    supports_alter = True
    supports_comments = False
    supports_is_distinct_from = False
    div_is_floordiv = False
    use_insertmanyvalues = False
    postfetch_lastrowid = False
    insert_returning = update_returning = delete_returning = False
    max_identifier_length = MAX_NAME
    default_schema_name = None

    @classmethod
    def import_dbapi(cls) -> Any:
        import fourd

        return fourd

    @classmethod
    def get_pool_class(cls, url: Any) -> Any:
        return pool.QueuePool

    # ---- connections ----

    def create_connect_args(self, url: Any) -> Any:
        if url.database:
            raise exc.ArgumentError(f"4D serves one database, so the URL cannot name one: {url.database!r}")
        options: dict[str, Any] = {}
        for name, value in url.query.items():
            if not isinstance(value, str):
                raise exc.ArgumentError(f"{name} is in the URL more than once")
            try:
                if name in _INTEGERS:
                    options[name] = int(value)
                elif name in _NUMBERS:
                    options[name] = float(value)
                elif name in _TEXTS:
                    options[name] = value
                else:
                    raise exc.ArgumentError(f"unknown option in the URL: {name}")
            except ValueError:
                raise exc.ArgumentError(f"{name} in the URL is not a number: {value!r}") from None
        if url.port:
            options["port"] = url.port
        return [url.host or "localhost", url.username or "", url.password or ""], options

    def get_isolation_level_values(self, dbapi_conn: Any) -> Any:
        return ["READ COMMITTED", "AUTOCOMMIT"]

    def get_default_isolation_level(self, dbapi_conn: Any) -> Any:
        return "READ COMMITTED"

    def get_isolation_level(self, dbapi_connection: Any) -> Any:
        return "AUTOCOMMIT" if dbapi_connection.autocommit else "READ COMMITTED"

    def set_isolation_level(self, dbapi_connection: Any, level: Any) -> None:
        dbapi_connection.autocommit = level == "AUTOCOMMIT"

    def detect_autocommit_setting(self, dbapi_conn: Any) -> bool:
        return bool(dbapi_conn.autocommit)

    def do_ping(self, dbapi_connection: Any) -> bool:
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM _USER_SCHEMAS")
        return True

    def is_disconnect(self, e: Any, connection: Any, cursor: Any) -> bool:
        assert self.dbapi is not None
        if isinstance(e, self.dbapi.InterfaceError):
            return "connection is closed" in str(e)
        return isinstance(e, self.dbapi.Error) and e.sqlstate.startswith("08")

    def _get_server_version_info(self, connection: Any) -> Any:
        return None

    # ---- reflection ----

    def _query(self, connection: Any, sql: str, *parameters: Any) -> list[Any]:
        return list(connection.exec_driver_sql(sql, parameters))

    @reflection.cache
    def _relations(self, connection: Any, **kw: Any) -> dict[str, tuple[str, bool]]:
        """Real name, and whether it is a view, by the name in lower case."""
        names = {
            row[0].lower(): (row[0], False)
            for row in self._query(connection, "SELECT TABLE_NAME FROM _USER_TABLES")
        }
        for row in self._query(connection, "SELECT VIEW_NAME FROM _USER_VIEWS"):
            names[row[0].lower()] = (row[0], True)
        return names

    def _find(self, connection: Any, name: str, schema: str | None, **kw: Any) -> tuple[str, bool]:
        # 4D takes names in any case, but keeps and compares them as created.
        found = None
        if self._is_default_schema(connection, schema, **kw):
            found = self._relations(connection, info_cache=kw.get("info_cache")).get(name.lower())
        if found is None:
            raise exc.NoSuchTableError(f"{schema}.{name}" if schema else name)
        return found

    def _is_default_schema(self, connection: Any, schema: str | None, **kw: Any) -> bool:
        if schema is None:
            return True
        return schema in self.get_schema_names(connection, info_cache=kw.get("info_cache"))[:1]

    @reflection.cache
    def get_schema_names(self, connection: Any, **kw: Any) -> list[str]:
        rows = self._query(connection, "SELECT SCHEMA_NAME FROM _USER_SCHEMAS ORDER BY SCHEMA_ID")
        return [row[0] for row in rows]

    def has_table(self, connection: Any, table_name: str, schema: str | None = None, **kw: Any) -> bool:
        self._ensure_has_table_connection(connection)
        try:
            self._find(connection, table_name, schema, **kw)
        except exc.NoSuchTableError:
            return False
        return True

    def has_index(
        self, connection: Any, table_name: str, index_name: str, schema: str | None = None, **kw: Any
    ) -> bool:
        if not self.has_table(connection, table_name, schema, **kw):
            return False
        indexes = self.get_indexes(connection, table_name, schema, **kw)
        return any((index["name"] or "").lower() == index_name.lower() for index in indexes)

    def has_sequence(self, connection: Any, sequence_name: str, schema: str | None = None, **kw: Any) -> bool:
        return False

    @reflection.cache
    def get_table_names(self, connection: Any, schema: str | None = None, **kw: Any) -> list[str]:
        return self._names(connection, schema, False, **kw)

    @reflection.cache
    def get_view_names(self, connection: Any, schema: str | None = None, **kw: Any) -> list[str]:
        return self._names(connection, schema, True, **kw)

    def _names(self, connection: Any, schema: str | None, views: bool, **kw: Any) -> list[str]:
        if not self._is_default_schema(connection, schema, **kw):
            return []
        relations = self._relations(connection, info_cache=kw.get("info_cache"))
        return [name for name, is_view in relations.values() if is_view == views]

    @reflection.cache
    def get_columns(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> list[Any]:
        name, is_view = self._find(connection, table_name, schema, **kw)
        if is_view:
            rows = self._query(
                connection,
                "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH FROM _USER_VIEW_COLUMNS WHERE VIEW_NAME = ?",
                name,
            )
            # It has a NULLABLE too, which is false for every column.
            rows = [(*row, True, False) for row in rows]
        else:
            rows = self._query(
                connection,
                "SELECT COLUMN_NAME, DATA_TYPE, DATA_LENGTH, NULLABLE, AUTOINCREMENT FROM _USER_COLUMNS "
                "WHERE TABLE_NAME = ? ORDER BY COLUMN_ID",
                name,
            )
        columns = []
        for column, code, length, nullable, autoincrement in rows:
            type_: Any = _TYPES.get(code)
            if type_ is None:
                util.warn(f"Did not recognize type {code} of column {column!r}")
                type_ = sqltypes.NullType
            elif type_ is VARCHAR and length:
                type_ = VARCHAR(length // 2)  # in bytes, two for each character
            columns.append(
                {
                    "name": column,
                    "type": sqltypes.to_instance(type_),
                    "nullable": bool(nullable),
                    "default": None,
                    "autoincrement": bool(autoincrement),
                }
            )
        return columns

    def _constraints(self, connection: Any, table: str, kind: str) -> list[Any]:
        """Identifier, name, delete rule, other table and pairs of columns."""
        constraints = self._query(
            connection,
            "SELECT CONSTRAINT_ID, CONSTRAINT_NAME, DELETE_RULE, RELATED_TABLE_NAME FROM _USER_CONSTRAINTS "
            "WHERE TABLE_NAME = ? AND CONSTRAINT_TYPE = ?",
            table,
            kind,
        )
        columns = defaultdict(list)
        for row in self._query(
            connection,
            "SELECT CONSTRAINT_ID, COLUMN_NAME, RELATED_COLUMN_NAME FROM _USER_CONS_COLUMNS "
            "WHERE TABLE_NAME = ? ORDER BY COLUMN_POSITION",
            table,
        ):
            columns[row[0]].append((row[1], row[2]))
        return [(*row, columns[row[0]]) for row in constraints]

    @reflection.cache
    def get_pk_constraint(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> Any:
        name, _ = self._find(connection, table_name, schema, **kw)
        for _, constraint, _, _, columns in self._constraints(connection, name, "P"):
            return {"constrained_columns": [column for column, _ in columns], "name": constraint or None}
        return reflection.ReflectionDefaults.pk_constraint()

    @reflection.cache
    def get_foreign_keys(self, connection: Any, table_name: str, schema: str | None = None, **kw: Any) -> Any:
        name, _ = self._find(connection, table_name, schema, **kw)
        return [
            {
                "name": _RELATION_SUFFIX.sub("", constraint) or None,
                "constrained_columns": [column for column, _ in columns],
                "referred_schema": schema,
                "referred_table": other,
                "referred_columns": [column for _, column in columns],
                "options": {"ondelete": "CASCADE"} if rule == "CASCADE" else {},
            }
            for _, constraint, rule, other, columns in self._constraints(connection, name, "R")
        ]

    @reflection.cache
    def get_indexes(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> list[Any]:
        name, _ = self._find(connection, table_name, schema, **kw)
        columns = defaultdict(list)
        for row in self._query(
            connection,
            "SELECT INDEX_UUID, COLUMN_NAME FROM _USER_IND_COLUMNS "
            "WHERE TABLE_NAME = ? ORDER BY COLUMN_POSITION",
            name,
        ):
            columns[row[0]].append(row[1])
        return [
            {"name": index, "column_names": columns[identifier], "unique": bool(unique)}
            for identifier, index, unique in self._query(
                connection,
                "SELECT INDEX_UUID, INDEX_NAME, UNIQUENESS FROM _USER_INDEXES WHERE TABLE_NAME = ?",
                name,
            )
            if index  # those of primary keys and unique columns have no name
        ]

    @reflection.cache
    def get_unique_constraints(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> list[Any]:
        # They have no names. CREATE UNIQUE INDEX makes an ordinary index.
        name, _ = self._find(connection, table_name, schema, **kw)
        key = self.get_pk_constraint(connection, table_name, schema, **kw)["constrained_columns"]
        rows = self._query(
            connection,
            "SELECT COLUMN_NAME FROM _USER_COLUMNS WHERE TABLE_NAME = ? AND UNIQUENESS = TRUE "
            "ORDER BY COLUMN_ID",
            name,
        )
        return [{"name": None, "column_names": [row[0]]} for row in rows if [row[0]] != key]

    def get_check_constraints(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> list[Any]:
        self._find(connection, table_name, schema, **kw)
        return []

    def get_table_comment(
        self, connection: Any, table_name: str, schema: str | None = None, **kw: Any
    ) -> Any:
        self._find(connection, table_name, schema, **kw)
        return {"text": None}

    def get_view_definition(
        self, connection: Any, view_name: str, schema: str | None = None, **kw: Any
    ) -> str:
        if not self._find(connection, view_name, schema, **kw)[1]:
            raise exc.NoSuchTableError(view_name)
        raise NotImplementedError("4D does not tell how a view is defined")
