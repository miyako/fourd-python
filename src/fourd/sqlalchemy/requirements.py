"""What SQLAlchemy's own test suite may expect of 4D.

Only for the suite: see ``suite/README.md``. Each line under ``_WITHOUT``
switches tests off, and says which limit of 4D is the reason.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.testing import exclusions
from sqlalchemy.testing.requirements import SuiteRequirements

_WITHOUT = {
    # SELECT
    "subqueries": "no subquery in FROM or among the columns",
    "parens_in_union_contained_select_w_limit_offset": "no UNION",
    "parens_in_union_contained_select_wo_limit_offset": "no UNION",
    "order_by_col_from_union": "no UNION",
    "sql_expression_limit_offset": "LIMIT and OFFSET take a number or a parameter, no expression",
    "standalone_null_binds_whereclause": "no NULL as a value: neither SELECT NULL nor ? = NULL",
    "group_by_complex_expression": "GROUP BY takes columns and positions, no expression",
    "nested_aggregates": "no subquery to nest them in",
    "duplicate_names_in_cursor_description": "a join of a table with itself needs aliases for its columns",
    # DDL
    "temporary_tables": "no CREATE TEMPORARY TABLE",
    "temp_table_reflection": "no CREATE TEMPORARY TABLE",
    "on_update_cascade": "ON UPDATE has to be the same rule as ON DELETE",
    "recursive_fk_cascade": "a cascade that comes back to the same table is refused",
    "implicitly_named_constraints": "a foreign key needs a name, so the dialect makes one up",
    "indexes_with_ascdesc": "CREATE INDEX takes no ASC or DESC",
    "reflect_indexes_with_ascdesc": "CREATE INDEX takes no ASC or DESC",
    "unique_constraint_reflection": "UNIQUE takes no name, and one column that is NOT NULL",
    "symbol_names_w_double_quote": "no quotes in a name",
    "unusual_column_name_characters": "a name cannot contain . or ]",
    # Values
    "datetime_microseconds": "times are stored in milliseconds",
    "time_microseconds": "times are stored in milliseconds",
    "precision_numerics_general": "every number with decimals is a double",
    "precision_numerics_enotation_large": "every number with decimals is a double",
    "implicit_decimal_binds": "a Decimal is sent as a double, so it is a float when it comes back",
    "numeric_received_as_decimal_untyped": "every number with decimals is a double",
    "empty_strings_text": "an empty string in a text field is stored as NULL",
    "binary_comparisons": "a BLOB cannot be compared",
    # Others
    "autoincrement_insert": "the key that 4D generated cannot be read back",
    "implements_get_lastrowid": "the key that 4D generated cannot be read back",
}
_WITH = (
    "autocommit",
    "boolean_col_expressions",
    "date_historic",
    "datetime_interval",
    "datetime_literals",
    "foreign_key_constraint_name_reflection",
    "foreign_key_constraint_option_reflection_ondelete",
    "infinity_floats",
    "isolation_level",
    "reflects_pk_names",
    "unicode_ddl",
    "uuid_data_type",
    "views",
)


class Requirements(SuiteRequirements):
    def get_isolation_levels(self, config: Any) -> Any:
        return {"default": "READ COMMITTED", "supported": ["READ COMMITTED", "AUTOCOMMIT"]}


for _name, _reason in _WITHOUT.items():
    setattr(
        Requirements,
        _name,
        property(lambda self, reason=_reason: exclusions.skip_if(lambda: True, reason)),
    )
for _name in _WITH:
    setattr(Requirements, _name, property(lambda self: exclusions.open()))
