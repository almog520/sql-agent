"""Build a small, deterministic retail data warehouse (star schema) in DuckDB.

Why synthetic data? The eval test set needs *stable* answers: with a fixed seed every build
produces exactly the same rows, so a gold SQL query always returns the same result.

Why DuckDB? It is free, in-process (a single file, no server) and speaks analytical SQL
(window functions, CTEs, date functions) close to what you write in SQL Server.

Schema (Kimball-style star):

    dim_date ─┐
    dim_customer ─┼── fact_sales ── fact_returns
    dim_product ─┤
    dim_store ────┘
"""

from __future__ import annotations

import csv
import datetime as dt
import os
import random
import tempfile
from pathlib import Path

import duckdb

DEFAULT_DB_PATH = Path(os.environ.get("SQL_AGENT_DB", "data/warehouse.duckdb"))
SEED = 42

DDL = """
CREATE TABLE dim_date (
    date_key     INTEGER PRIMARY KEY,
    full_date    DATE NOT NULL,
    year         INTEGER NOT NULL,
    quarter      INTEGER NOT NULL,
    month        INTEGER NOT NULL,
    month_name   VARCHAR NOT NULL,
    day_of_week  VARCHAR NOT NULL,
    is_weekend   BOOLEAN NOT NULL
);
CREATE TABLE dim_customer (
    customer_key  INTEGER PRIMARY KEY,
    customer_name VARCHAR NOT NULL,
    segment       VARCHAR NOT NULL,
    city          VARCHAR NOT NULL,
    country       VARCHAR NOT NULL,
    signup_date   DATE NOT NULL
);
CREATE TABLE dim_product (
    product_key  INTEGER PRIMARY KEY,
    product_name VARCHAR NOT NULL,
    category     VARCHAR NOT NULL,
    subcategory  VARCHAR NOT NULL,
    list_price   DECIMAL(10, 2) NOT NULL,
    unit_cost    DECIMAL(10, 2) NOT NULL
);
CREATE TABLE dim_store (
    store_key  INTEGER PRIMARY KEY,
    store_name VARCHAR NOT NULL,
    channel    VARCHAR NOT NULL,
    city       VARCHAR NOT NULL,
    country    VARCHAR NOT NULL,
    region     VARCHAR NOT NULL
);
CREATE TABLE fact_sales (
    sales_key    INTEGER PRIMARY KEY,
    date_key     INTEGER NOT NULL REFERENCES dim_date (date_key),
    customer_key INTEGER NOT NULL REFERENCES dim_customer (customer_key),
    product_key  INTEGER NOT NULL REFERENCES dim_product (product_key),
    store_key    INTEGER NOT NULL REFERENCES dim_store (store_key),
    quantity     INTEGER NOT NULL,
    unit_price   DECIMAL(10, 2) NOT NULL,
    discount_pct DECIMAL(4, 2) NOT NULL,
    revenue      DECIMAL(12, 2) NOT NULL,
    cost         DECIMAL(12, 2) NOT NULL
);
CREATE TABLE fact_returns (
    return_key        INTEGER PRIMARY KEY,
    sales_key         INTEGER NOT NULL REFERENCES fact_sales (sales_key),
    return_date_key   INTEGER NOT NULL REFERENCES dim_date (date_key),
    quantity_returned INTEGER NOT NULL,
    refund_amount     DECIMAL(12, 2) NOT NULL,
    reason            VARCHAR NOT NULL
);
CREATE TABLE fact_shipments (
    shipment_key      INTEGER PRIMARY KEY,
    sales_key         INTEGER NOT NULL REFERENCES fact_sales (sales_key),
    ship_date_key     INTEGER NOT NULL REFERENCES dim_date (date_key),
    carrier           VARCHAR NOT NULL,
    units_shipped     INTEGER NOT NULL,
    shipping_cost     DECIMAL(10, 2) NOT NULL
);
CREATE TABLE stg_customer_feedback (
    feedback_id       INTEGER PRIMARY KEY,
    customer_key      INTEGER REFERENCES dim_customer (customer_key),
    submitted_date    DATE NOT NULL,
    city_raw          VARCHAR NOT NULL,
    topic             VARCHAR NOT NULL,
    rating            INTEGER
);
"""

