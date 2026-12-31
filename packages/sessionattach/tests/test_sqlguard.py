from sessionattach.models import SessionAttachError
from sessionattach.sqlguard import ensure_readonly_sql


def test_allows_select_and_explain() -> None:
    assert ensure_readonly_sql("SELECT id FROM users;") == "SELECT id FROM users"
    assert ensure_readonly_sql("EXPLAIN SELECT 1") == "EXPLAIN SELECT 1"
    assert ensure_readonly_sql("WITH x AS (SELECT 1 AS n) SELECT n FROM x")


def test_rejects_writes_and_multi_statements() -> None:
    for sql in (
        "DELETE FROM users",
        "INSERT INTO users VALUES (1)",
        "SELECT 1; DROP TABLE users",
        "COPY users TO STDOUT",
        "WITH x AS (DELETE FROM users RETURNING *) SELECT * FROM x",
    ):
        try:
            ensure_readonly_sql(sql)
        except SessionAttachError:
            continue
        raise AssertionError(f"expected rejection for {sql}")
