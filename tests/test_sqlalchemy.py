"""The dialect: what it writes, and what comes back from 4D."""

from __future__ import annotations

import datetime
import decimal
import importlib.util
import uuid
from collections.abc import Iterator

import pytest

sa = pytest.importorskip("sqlalchemy")
from conftest import LIVE_HOST, PASSWORD, USER  # noqa: E402
from sqlalchemy import orm  # noqa: E402

import fourd  # noqa: E402
from fourd import sqlalchemy as fourd_sa  # noqa: E402

metadata = sa.MetaData()
people = sa.Table(
    "SaPeople",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
    sa.Column("Name", sa.String(40), nullable=False),
    sa.Column("active", sa.Boolean),
    sa.Column("born", sa.Date),
    sa.Column("seen", sa.DateTime),
    sa.Column("alarm", sa.Time),
    sa.Column("worked", sa.Interval),
    sa.Column("token", sa.Uuid),
    sa.Column("order", sa.Float),
    sa.Column("price", sa.Numeric(10, 2)),
    sa.Column("photo", sa.LargeBinary),
)
visits = sa.Table(
    "SaVisits",
    metadata,
    sa.Column("id", sa.Integer, primary_key=True),
    sa.Column("person", sa.ForeignKey("SaPeople.id"), nullable=False, index=True),
    sa.Column("place", sa.String(40)),
)
ADA = {
    "id": 1,
    "Name": "Ada",
    "active": True,
    "born": datetime.date(1815, 12, 10),
    "seen": datetime.datetime(2024, 5, 6),
    "alarm": datetime.time(8, 30, 0, 250000),
    "worked": datetime.timedelta(days=1, hours=6),
    "token": uuid.UUID(int=5),
    "order": 1.5,
    "price": decimal.Decimal("12.34"),
    "photo": b"\0\1\2",
}
BOB = {**dict.fromkeys(ADA), "id": 2, "Name": "Bob"}


@pytest.fixture
def engine(address: tuple[str, int]) -> Iterator[sa.Engine]:
    url = sa.URL.create("fourd", USER, PASSWORD or None, *address, query={"read_timeout": "30"})
    engine = sa.create_engine(url)
    yield engine
    engine.dispose()


@pytest.fixture
def filled(engine: sa.Engine) -> sa.Engine:
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(visits.delete())
        connection.execute(people.delete())
        connection.execute(people.insert(), [ADA, BOB])
        connection.execute(
            visits.insert(), [{"person": 1, "place": "London"}, {"person": 1, "place": "Turin"}]
        )
    return engine


def sql(statement) -> str:
    dialect = fourd_sa.FourDDialect()
    return " ".join(str(statement.compile(dialect=dialect)).split())


# ---- what it writes ----


@pytest.mark.parametrize(
    ("statement", "expected"),
    [
        (sa.select(people.c.order), "SELECT [SaPeople].[order] FROM [SaPeople]"),
        (sa.select(sa.literal(1)), "SELECT ? AS anon_1 FROM _USER_SCHEMAS"),
        (
            sa.select(visits.c.id).where(visits.c.place != "x"),
            "SELECT [SaVisits].id FROM [SaVisits] WHERE [SaVisits].place <> ?",
        ),
        (
            sa.select(people.c.id).where(people.c.active),
            "SELECT [SaPeople].id FROM [SaPeople] WHERE [SaPeople].active = TRUE",
        ),
        (
            sa.select(people.c.id).where(people.c.active.is_not(True)),
            "SELECT [SaPeople].id FROM [SaPeople] "
            "WHERE ([SaPeople].active = FALSE OR [SaPeople].active IS NULL)",
        ),
        (
            sa.select(sa.func.upper(people.c.Name)).order_by(sa.func.upper(people.c.Name).desc()),
            "SELECT UPPER([SaPeople].[Name]) AS upper_1 FROM [SaPeople] ORDER BY 1 DESC",
        ),
        (
            sa.select(people.c.Name + "!" + people.c.Name),
            "SELECT CONCAT(CONCAT([SaPeople].[Name], ?), [SaPeople].[Name]) AS anon_1 FROM [SaPeople]",
        ),
        (sa.select(people.c.id % 2), "SELECT MOD([SaPeople].id, ?) AS anon_1 FROM [SaPeople]"),
    ],
)
def test_statements(statement, expected):
    assert sql(statement).lower() == expected.lower()