# Business descriptions. They are stored as SQL COMMENTs in the database and become part of
# the schema context the LLM reads — good descriptions are the cheapest accuracy boost.
TABLE_COMMENTS = {
    "dim_date": "Calendar dimension, one row per day from 2023-01-01 to 2024-12-31.",
    "dim_customer": "Customers (people and companies) who bought at least once or signed up.",
    "dim_product": "Product catalog with category hierarchy, list price and unit cost.",
    "dim_store": "Sales locations: physical retail stores and online storefronts.",
    "fact_sales": "One row per sale line: one product bought by one customer in one store on "
    "one day. Grain: sale line (there is no separate order id).",
    "fact_returns": "One row per returned sale line. Joins to fact_sales on sales_key.",
    # v2 (messier) tables, used by evals/cases_v2.json
    "fact_shipments": "One row per shipment. A sale line can be split into several shipments "
    "(partial deliveries), so one fact_sales row can match many rows here.",
    "stg_customer_feedback": "Raw customer feedback from a web form, loaded as-is (not cleaned): "
    "free-text fields are typed by customers.",
}
COLUMN_COMMENTS = {
    "dim_date.date_key": "Surrogate key in YYYYMMDD form, e.g. 20240315.",
    "dim_date.is_weekend": "True for Saturday and Sunday.",
    "dim_customer.segment": "Customer segment: Consumer, Small Business or Enterprise.",
    "dim_customer.signup_date": "Date the customer created their account.",
    "dim_product.list_price": "Catalog price per unit before discounts (USD).",
    "dim_product.unit_cost": "What one unit costs the company (USD).",
    "dim_store.channel": "Online or Retail.",
    "dim_store.region": "Sales region: EMEA or Americas.",
    "fact_sales.unit_price": "Price per unit actually charged before discount (USD).",
    "fact_sales.discount_pct": "Discount as a fraction, 0.10 = 10% off.",
    "fact_sales.revenue": "Net revenue of the line: quantity * unit_price * (1 - discount_pct).",
    "fact_sales.cost": "Cost of goods of the line: quantity * dim_product.unit_cost.",
    "fact_returns.refund_amount": "Money refunded to the customer (USD).",
    "fact_returns.reason": "Why it was returned: Damaged, Wrong item, Not as described, "
    "Changed mind.",
    "fact_shipments.units_shipped": "Units in this shipment; the shipments of a sale line add up "
    "to fact_sales.quantity.",
    "fact_shipments.shipping_cost": "What the carrier charged us for this shipment (USD).",
    "stg_customer_feedback.customer_key": "NULL when the feedback was sent without logging in.",
    "stg_customer_feedback.city_raw": "City as typed by the customer.",
    "stg_customer_feedback.topic": "Topic picked or typed by the customer.",
    "stg_customer_feedback.rating": "1 (bad) to 5 (great); NULL when the customer skipped it.",
}

COUNTRIES = {
    "Israel": ["Tel Aviv", "Jerusalem", "Haifa"],
    "USA": ["New York", "Austin", "Seattle"],
    "Germany": ["Berlin", "Munich"],
    "UK": ["London", "Manchester"],
    "France": ["Paris", "Lyon"],
}
REGION = {"Israel": "EMEA", "Germany": "EMEA", "UK": "EMEA", "France": "EMEA", "USA": "Americas"}

CATALOG = {
    "Electronics": {
        "Laptops": (900, 1800),
        "Phones": (400, 1100),
        "Headphones": (60, 350),
        "Monitors": (180, 600),
    },
    "Home": {"Furniture": (120, 900), "Kitchen": (25, 300), "Lighting": (20, 180)},
    "Sports": {"Bikes": (300, 1500), "Fitness": (20, 250), "Outdoor": (30, 400)},
    "Books": {"Fiction": (10, 30), "Technical": (30, 80)},
}
PRODUCT_NOUN = {
    "Laptops": "Laptop",
    "Phones": "Phone",
    "Headphones": "Headphones",
    "Monitors": "Monitor",
    "Furniture": "Chair",
    "Kitchen": "Pan",
    "Lighting": "Lamp",
    "Bikes": "Bike",
    "Fitness": "Dumbbell",
    "Outdoor": "Tent",
    "Fiction": "Novel",
    "Technical": "Tech Book",
}
SEGMENTS = [("Consumer", 0.7), ("Small Business", 0.2), ("Enterprise", 0.1)]
RETURN_REASONS = ["Damaged", "Wrong item", "Not as described", "Changed mind"]
FIRST_NAMES = [
    "Noa",
    "Ari",
    "Maya",
    "Dan",
    "Lea",
    "Tom",
    "Yael",
    "Omer",
    "Sara",
    "Ben",
    "Emma",
    "Lucas",
    "Mia",
    "Noah",
    "Anna",
    "Leon",
    "Chloe",
    "Hugo",
    "Amit",
    "Roni",
]
LAST_NAMES = [
    "Cohen",
    "Levi",
    "Smith",
    "Muller",
    "Martin",
    "Brown",
    "Mizrahi",
    "Weber",
    "Dubois",
    "Taylor",
    "Peretz",
    "Schmidt",
    "Bernard",
    "Wilson",
    "Katz",
    "Fischer",
]

START = dt.date(2023, 1, 1)
END = dt.date(2024, 12, 31)


