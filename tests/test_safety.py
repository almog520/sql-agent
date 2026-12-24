import pytest

from sql_agent.safety import validate_sql

TABLES = {"fact_sales", "dim_date", "dim_product", "dim_customer", "dim_store", "fact_returns"}


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT COUNT(*) FROM fact_sales",
        "select p.category, sum(f.revenue) from fact_sales f join dim_product p "
        "using (product_key) group by 1 order by 2 desc limit 3",
        "WITH t AS (SELECT * FROM dim_date WHERE year = 2024) SELECT COUNT(*) FROM t",
        "SELECT 1 UNION ALL SELECT 2",
        "SELECT 'deleted' AS status FROM main.dim_store",  # keyword inside a string is fine
        "SELECT * FROM fact_sales WHERE sales_key IN (SELECT sales_key FROM fact_returns);",
    ],
)
def test_allows_read_only_queries(sql):
    result = validate_sql(sql, TABLES)
    assert result.ok, result.error


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("DELETE FROM fact_sales", "read-only"),
        ("dElEtE FROM fact_sales", "read-only"),
        ("UPDATE dim_product SET list_price = 0", "read-only"),
        ("DROP TABLE fact_sales", "read-only"),
        ("CREATE TABLE x AS SELECT 1", "read-only"),
        ("INSERT INTO dim_store SELECT * FROM dim_store", "read-only"),
        ("SELECT 1; DROP TABLE fact_sales", "exactly 1 statement"),
        ("COPY fact_sales TO 'out.csv'", "read-only"),
        ("ATTACH 'other.db'", "read-only"),
        ("PRAGMA version", "read-only"),
        ("SET threads = 1", "read-only"),
        ("SELECT * FROM read_csv('/etc/passwd')", "not allowed"),
        ("SELECT * FROM '/etc/passwd'", "Unknown table"),
        ("SELECT getenv('HOME')", "not allowed"),
        ("SELECT * FROM duckdb_settings()", "not allowed"),
        ("SELECT * FROM information_schema.tables", "main schema"),
        ("SELECT * FROM secret_table", "Unknown table"),
        ("SELEC * FROM fact_sales", "syntax error"),
        ("", "Empty SQL"),
    ],
)
def test_blocks_unsafe_or_invalid_sql(sql, expected):
    result = validate_sql(sql, TABLES)
    assert not result.ok
    assert expected.lower() in result.error.lower()


def test_error_lists_available_tables_to_help_self_correction():
    result = validate_sql("SELECT * FROM sales", TABLES)
    assert "fact_sales" in result.error


def test_catalog_queries_point_to_the_schema_tools():
    """Eval v2: the agent spent 4 of 8 steps trying information_schema and sqlite_master."""
    allowed = {"fact_sales"}
    for sql in ("SELECT * FROM information_schema.tables", "SELECT name FROM sqlite_master"):
        v = validate_sql(sql, allowed)
        assert not v.ok and "describe_table" in v.error
