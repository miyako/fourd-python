"""Runs SQLAlchemy's own test suite against 4D. See README.md."""

import pytest
from excluded import EXCLUDED
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.schema import CheckConstraint, CreateIndex, UniqueConstraint
from sqlalchemy.testing.plugin.pytestplugin import *  # noqa: F403
from sqlalchemy.testing.plugin.pytestplugin import pytest_collection_modifyitems as _modify

from fourd.sqlalchemy import FourDDialect

pytest.register_assert_rewrite("sqlalchemy.testing.assertions")


_relations = FourDDialect._relations
_hidden: set[str] = set()


def _without_ours(self, connection, **kw):
    # The suite expects an empty database, so hide what was there before it.
    relations = _relations(self, connection, **kw)
    if not _hidden:
        _hidden.update({"types"}, relations)
    return {key: value for key, value in relations.items() if key not in _hidden}


FourDDialect._relations = _without_ours

# The dialect refuses constraints that 4D does not have or does not enforce.
# The tables of the reflection tests have some that the tests left over do not
# look at, so here they are left out instead.


@compiles(CheckConstraint, "fourd")
@compiles(UniqueConstraint, "fourd")
def _no_constraint(element, compiler, **kw):
    return None


@compiles(CreateIndex, "fourd")
def _plain_index(element, compiler, **kw):
    unique, element.element.unique = element.element.unique, False
    try:
        return compiler.visit_create_index(element, **kw)
    finally:
        element.element.unique = unique


def pytest_collection_modifyitems(session, config, items):
    _modify(session, config, items)
    for item in items:
        name = f"{item.cls.__name__.partition('_fourd')[0]}.{item.name}"
        for start, reason in EXCLUDED.items():
            if name.startswith(start):
                item.add_marker(pytest.mark.skip(reason=reason))
