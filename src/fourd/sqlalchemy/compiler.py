"""Writes SQL as 4D takes it.

Where 4D has another way to say something it is used. Where it has none a
CompileError says so, which is more helpful than 4D's "syntax error".
"""

# pyright: reportIncompatibleMethodOverride=false, reportIncompatibleVariableOverride=false
from __future__ import annotations

import hashlib
from typing import Any, ClassVar, NoReturn

from sqlalchemy import exc, schema
from sqlalchemy.sql import compiler, elements, functions, operators, selectable, sqltypes, visitors
from sqlalchemy.sql.base import _NoneName
from sqlalchemy.sql.expression import case, not_, true
from sqlalchemy.sql.expression import false as false_

from ._reserved_words import RESERVED_WORDS
from .types import Count

MAX_NAME = 31
_CONDITIONS = (
    elements.BooleanClauseList,
    elements.AsBoolean,
    selectable.Exists,
    elements.CollectionAggregate,
)


def refuse(what: str, instead: str = "") -> NoReturn:
    raise exc.CompileError(f"4D's SQL has no {what}{'; ' + instead if instead else ''}")


def generated_name(*parts: str) -> str:
    """Join the parts to a name that is short enough and stays the same."""
    name = "_".join(parts)
    if len(name) > MAX_NAME:
        name = f"{name[: MAX_NAME - 9]}_{hashlib.sha256(name.encode()).hexdigest()[:8]}"
    return name


def _is_condition(element: Any) -> bool:
    while isinstance(element, elements.Grouping):
        element = element.element
    if isinstance(element, _CONDITIONS):
        return True
    if isinstance(element, elements.BinaryExpression):
        return operators.is_comparison(element.operator)
    return isinstance(element, elements.UnaryExpression) and element.operator in (
        operators.inv,
        operators.exists,
    )


def _joins_by_columns(onclause: Any) -> bool:
    while isinstance(onclause, elements.Grouping):
        onclause = onclause.element
    if isinstance(onclause, elements.BooleanClauseList) and onclause.operator is operators.and_:
        return any(_joins_by_columns(clause) for clause in onclause.clauses)
    if not isinstance(onclause, elements.BinaryExpression):
        return isinstance(onclause, elements.TextClause)  # who writes it is to know
    return onclause.operator is operators.eq and all(
        isinstance(side, elements.ColumnClause) for side in (onclause.left, onclause.right)
    )


