import pytest

from sql_agent import warehouse


@pytest.fixture(scope="session")
def db_path(tmp_path_factory):
    """Build the deterministic warehouse once per test session."""
    return warehouse.build(tmp_path_factory.mktemp("wh") / "warehouse.duckdb")


@pytest.fixture
def con(db_path):
    c = warehouse.connect_read_only(db_path)
    yield c
    c.close()