class _Rng:
    """Tiny wrapper over random.Random that only uses .random().

    random.choice/randint internals have changed between Python versions; using only
    .random() keeps the generated data identical on every Python version (stable evals).
    """

    def __init__(self, seed: int) -> None:
        self._r = random.Random(seed)

    def random(self) -> float:
        return self._r.random()

    def int(self, lo: int, hi: int) -> int:  # inclusive
        return lo + int(self._r.random() * (hi - lo + 1))

    def pick(self, items: list):
        return items[int(self._r.random() * len(items))]

    def weighted(self, pairs: list[tuple[object, float]]):
        x, acc = self._r.random() * sum(w for _, w in pairs), 0.0
        for item, w in pairs:
            acc += w
            if x < acc:
                return item
        return pairs[-1][0]


def _money(x: float) -> float:
    return round(x + 1e-9, 2)


def _dates() -> list[tuple]:
    rows, d = [], START
    while d <= END:
        rows.append(
            (
                int(d.strftime("%Y%m%d")),
                d,
                d.year,
                (d.month - 1) // 3 + 1,
                d.month,
                d.strftime("%B"),
                d.strftime("%A"),
                d.weekday() >= 5,
            )
        )
        d += dt.timedelta(days=1)
    return rows


def generate(seed: int = SEED) -> dict[str, list[tuple]]:
    """Generate all table rows in memory. Pure function of the seed."""
    rng = _Rng(seed)
    dates = _dates()

    customers = []
    for key in range(1, 501):
        country = rng.weighted(
            [("USA", 0.35), ("Israel", 0.25), ("Germany", 0.15), ("UK", 0.15), ("France", 0.10)]
        )
        signup = START - dt.timedelta(days=365) + dt.timedelta(days=rng.int(0, 2 * 365 + 300))
        customers.append(
            (
                key,
                f"{rng.pick(FIRST_NAMES)} {rng.pick(LAST_NAMES)}",
                rng.weighted(SEGMENTS),
                rng.pick(COUNTRIES[country]),
                country,
                min(signup, END),
            )
        )

    products, key = [], 1
    for category, subs in CATALOG.items():
        for sub, (lo, hi) in subs.items():
            for i in range(1, 6):
                price = _money(rng.int(lo, hi) - 0.01)
                cost = _money(price * (0.45 + rng.random() * 0.3))
                products.append((key, f"{PRODUCT_NOUN[sub]} {i:02d}", category, sub, price, cost))
                key += 1

    stores, key = [], 1
    for country, cities in COUNTRIES.items():
        for city in cities[:2]:
            stores.append((key, f"{city} Store", "Retail", city, country, REGION[country]))
            key += 1
        stores.append((key, f"{country} Online", "Online", cities[0], country, REGION[country]))
        key += 1

    sales, returns = [], []
    return_key = 1
    for sales_key in range(1, 20001):
        # Seasonality: Q4 busier; 2024 ~25% more volume than 2023.
        while True:
            date_row = dates[rng.int(0, len(dates) - 1)]
            weight = (1.6 if date_row[3] == 4 else 1.0) * (1.25 if date_row[2] == 2024 else 1.0)
            if rng.random() < weight / 2.0:
                break
        customer = customers[rng.int(0, len(customers) - 1)]
        # Customers mostly buy in their own country.
        local = [s for s in stores if s[4] == customer[4]]
        store = rng.pick(local) if rng.random() < 0.9 else rng.pick(stores)
        product = products[rng.int(0, len(products) - 1)]
        qty = 1 if product[2] in ("Electronics",) and rng.random() < 0.8 else rng.int(1, 4)
        if customer[2] == "Enterprise":
            qty *= rng.int(2, 5)
        discount = rng.weighted([(0.0, 0.6), (0.05, 0.15), (0.10, 0.15), (0.20, 0.10)])
        unit_price = product[4]
        revenue = _money(qty * unit_price * (1 - discount))
        cost = _money(qty * product[5])
        sales.append(
            (
                sales_key,
                date_row[0],
                customer[0],
                product[0],
                store[0],
                qty,
                unit_price,
                discount,
                revenue,
                cost,
            )
        )

        if rng.random() < 0.04:
            sale_date = date_row[1]
            ret_date = min(sale_date + dt.timedelta(days=rng.int(1, 30)), END)
            qty_ret = rng.int(1, qty)
            refund = _money(qty_ret * unit_price * (1 - discount))
            returns.append(
                (
                    return_key,
                    sales_key,
                    int(ret_date.strftime("%Y%m%d")),
                    qty_ret,
                    refund,
                    rng.pick(RETURN_REASONS),
                )
            )
            return_key += 1

    data = {
        "dim_date": dates,
        "dim_customer": customers,
        "dim_product": products,
        "dim_store": stores,
        "fact_sales": sales,
        "fact_returns": returns,
    }
    # The v2 tables use their own random stream, so adding them left every v1 row unchanged.
    data.update(_generate_v2(_Rng(seed + 1000), data))
    return data