class FourDCompiler(compiler.SQLCompiler):
    extract_map: ClassVar[Any] = {
        **compiler.SQLCompiler.extract_map,
        "dow": "weekday",
        "doy": "dayofyear",
        "milliseconds": "millisecond",
    }

    # ---- operators and values ----

    def visit_ne_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return self._generate_generic_binary(binary, " <> ", **kw)

    def visit_concat_op_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return f"CONCAT({self.process(binary.left, **kw)}, {self.process(binary.right, **kw)})"

    def visit_concat_op_expression_clauselist(self, clauselist: Any, operator: Any, **kw: Any) -> str:
        return self._concat([self.process(clause, **kw) for clause in clauselist.clauses])

    def visit_concat_func(self, fn: Any, **kw: Any) -> str:
        return self._concat([self.process(clause, **kw) for clause in fn.clauses])

    def _concat(self, parts: list[str]) -> str:
        text = parts[0]
        for part in parts[1:]:
            text = f"CONCAT({text}, {part})"
        return text

    def visit_mod_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return f"MOD({self.process(binary.left, **kw)}, {self.process(binary.right, **kw)})"

    def visit_truediv_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return f"{self.process(binary.left, **kw)} / {self.process(binary.right, **kw)}"

    def visit_floordiv_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return f"FLOOR({self.process(binary.left, **kw)} / {self.process(binary.right, **kw)})"

    def visit_is__binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return self._is(binary, " IS ", False, **kw)

    def visit_is_not_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return self._is(binary, " IS NOT ", True, **kw)

    def _is(self, binary: Any, text: str, negated: bool, **kw: Any) -> str:
        # 4D has IS NULL, but not IS TRUE.
        if not isinstance(binary.right, (elements.True_, elements.False_)):
            return self._generate_generic_binary(binary, text, **kw)
        left = self.process(binary.left, **kw)
        wanted = isinstance(binary.right, elements.True_) != negated
        equal = f"{left} = {'TRUE' if wanted else 'FALSE'}"
        return f"({equal} OR {left} IS NULL)" if negated else equal

    def visit_in_op_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return self._generate_generic_binary(self._typed_in(binary), " IN ", **kw)

    def visit_not_in_op_binary(self, binary: Any, operator: Any, **kw: Any) -> str:
        return f"({self._generate_generic_binary(self._typed_in(binary), ' NOT IN ', **kw)})"

    def _typed_in(self, binary: Any) -> Any:
        # SQLAlchemy takes an empty list of intervals for one of datetimes.
        if isinstance(binary.left.type, sqltypes.Interval) and isinstance(
            binary.right, elements.BindParameter
        ):
            binary = binary._clone()
            binary.right = binary.right._with_binary_element_type(binary.left.type)
        return binary

    def visit_unary(self, unary: Any, add_to_result_map: Any = None, **kw: Any) -> str:
        if kw.get("within_columns_clause") and _is_condition(unary):
            kw["within_columns_clause"] = False
            yes = super().visit_unary(unary, add_to_result_map=add_to_result_map, **kw)
            return f"CASE WHEN {yes} THEN TRUE WHEN {self.process(not_(unary), **kw)} THEN FALSE END"
        return super().visit_unary(unary, add_to_result_map=add_to_result_map, **kw)

    def visit_case(self, clause: Any, **kw: Any) -> str:
        kw["within_columns_clause"] = False
        return super().visit_case(clause, **kw)

    def visit_true(self, expr: Any, **kw: Any) -> str:
        return "TRUE"

    def visit_false(self, expr: Any, **kw: Any) -> str:
        return "FALSE"

    def visit_is_true_unary_operator(self, element: Any, operator: Any, **kw: Any) -> str:
        return self._truth(element.element, "TRUE", **kw)

    def visit_is_false_unary_operator(self, element: Any, operator: Any, **kw: Any) -> str:
        return self._truth(element.element, "FALSE", **kw)

    def _truth(self, element: Any, wanted: str, **kw: Any) -> str:
        # A Boolean is no condition in 4D: WHERE active is a syntax error.
        if _is_condition(element):
            text = self.process(element, **kw)
            return text if wanted == "TRUE" else f"NOT ({text})"
        return f"{self.process(element, **kw)} = {wanted}"

    def _generate_delimited_and_list(self, clauses: Any, **kw: Any) -> str:
        count, processed = elements.BooleanClauseList._process_clauses_for_boolean(
            operators.and_, elements.True_._singleton, elements.False_._singleton, clauses
        )
        if count == 1 and isinstance(processed[0], (elements.True_, elements.False_)):
            return "1 = 1" if isinstance(processed[0], elements.True_) else "1 = 0"
        return super()._generate_delimited_and_list(clauses, **kw)

    def visit_empty_set_op_expr(self, type_: Any, expand_op: Any, **kw: Any) -> str:
        return self.visit_empty_set_expr(type_, **kw)

    def visit_empty_set_expr(self, element_types: Any, **kw: Any) -> str:
        # 4D compares the types even if there is nothing to compare.
        value = "1"
        if len(element_types) > 1:
            refuse("comparison of several values at once")
        if element_types and isinstance(
            element_types[0], (sqltypes.Time, sqltypes.Interval, sqltypes._AbstractInterval)
        ):
            value = "CAST(0 AS INTERVAL)"
        elif element_types:
            kind = element_types[0]._type_affinity
            if issubclass(kind, (sqltypes.String, sqltypes.Enum, sqltypes.Uuid)):
                value = "SCHEMA_NAME"
            elif issubclass(kind, sqltypes.Boolean):
                value = "TRUE"
            elif issubclass(kind, (sqltypes.Date, sqltypes.DateTime)):
                value = "CURRENT_TIMESTAMP()"
        return f"SELECT {value} FROM _USER_SCHEMAS WHERE 1 = 0"

    def visit_tuple(self, clauselist: Any, **kw: Any) -> str:
        refuse("comparison of several values at once", "compare the columns one by one")

    def visit_cast(self, cast: Any, **kw: Any) -> str:
        # The name of the type stands alone: CAST(x AS VARCHAR(5)) is not parsed.
        name = self.process(cast.typeclause, **kw).partition("(")[0]
        return f"CAST({self.process(cast.clause, **kw)} AS {name})"

    # ---- functions ----

    def visit_now_func(self, fn: Any, **kw: Any) -> str:
        return "CURRENT_TIMESTAMP()"

    def visit_current_timestamp_func(self, fn: Any, **kw: Any) -> str:
        return "CURRENT_TIMESTAMP()"

    visit_localtimestamp_func = visit_sysdate_func = visit_current_timestamp_func

    def visit_current_date_func(self, fn: Any, **kw: Any) -> str:
        return "CURRENT_DATE()"

    def visit_current_time_func(self, fn: Any, **kw: Any) -> str:
        return "CURRENT_TIME()"

    visit_localtime_func = visit_current_time_func

    def visit_char_length_func(self, fn: Any, **kw: Any) -> str:
        return "LENGTH" + self.function_argspec(fn, **kw)

    def visit_over(self, over: Any, **kw: Any) -> str:
        refuse("window functions")

    def visit_funcfilter(self, funcfilter: Any, **kw: Any) -> str:
        refuse("FILTER clause")

    def visit_withingroup(self, withingroup: Any, **kw: Any) -> str:
        refuse("WITHIN GROUP clause")

    def visit_nulls_first_op_unary_modifier(self, unary: Any, modifier: Any, **kw: Any) -> str:
        refuse("NULLS FIRST")

    def visit_nulls_last_op_unary_modifier(self, unary: Any, modifier: Any, **kw: Any) -> str:
        refuse("NULLS LAST")

    # ---- SELECT ----

    def default_from(self) -> str:
        return " FROM _USER_SCHEMAS"  # which has exactly one row

    def visit_subquery(self, subquery: Any, **kw: Any) -> str:
        refuse(
            "subqueries in FROM",
            "use a view, or run two queries; in the ORM use selectinload() rather than joinedload() with "
            "a LIMIT, and select(func.count()).select_from(...) rather than Query.count()",
        )

    def visit_alias(self, alias: Any, asfrom: bool = False, **kw: Any) -> str:
        if asfrom and isinstance(alias.element, (selectable.SelectBase, selectable.Values)):
            self.visit_subquery(alias)
        return super().visit_alias(alias, asfrom=asfrom, **kw)

    def visit_join(self, join: Any, *args: Any, **kw: Any) -> str:
        if (join.isouter or join.full) and not _joins_by_columns(join.onclause):
            # 4D gives the result of an inner join instead, without a word.
            refuse("outer joins without a comparison like a.x = b.y in ON, together with others by AND")
        return super().visit_join(join, *args, **kw)

    def visit_cte(self, cte: Any, *args: Any, **kw: Any) -> str:
        refuse("WITH", "use a view, or run two queries")

    def visit_lateral(self, lateral_: Any, **kw: Any) -> str:
        refuse("LATERAL")

    def visit_tablesample(self, tablesample: Any, asfrom: bool = False, **kw: Any) -> str:
        refuse("TABLESAMPLE")

    def visit_values(self, element: Any, *args: Any, **kw: Any) -> str:
        refuse("VALUES outside of INSERT")

    def visit_compound_select(self, cs: Any, *args: Any, **kw: Any) -> str:
        refuse(f"{cs.keyword.name.replace('_', ' ')}", "run the queries one by one")

    def visit_savepoint(self, savepoint_stmt: Any, **kw: Any) -> str:
        refuse("savepoints")

    def visit_label(
        self,
        label: Any,
        add_to_result_map: Any = None,
        within_label_clause: bool = False,
        within_columns_clause: bool = False,
        **kw: Any,
    ) -> str:
        if within_columns_clause and not within_label_clause:
            for element in visitors.iterate(label.element):
                if isinstance(element, (selectable.ScalarSelect, selectable.Exists)):
                    refuse("subqueries among the columns of a SELECT", "use a join, or run two queries")
            if _is_condition(label.element):
                # A condition is no value in 4D: SELECT a = b is a syntax error.
                condition = label.element
                value = case((condition, true()), (not_(condition), false_()))
                label = compiler._CompileLabel(value, label.name, alt_names=(label, *label._alt_names))
        return super().visit_label(
            label,
            add_to_result_map=add_to_result_map,
            within_label_clause=within_label_clause,
            within_columns_clause=within_columns_clause,
            **kw,
        )

    def _label_select_column(
        self,
        select: Any,
        column: Any,
        populate_result_map: Any,
        asfrom: Any,
        column_clause_args: Any,
        *args: Any,
        **kw: Any,
    ) -> Any:
        if self.isinsert:
            # 4D 21.2 crashes, the whole server, on INSERT ... SELECT ? FROM ...
            column_clause_args = {**column_clause_args, "literal_execute": True}
        return super()._label_select_column(
            select, column, populate_result_map, asfrom, column_clause_args, *args, **kw
        )

    def _add_to_result_map(self, keyname: Any, name: Any, objects: Any, type_: Any) -> None:
        for item in objects:
            element = item
            while isinstance(element, (elements.Label, elements.Grouping)):
                element = element.element
            if isinstance(element, functions.count):
                type_ = Count()
                break
        super()._add_to_result_map(keyname, name, objects, type_)

    def group_by_clause(self, select: Any, **kw: Any) -> str:
        return self._by("GROUP BY", select._group_by_clauses, **kw)

    def order_by_clause(self, select: Any, **kw: Any) -> str:
        return self._by("ORDER BY", select._order_by_clauses, **kw)

    def _by(self, keyword: str, clauses: Any, **kw: Any) -> str:
        parts: list[str] = []
        for clause in clauses:
            parts.extend(self._by_one(keyword, clause, **kw))
        return f" {keyword} {', '.join(parts)}" if parts else ""

    @property
    def _compile_state(self) -> Any:
        stack: Any = self.stack
        return stack[-1]["compile_state"]

    def _by_one(self, keyword: str, clause: Any, **kw: Any) -> list[str]:
        """4D sorts and groups by a column or by the number of a result column, by nothing else."""
        if isinstance(clause, elements.ClauseList):
            return [part for inner in clause.clauses for part in self._by_one(keyword, inner, **kw)]
        element = clause
        suffix = ""
        while True:
            if isinstance(element, (elements._label_reference, elements.Grouping)):
                element = element.element
            elif isinstance(element, elements.UnaryExpression) and element.modifier in (
                operators.asc_op,
                operators.desc_op,
            ):
                suffix = suffix or (" DESC" if element.modifier is operators.desc_op else " ASC")
                element = element.element
            elif isinstance(element, elements._textual_label_reference):
                state = self._compile_state
                found = state._label_resolve_dict[0].get(element.element)
                if found is None:
                    return [self.process(clause, **kw)]
                element = found
            elif isinstance(element, elements.ClauseList):
                return self._by_one(keyword, element, **kw)
            else:
                break
        if isinstance(element, elements.UnaryExpression) and element.modifier is not None:
            return [self.process(element, **kw)]  # refuses NULLS FIRST
        plain = element.element if isinstance(element, elements.Label) else element
        if isinstance(plain, (elements.ColumnClause, elements.TextClause)):
            return [self.process(plain, **kw) + suffix]
        columns = [entry[3] for entry in self._compile_state.columns_plus_names]
        for number, column in enumerate(columns, 1):
            other: Any = column.element if isinstance(column, elements.Label) else column
            if other is plain or other.compare(plain):
                return [f"{number}{suffix}"]
        refuse(f"{keyword} with an expression", "add it to the columns of the SELECT")

    def limit_clause(self, select: Any, **kw: Any) -> str:
        text = ""
        if select._limit_clause is not None:
            text += " LIMIT " + self.process(select._limit_clause, **kw)
        if select._offset_clause is not None:
            text += " OFFSET " + self.process(select._offset_clause, **kw)
        return text


