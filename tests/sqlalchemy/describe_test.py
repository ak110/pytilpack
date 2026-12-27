import pytest
import sqlalchemy.orm

import pytilpack.sqlalchemy
from tests.sqlalchemy import async_test, flask_test, sync_test

_EXPECTED = """\
Table: test
+-----------+-------------+--------+-------+-----------+----------------+------------+
| Field     | Type        | Null   | Key   | Default   | Extra          | Comment    |
+===========+=============+========+=======+===========+================+============+
| id        | INTEGER     | NO     | PRI   | NULL      | auto_increment |            |
+-----------+-------------+--------+-------+-----------+----------------+------------+
| unique_id | VARCHAR(43) | YES    | UNI   | NULL      |                | ユニークID |
+-----------+-------------+--------+-------+-----------+----------------+------------+

Table: test2
+-----------+--------------+--------+-------+------------+----------------+--------------+
| Field     | Type         | Null   | Key   | Default    | Extra          | Comment      |
+===========+==============+========+=======+============+================+==============+
| id        | INTEGER      | NO     | PRI   | NULL       | auto_increment |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| name      | VARCHAR(250) | NO     | UNI   | NULL       |                | 名前         |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| pass_hash | VARCHAR(100) | YES    |       | NULL       |                | パスハッシュ |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| enabled   | BOOLEAN      | NO     |       | True       |                | 有効フラグ   |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| is_admin  | BOOLEAN      | NO     |       | False      |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| value1    | INTEGER      | YES    |       | 0          |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| value2    | INTEGER      | NO     |       | 512        |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| value0    | FLOAT        | NO     |       | 1.0        |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| value4    | DATETIME     | NO     |       | NULL       |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
| value5    | TEXT         | NO     |       | (function) |                |              |
+-----------+--------------+--------+-------+------------+----------------+--------------+
"""


@pytest.mark.parametrize(
    ("base", "synchronous"),
    [(sync_test.Base, True), (async_test.Base, False), (flask_test.Base, False)],
    ids=["sync", "async", "flask"],
)
def test_describe(base: type[sqlalchemy.orm.DeclarativeBase], synchronous: bool) -> None:
    expected = _EXPECTED
    if synchronous:
        first = _EXPECTED.split("\n\n", 1)[0]
        expected = (
            _EXPECTED.replace("Table: test\n", "Table: test1\n")
            + "\n"
            + first.replace("Table: test\n", "Table: test3\n")
            + "\n"
        )
    assert pytilpack.sqlalchemy.describe(base) == expected


def test_describe_autoincrement() -> None:
    class Base(sqlalchemy.orm.DeclarativeBase):
        pass

    class Code(Base):
        __tablename__ = "code"
        code = sqlalchemy.Column(sqlalchemy.String(12), primary_key=True)

    class Pair(Base):
        __tablename__ = "pair"
        left_id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True)
        right_id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True)

    class Item(Base):
        __tablename__ = "item"
        group_id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True)
        item_id = sqlalchemy.Column(sqlalchemy.Integer, primary_key=True, autoincrement=True)

    description = pytilpack.sqlalchemy.describe(Base)
    for model in (Code, Pair, Item):
        assert pytilpack.sqlalchemy.describe_table(Base.metadata.tables[model.__tablename__], model) in description
    rows = [line.split("|") for line in description.splitlines() if line.startswith("|")]
    assert {row[1].strip(): row[6].strip() for row in rows if row[1].strip() != "Field"} == {
        "code": "",
        "left_id": "",
        "right_id": "",
        "group_id": "",
        "item_id": "auto_increment",
    }
