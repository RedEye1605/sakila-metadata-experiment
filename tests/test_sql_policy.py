import pytest

from text_to_sql.execution import validate_sql
from text_to_sql.generation import extract_sql

TABLES = frozenset({"film", "rental", "inventory"})


def test_accepts_one_select():
    assert validate_sql("SELECT COUNT(*) FROM film WHERE length > 120", TABLES).accepted


@pytest.mark.parametrize("sql, code", [
    ("DELETE FROM film", "statement_type"),
    ("SELECT 1 FROM film; SELECT 2 FROM film", "statement_count"),
    ("SELECT SLEEP(5) FROM film", "function_not_allowed"),
    ("SELECT * FROM mysql.user", "table_not_allowed"),
    ("SELECT * FROM customer", "table_not_allowed"),
    ("SELECT /*!50000 1 */ FROM film", "executable_comment_or_hint"),
    ("", "empty_output"),
])
def test_rejects_unsafe_sql(sql, code):
    result = validate_sql(sql, TABLES)
    assert not result.accepted and result.code == code


def test_extract_sql_removes_only_one_code_fence():
    assert extract_sql("```sql\nSELECT 1\n```") == "SELECT 1"
    assert extract_sql("  SELECT 1  ") == "SELECT 1"
    assert extract_sql("```sql\nSELECT 1\n```\n```sql\nSELECT 2\n```").startswith("```sql")