class FourDDDLCompiler(compiler.DDLCompiler):
    def get_column_specification(self, column: Any, **kw: Any) -> str:
        if column.computed is not None or column.identity is not None:
            refuse("computed or identity columns")
        if column.server_default is not None and column.server_default.has_argument:
            refuse(f"DEFAULT, which {column} asks for", "use default= rather than server_default=")
        type_ = self.dialect.type_compiler_instance.process(column.type)
        text = f"{self.preparer.format_column(column)} {type_}"
        if not column.nullable:
            text += " NOT NULL"
            if column.table is not None and any(
                isinstance(constraint, schema.UniqueConstraint) and list(constraint.columns) == [column]
                for constraint in column.table.constraints
            ):
                text += " UNIQUE"
        if (
            column.table is not None
            and column is column.table._autoincrement_column
            and column.default is None
        ):
            text += " AUTO_INCREMENT"
        return text

    def visit_check_constraint(self, constraint: Any, **kw: Any) -> str:
        refuse("CHECK constraints")

    visit_column_check_constraint = visit_check_constraint

    def visit_unique_constraint(self, constraint: Any, **kw: Any) -> str | None:  # type: ignore[override]
        # 4D has UNIQUE as a part of NOT NULL UNIQUE after a column, so
        # get_column_specification writes it. It parses CREATE UNIQUE INDEX
        # but then lets duplicates in, which would be a trap.
        if len(constraint.columns) != 1:
            refuse("unique constraints over several columns", "make them the primary key")
        for column in constraint.columns:
            if column.nullable:
                refuse(
                    f"unique constraints on a column that may be NULL, as {column} is", "set nullable=False"
                )
        return None

    def visit_foreign_key_constraint(self, constraint: Any, **kw: Any) -> str:
        # 4D insists on a name, and deletes the records that refer to a deleted
        # one unless told otherwise. Both rules have to be the same.
        name = constraint.name
        if not name or isinstance(name, _NoneName):
            name = generated_name("fk", constraint.table.name, *constraint.column_keys)
            quoted = self.preparer.quote(name)
        else:
            quoted = self.preparer.format_constraint(constraint)
        rule = "RESTRICT"
        for option, value in (("ON DELETE", constraint.ondelete), ("ON UPDATE", constraint.onupdate)):
            if value is None or value.upper() == "NO ACTION":
                continue
            if value.upper() not in ("CASCADE", "RESTRICT"):
                refuse(f"{option} {value}", "it has CASCADE and RESTRICT")
            if option == "ON DELETE":
                rule = value.upper()
        elements_ = list(constraint.elements)
        columns = ", ".join(self.preparer.format_column(element.parent) for element in elements_)
        others = ", ".join(self.preparer.format_column(element.column) for element in elements_)
        table = self.preparer.format_table(elements_[0].column.table)
        return f"CONSTRAINT {quoted} FOREIGN KEY({columns}) REFERENCES {table} ({others}) ON DELETE {rule}"

    def visit_add_constraint(self, create: Any, **kw: Any) -> str:
        if isinstance(create.element, schema.UniqueConstraint):
            refuse("way to add a unique constraint to a table that exists")
        return super().visit_add_constraint(create, **kw)

    def visit_drop_constraint(self, drop: Any, **kw: Any) -> str:
        if isinstance(drop.element, schema.UniqueConstraint):
            refuse("way to drop a unique constraint")
        return super().visit_drop_constraint(drop, **kw)

    def visit_create_index(self, create: Any, *args: Any, **kw: Any) -> str:
        if create.element.unique:
            refuse(
                "unique indexes (it takes CREATE UNIQUE INDEX, but lets duplicates in)",
                "use unique=True and nullable=False on the column",
            )
        for expression in create.element.expressions:
            if not isinstance(expression, elements.ColumnClause):
                refuse("index of an expression")
            if self.dialect.type_compiler_instance.process(expression.type) == "TEXT":
                refuse(f"index of a Text column, which {expression} is", "use String(n) with n up to 255")
        return super().visit_create_index(create, *args, **kw)

    def visit_create_table_as(self, element: Any, **kw: Any) -> str:
        refuse("CREATE TABLE AS", "create the table and use insert().from_select()")

    def visit_create_view(self, element: Any, **kw: Any) -> str:
        if element.temporary or element.materialized or element.or_replace or element.if_not_exists:
            refuse("CREATE VIEW with TEMPORARY, MATERIALIZED, OR REPLACE or IF NOT EXISTS")
        return super().visit_create_view(element, **kw)

    def create_table_select_suffixes(self, element: Any, type_: str, **kw: Any) -> str:
        # Without this a view AS SELECT t.a, t.b has columns without usable names.
        return f"({', '.join(self.preparer.format_column(column) for column in element.table.columns)})"

    def visit_create_sequence(self, create: Any, **kw: Any) -> str:
        refuse("sequences")