@pytest.mark.parametrize(
    "statement",
    [
        sa.select(sa.select(people.c.id).subquery()),
        sa.select(sa.select(people.c.id).cte()),
        sa.union(sa.select(people.c.id), sa.select(visits.c.id)),
        sa.select(sa.select(sa.func.max(visits.c.id)).scalar_subquery()),
        sa.select(sa.func.row_number().over(order_by=people.c.id)),
        sa.select(people.c.id).order_by(sa.func.lower(people.c.Name)),
        sa.select(people.c.id).order_by(people.c.id.nulls_last()),
        sa.select(people.c.id).outerjoin(visits, visits.c.person > people.c.id),
        sa.schema.CreateIndex(sa.Index("i", sa.Table("a", sa.MetaData(), sa.Column("x", sa.Text)).c.x)),
        sa.schema.CreateIndex(sa.Index("i", sa.table("b", sa.column("x", sa.Integer)).c.x, unique=True)),
        sa.schema.CreateTable(sa.Table("a", sa.MetaData(), sa.Column("x", sa.String(9), unique=True))),
        sa.schema.CreateTable(sa.Table("a", sa.MetaData(), sa.Column("x", sa.Integer, server_default="1"))),
        sa.schema.CreateTable(sa.Table("a", sa.MetaData(), sa.Column("x.y", sa.Integer))),
        sa.schema.CreateTable(sa.Table("a", sa.MetaData(), sa.CheckConstraint("x > 1"))),
    ],
)
def test_what_4d_does_not_have(statement):
    with pytest.raises(sa.exc.CompileError, match="4D"):
        sql(statement)


def test_create_table():
    table = sa.Table(
        "a",
        sa.MetaData(),
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("code", sa.String(9), unique=True, nullable=False),
        sa.Column("long", sa.String(256)),
        sa.Column("big", sa.BigInteger),
        sa.Column("price", sa.Numeric(9, 2)),
        sa.Column("day", sa.Date),
        sa.Column("other", sa.ForeignKey("a.id", ondelete="CASCADE")),
    )
    assert sql(sa.schema.CreateTable(table)) == (
        "CREATE TABLE a ( id INT32 NOT NULL AUTO_INCREMENT, code VARCHAR(9) NOT NULL UNIQUE, "
        "long TEXT, big INT64, price REAL, [day] TIMESTAMP, other INT32, PRIMARY KEY (id), "
        "CONSTRAINT fk_a_other FOREIGN KEY(other) REFERENCES a (id) ON DELETE CASCADE )"
    )


def test_long_generated_names_fit():
    table = sa.Table(
        "a" * 25, sa.MetaData(), sa.Column("b" * 25, sa.ForeignKey("c.id")), sa.Column("c", sa.Integer)
    )
    sa.Table("c", table.metadata, sa.Column("id", sa.Integer, primary_key=True))
    name = sql(sa.schema.CreateTable(table)).partition("CONSTRAINT ")[2].split()[0]
    assert len(name) == 31


@pytest.mark.parametrize("url", ["fourd://h/db", "fourd://h/?colour=red", "fourd://h/?read_timeout=soon"])
def test_wrong_urls(url):
    with pytest.raises(sa.exc.ArgumentError):
        sa.create_engine(url).connect()


def test_url_options():
    args, options = fourd_sa.FourDDialect().create_connect_args(
        sa.make_url(
            "fourd://me:se%40cret@h:19813/?sslmode=verify_full&ssl_ca=ca.pem&page_size=9&connect_timeout=2.5"
        )
    )
    assert args == ["h", "me", "se@cret"]
    assert options == {
        "port": 19813,
        "sslmode": "verify_full",
        "ssl_ca": "ca.pem",
        "page_size": 9,
        "connect_timeout": 2.5,
    }


# ---- what comes back ----

# The recordings are made with SQLAlchemy 2.1, and 2.0 words a few statements differently.
same_statements = pytest.mark.skipif(
    not LIVE_HOST and sa.__version__.startswith("2.0."), reason="recorded with SQLAlchemy 2.1"
)


def test_types(filled):
    with filled.connect() as connection:
        rows = connection.execute(people.select().order_by(people.c.id)).mappings().all()
        assert rows == [ADA, BOB]
        assert [type(value) for value in rows[0].values()] == [type(value) for value in ADA.values()]


def test_names(filled):
    with filled.connect() as connection:
        row = connection.execute(
            sa.select(people.c.id, people.c.Name, people.c.order).where(people.c.id == 1)
        ).first()
        assert (row.id, row.Name, row.order) == (1, "Ada", 1.5)
        row = connection.execute(sa.text("SELECT id, Name AS Who, [order] FROM SaPeople ORDER BY id")).first()
        assert row._fields == ("id", "Who", "order")


