"""Tiny data layer over a real in-memory SQLite database.

Example application for DeltaFrame. The data is generated deterministically so every run
produces the same rows and the same report.
"""

import random
import sqlite3

N_CUSTOMERS = 25
N_ORDERS = 80
REGIONS = ("north", "south", "east", "west")


def create_database():
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE customers (id INTEGER PRIMARY KEY, name TEXT NOT NULL, region TEXT NOT NULL);
        CREATE TABLE orders (
            id INTEGER PRIMARY KEY,
            customer_id INTEGER NOT NULL REFERENCES customers(id),
            amount_cents INTEGER NOT NULL
        );
        """
    )
    seed(conn)
    return conn


def seed(conn):
    rng = random.Random(1234)
    customers = [
        (i, f"customer-{i:03d}", REGIONS[i % len(REGIONS)]) for i in range(1, N_CUSTOMERS + 1)
    ]
    orders = [
        (i, rng.randint(1, N_CUSTOMERS), rng.randint(500, 50_000)) for i in range(1, N_ORDERS + 1)
    ]
    conn.executemany("INSERT INTO customers VALUES (?, ?, ?)", customers)
    conn.executemany("INSERT INTO orders VALUES (?, ?, ?)", orders)
    conn.commit()


def run_query(conn, sql, params=()):
    """Single choke point for every SQL statement the report issues."""
    return conn.execute(sql, params).fetchall()