class FourDTypeCompiler(compiler.GenericTypeCompiler):
    def visit_INTEGER(self, type_: Any, **kw: Any) -> str:
        return "INT32"

    def visit_BIGINT(self, type_: Any, **kw: Any) -> str:
        return "INT64"

    def visit_FLOAT(self, type_: Any, **kw: Any) -> str:
        return "REAL"

    visit_REAL = visit_DOUBLE = visit_DOUBLE_PRECISION = visit_FLOAT
    visit_NUMERIC = visit_DECIMAL = visit_FLOAT  # 4D has nothing exact

    def visit_VARCHAR(self, type_: Any, **kw: Any) -> str:
        # 4D cuts what is longer without a word, and stops at 255.
        return f"VARCHAR({type_.length})" if type_.length and type_.length <= 255 else "TEXT"

    visit_CHAR = visit_NCHAR = visit_NVARCHAR = visit_VARCHAR

    def visit_TEXT(self, type_: Any, **kw: Any) -> str:
        return "TEXT"

    visit_CLOB = visit_NCLOB = visit_TEXT

    def visit_BLOB(self, type_: Any, **kw: Any) -> str:
        return "BLOB"

    visit_BINARY = visit_VARBINARY = visit_BLOB

    def visit_TIMESTAMP(self, type_: Any, **kw: Any) -> str:
        return "TIMESTAMP"

    visit_DATE = visit_DATETIME = visit_TIMESTAMP

    def visit_INTERVAL(self, type_: Any, **kw: Any) -> str:
        return "INTERVAL"

    visit_TIME = visit_INTERVAL

    def visit_BOOLEAN(self, type_: Any, **kw: Any) -> str:
        return "BOOLEAN"

    def visit_uuid(self, type_: Any, **kw: Any) -> str:
        return "UUID"

    def visit_PICTURE(self, type_: Any, **kw: Any) -> str:
        return "PICTURE"

    def visit_OBJECT(self, type_: Any, **kw: Any) -> str:
        refuse("way to create an object field", "add it in the structure editor")


class FourDIdentifierPreparer(compiler.IdentifierPreparer):
    reserved_words = set(RESERVED_WORDS)  # noqa: RUF012

    def __init__(self, dialect: Any) -> None:
        super().__init__(dialect, initial_quote="[", final_quote="]")

    def _escape_identifier(self, value: str) -> str:
        if "]" in value or "." in value:
            raise exc.CompileError(f"4D does not allow ']' or '.' in the name {value!r}")
        return value

    def _unescape_identifier(self, value: str) -> str:
        return value
