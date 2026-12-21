from sql_agent import schema


def test_schema_text_has_tables_keys_comments_and_values(con):
    text = schema.schema_text(con)
    for table in (
        "fact_sales",
        "fact_returns",
        "dim_date",
        "dim_customer",
        "dim_product",
        "dim_store",
    ):
        assert f"TABLE {table}" in text
    assert "customer_key INTEGER -> dim_customer.customer_key" in text  # join path
    assert "Net revenue" in text  # business meaning from COMMENTs
    assert "values: 'France', 'Germany', 'Israel', 'UK', 'USA'" in text  # real values


def test_describe_unknown_table_returns_none(con):
    assert schema.describe_table(con, "nope") is None
    assert "TABLE dim_store" in schema.describe_table(con, "DIM_STORE")


def test_warehouse_is_deterministic(con):
    """Seed 42 must always give the same data, or the eval gold answers would drift."""
    count, revenue = con.execute("SELECT COUNT(*), SUM(revenue) FROM fact_sales").fetchone()
    assert (count, str(revenue)) == (20000, "17699192.77")


def test_connection_is_read_only(con):
    import duckdb
    import pytest

    with pytest.raises(duckdb.Error):
        con.execute("DELETE FROM fact_sales")