CARRIERS = {"DHL": 14.0, "UPS": 12.5, "FedEx": 13.0, "Israel Post": 6.5}  # base cost per shipment
TOPICS = ["Delivery", "Product quality", "Price", "Support", "Website", "Returns"]


def _messy(text: str, rng: _Rng) -> str:
    """How people type: mostly fine, sometimes lowercase, CAPS with a stray space, or hyphens."""
    x = rng.random()
    if x < 0.6:
        return text
    if x < 0.75:
        return text.lower()
    if x < 0.9:
        return text.upper() + " "
    return text.replace(" ", "-") if " " in text else text.lower()


def _generate_v2(rng: _Rng, data: dict[str, list[tuple]]) -> dict[str, list[tuple]]:
    date_by_key = {d[0]: d[1] for d in data["dim_date"]}
    shipments, key = [], 1
    for sale in data["fact_sales"]:
        sales_key, date_key, qty = sale[0], sale[1], sale[5]
        parts = 1 if qty == 1 or rng.random() < 0.7 else min(qty, rng.int(2, 3))
        remaining = qty
        for i in range(parts):
            units = remaining if i == parts - 1 else rng.int(1, remaining - (parts - 1 - i))
            remaining -= units
            carrier = rng.pick(list(CARRIERS))
            ship_date = min(date_by_key[date_key] + dt.timedelta(days=rng.int(0, 5)), END)
            cost = _money(CARRIERS[carrier] + units * (1.5 + rng.random()))
            shipments.append(
                (key, sales_key, int(ship_date.strftime("%Y%m%d")), carrier, units, cost)
            )
            key += 1

    feedback = []
    customers = data["dim_customer"]
    all_cities = [c for cities in COUNTRIES.values() for c in cities]
    for fid in range(1, 1501):
        customer = customers[rng.int(0, len(customers) - 1)]
        linked = rng.random() >= 0.08
        city = customer[3] if linked else rng.pick(all_cities)
        day = START + dt.timedelta(days=rng.int(0, (END - START).days))
        # Unhappy topics get lower ratings, so averages differ by topic.
        topic = rng.pick(TOPICS)
        base = {"Delivery": 2.6, "Returns": 2.9, "Price": 3.2}.get(topic, 3.8)
        rating = max(1, min(5, round(base + (rng.random() - 0.5) * 3)))
        feedback.append(
            (
                fid,
                customer[0] if linked else None,
                day,
                _messy(city, rng),
                _messy(topic, rng),
                None if rng.random() < 0.15 else rating,
            )
        )
    return {"fact_shipments": shipments, "stg_customer_feedback": feedback}


def build(db_path: Path | str = DEFAULT_DB_PATH, seed: int = SEED) -> Path:
    """(Re)create the warehouse file. Returns its path."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    for p in (db_path, Path(f"{db_path}.wal")):
        p.unlink(missing_ok=True)

    data = generate(seed)
    con = duckdb.connect(str(db_path))
    try:
        con.execute(DDL)
        # Bulk load through CSV files: ~100x faster than row-by-row INSERTs (like BULK INSERT).
        with tempfile.TemporaryDirectory() as tmp:
            for table, rows in data.items():
                path = Path(tmp) / f"{table}.csv"
                with path.open("w", newline="") as f:
                    csv.writer(f).writerows(rows)
                con.execute(f"COPY {table} FROM '{path}' (HEADER false)")
        for table, comment in TABLE_COMMENTS.items():
            con.execute(f"COMMENT ON TABLE {table} IS '{_q(comment)}'")
        for column, comment in COLUMN_COMMENTS.items():
            con.execute(f"COMMENT ON COLUMN {column} IS '{_q(comment)}'")
        con.execute("CHECKPOINT")
    finally:
        con.close()
    return db_path


def _q(s: str) -> str:
    return s.replace("'", "''")


def connect_read_only(db_path: Path | str = DEFAULT_DB_PATH) -> duckdb.DuckDBPyConnection:
    """Open the warehouse the way the agent must: read-only, no file/network access.

    This is the *database-level* safety layer. Even if a write slipped past the SQL validator,
    DuckDB itself would refuse it; with external access off, functions like read_csv('/etc/...')
    or httpfs URLs fail too.
    """
    db_path = Path(db_path)
    if not db_path.exists():
        raise FileNotFoundError(f"{db_path} not found. Run: sql-agent build-warehouse")
    return duckdb.connect(str(db_path), read_only=True, config={"enable_external_access": False})