@same_statements
def test_conditions(filled):
    c = people.c
    with filled.connect() as connection:

        def ids(*where):
            return connection.scalars(sa.select(c.id).where(*where).order_by(c.id)).all()

        assert ids(c.active) == [1]
        assert ids(sa.not_(c.active)) == []
        assert ids(c.active.is_(None)) == [2]
        assert ids(c.id.in_([])) == []
        assert ids(c.id.not_in([])) == [1, 2]
        for column in c:
            if column.name not in ("photo", "id", "Name"):
                assert ids(column.in_([])) == []
                assert ids(column.in_([ADA[column.name]])) == [1], column.name
                literal = sa.literal(ADA[column.name], column.type, literal_execute=True)
                assert ids(column.in_([literal])) == [1], column.name
        assert ids(c.Name.startswith("A")) == [1]
        assert ids(c.Name.ilike("b%")) == [2]
        assert ids(sa.exists().where(visits.c.person == c.id)) == [1]
        assert connection.execute(sa.select(c.id == 1, ~c.active).order_by(c.id)).all() == [
            (True, False),
            (False, None),
        ]


def test_count_is_never_null(filled):
    with filled.connect() as connection:
        assert connection.scalar(sa.select(sa.func.count()).select_from(people).where(people.c.id > 5)) == 0
        assert connection.scalar(sa.select(sa.func.count(people.c.id))) == 2


def test_limit_and_joins(filled):
    statement = (
        sa.select(people.c.Name, visits.c.place)
        .outerjoin(visits, visits.c.person == people.c.id)
        .order_by(people.c.id, visits.c.id)
    )
    with filled.connect() as connection:
        assert connection.execute(statement).all() == [("Ada", "London"), ("Ada", "Turin"), ("Bob", None)]
        assert connection.execute(statement.limit(1).offset(1)).all() == [("Ada", "Turin")]


def test_insert_from_select(filled):
    # A parameter among the columns would crash 4D 21.2, so it has to be written out.
    source = sa.select(people.c.id, people.c.Name + sa.literal("'s place")).where(people.c.id == 1)
    with filled.connect() as connection:
        connection.execute(visits.insert().from_select(["person", "place"], source))
        assert (
            connection.scalar(sa.select(visits.c.place).where(visits.c.place.like("%place"))) == "Ada's place"
        )


def test_errors(filled):
    with filled.connect() as connection:
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(people.insert(), ADA)
        connection.rollback()
        assert connection.scalar(sa.select(sa.func.count()).select_from(people)) == 2


def test_transactions_with_autocommit(filled):
    def orders():
        with filled.connect() as connection:
            return connection.scalars(sa.select(people.c.order).order_by(people.c.id)).all()

    with filled.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        with pytest.raises(sa.exc.DataError):
            connection.execute(people.update().values(order=100 / (people.c.id - 2)))
        assert orders() == [1.5, None]  # all rows or none
        connection.execute(people.update().values(order=2))
        assert orders() == [2, 2]
        connection.execute(sa.text("START TRANSACTION"))
        connection.execute(people.update().values(order=3))
        with pytest.raises(sa.exc.ProgrammingError):
            connection.execute(sa.text("SELECT nothing FROM SaPeople"))
        with pytest.raises(sa.exc.InternalError):
            connection.execute(people.update().values(order=4))
    # Going back to the pool ended it.
    with filled.begin() as connection:
        assert not connection.connection.driver_connection.in_transaction
        connection.execute(people.update().where(people.c.id == 1).values(order=5))
    assert orders() == [5, 2]


def test_isolation_levels(filled):
    with filled.connect() as connection:
        assert connection.get_isolation_level() == "READ COMMITTED"
    with filled.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        assert connection.get_isolation_level() == "AUTOCOMMIT"
        connection.execute(visits.delete())
        connection.rollback()
        assert connection.scalar(sa.select(sa.func.count(visits.c.id))) == 0


def test_reflection(filled):
    inspector = sa.inspect(filled)
    assert inspector.has_table("sapeople")
    assert not inspector.has_table("SaNobody")
    assert "SaPeople" in inspector.get_table_names()
    assert inspector.get_pk_constraint("SaPeople")["constrained_columns"] == ["id"]
    (key,) = inspector.get_foreign_keys("SaVisits")
    assert (key["constrained_columns"], key["referred_table"]) == (["person"], "SaPeople")
    (index,) = inspector.get_indexes("SaVisits")
    assert (index["name"], index["column_names"]) == ("ix_SaVisits_person", ["person"])
    with pytest.raises(sa.exc.NoSuchTableError):
        inspector.get_columns("SaNobody")

    reflected = sa.Table("SaPeople", sa.MetaData(), autoload_with=filled)
    assert reflected.c.keys() == people.c.keys()
    assert isinstance(reflected.c.Name.type, sa.String)
    assert reflected.c.Name.type.length == 40
    assert not reflected.c.Name.nullable
    assert isinstance(reflected.c.token.type, sa.Uuid)
    assert sa.Table("SaVisits", sa.MetaData(), autoload_with=filled).c.id.autoincrement


