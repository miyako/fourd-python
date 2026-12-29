"""Tests that no requirement of the suite switches off, and the limit of 4D that stops each."""

RECORDS_OF_A_TRANSACTION = (
    "error 1220 after a transaction adds two rows, deletes them and adds one (a fault of 4D 21.2)"
)
# By the start of "Class.test[parameters]"
EXCLUDED = {
    "BizarroCharacterTest": "a name starts with a letter or _ and has no . or ] in it",
    "CompoundSelectTest": "no UNION",
    "DeprecatedCompoundSelectTest": "no UNION",
    "ExpandingBoundInTest.test_null_in_empty_set_is_false_direct": "no NULL IN (...)",
    "ExpandingBoundInTest.test_null_in_empty_set_is_false_bindparam": "no NULL IN (...)",
    "IdentityAutoincrementTest": "no identity columns; AUTO_INCREMENT is another thing",
    "IntervalTest.test_arithmetic": "no arithmetic with times",
    "PrecisionIntervalTest.test_arithmetic": "no arithmetic with times",
    "NumericTest.test_float_as": RECORDS_OF_A_TRANSACTION,
    "NumericTest.test_float_custom_scale": RECORDS_OF_A_TRANSACTION,
    "NumericTest.test_numeric_as": RECORDS_OF_A_TRANSACTION,
    "TableViaSelectTest.test_view_dependencies_with_metadata": (
        "a table cannot be dropped in the transaction that added rows to it"
    ),
    "JoinTest.test_outer_join_false": "an outer join needs a.x = b.y in ON, or it is an inner join",
    "RowFetchTest.test_row_w_scalar_select": "no subquery among the columns",
    "TableViaSelectTest.test_compound_select_smoke": "no UNION",
    "TableViaSelectTest.test_without_metadata[plain": "no CREATE TABLE AS",
    "TrueDivTest.test_truediv_divisor[numeric_tiny_divisor": (
        "reals are compared with a tolerance, so NULLIF finds it equal to 0"
    ),
    "NameDenormalizeTest": "a column that is named in the SELECT comes back in upper case",
    "FetchLimitOffsetTest.test_limit_render_multiple_times": "no subquery in FROM",
    "IsolationLevelTest.test_dialect_user_setting_is_restored": "READ COMMITTED is the only isolation level",
    "ComponentReflectionTestExtra.test_numeric_reflection": "every number with decimals is a double",
    "ComponentReflectionTestExtra.test_string_length_reflection[CHAR": "no CHAR, so it is a VARCHAR",
    "ComponentReflectionTest.test_get_foreign_keys[": "expects a foreign key without a name",
    "ComponentReflectionTest.test_get_foreign_keys_quoted_name[fk.with.dots]": "no . in a name",
    "ComponentReflectionTest.test_get_indexes_quoted_name[ix.with.dots]": "no . in a name",
    "ComponentReflectionTest.test_get_pk_constraint_quoted_name[pk.with.dots]": "no . in a name",
    "ComponentReflectionTest.test_get_indexes[": "no unique index",
    "ComponentReflectionTest.test_get_multi_indexes[": "no unique index",
    "ComponentReflectionTest.test_get_view_definition": "no way to read the definition of a view",
}