def test_lost_connection_is_replaced(address):
    engine = sa.create_engine(sa.URL.create("fourd", USER, PASSWORD or None, *address), pool_pre_ping=True)
    with engine.connect() as connection:
        connection.connection.dbapi_connection.interrupt()
        with pytest.raises(sa.exc.OperationalError) as caught:
            connection.execute(sa.text("SELECT 1 FROM _USER_SCHEMAS"))
        assert caught.value.connection_invalidated
    with engine.connect() as connection:
        assert connection.scalar(sa.text("SELECT 1 FROM _USER_SCHEMAS")) == 1
    engine.dispose()


# ---- ORM ----


class Base(orm.DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "SaTeams"
    id: orm.Mapped[uuid.UUID] = orm.mapped_column(primary_key=True)
    name: orm.Mapped[str] = orm.mapped_column(sa.String(40))
    players: orm.Mapped[list[Player]] = orm.relationship(
        back_populates="team", order_by="Player.name", cascade="all, delete-orphan"
    )


class Player(Base):
    __tablename__ = "SaPlayers"
    id: orm.Mapped[uuid.UUID] = orm.mapped_column(primary_key=True)
    name: orm.Mapped[str] = orm.mapped_column(sa.String(40))
    team_id: orm.Mapped[uuid.UUID] = orm.mapped_column(sa.ForeignKey("SaTeams.id"))
    team: orm.Mapped[Team] = orm.relationship(back_populates="players")


@same_statements
def test_orm(engine):
    Base.metadata.create_all(engine)
    with orm.Session(engine) as session:
        session.execute(sa.delete(Player))
        session.execute(sa.delete(Team))
        players = [
            Player(id=uuid.UUID(int=number), name=name) for number, name in enumerate(["Kim", "Ann"], 1)
        ]
        session.add(Team(id=uuid.UUID(int=9), name="Red", players=players))
        session.commit()

        team = session.scalars(sa.select(Team).options(orm.selectinload(Team.players))).one()
        assert [player.name for player in team.players] == ["Ann", "Kim"]
        team.players[0].name = "Bea"
        session.delete(team.players[1])
        session.commit()
        assert session.scalars(sa.select(Player.name)).all() == ["Bea"]
        assert (
            session.scalars(sa.select(Player).options(orm.joinedload(Player.team))).one().team.name == "Red"
        )
        session.delete(session.get(Team, uuid.UUID(int=9)))
        session.commit()
        assert session.scalar(sa.select(sa.func.count()).select_from(Player)) == 0


# ---- pandas ----

# Not importorskip(): that comes after the fixtures, which then miss their conversation.
needs_pandas = pytest.mark.skipif(importlib.util.find_spec("pandas") is None, reason="needs pandas")


@needs_pandas
def test_read_sql(filled):
    import pandas

    for query in (
        people.select().order_by(people.c.id),
        "SELECT * FROM SaPeople ORDER BY id",
        "SELECT id, Name, active, born, seen, worked, [order], price FROM SaPeople ORDER BY id",
    ):
        frame = pandas.read_sql(query, filled)
        kinds = {name: frame[name].dtype.kind for name in ("id", "order", "price", "seen", "worked")}
        assert kinds == {"id": "i", "order": "f", "price": "f", "seen": "M", "worked": "m"}
        assert frame.seen.tolist()[0] == pandas.Timestamp("2024-05-06")
        assert pandas.isna(frame.seen[1])
        assert frame.Name.tolist() == ["Ada", "Bob"]


@needs_pandas
def test_read_sql_of_a_table(filled):
    import pandas

    frame = pandas.read_sql_table("SaVisits", filled, index_col="id")
    assert sorted(frame.place) == ["London", "Turin"]


@needs_pandas
def test_to_sql(engine):
    import pandas

    frame = pandas.DataFrame(
        {
            "n": [1, 2],
            "word": ["a", None],
            "real": [1.5, None],
            "stamp": pandas.to_datetime(["2024-01-01 00:00:00", "2024-02-29 10:00:00"]),
            "flag": [True, False],
        }
    )
    frame.to_sql("SaFrame", engine, index=False, if_exists="replace")
    frame.to_sql("SaFrame", engine, index=False, if_exists="append", method=None)
    back = pandas.read_sql("SELECT * FROM SaFrame ORDER BY n", engine)
    assert len(back) == 4
    pandas.testing.assert_frame_equal(back.iloc[[0, 2]].reset_index(drop=True), frame, check_dtype=False)


def test_driver_is_found():
    assert sa.create_engine("fourd://localhost/").dialect.dbapi is fourd
