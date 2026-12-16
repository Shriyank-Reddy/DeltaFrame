"""Revenue-by-region report (modified: looks up each order's customer individually).

INTENTIONAL REGRESSION FOR THE DELTAFRAME DEMO: this is the classic "N+1 query" pattern.
The report output is identical to the baseline; only the runtime behavior differs.
"""

from db import run_query


def load_orders(conn):
    return run_query(conn, "SELECT id, customer_id, amount_cents FROM orders ORDER BY id")


def load_customer(conn, customer_id):
    rows = run_query(conn, "SELECT name, region FROM customers WHERE id = ?", (customer_id,))
    return rows[0]


def build_report(conn):
    orders = load_orders(conn)
    totals = {}
    for _order_id, customer_id, amount in orders:
        _name, region = load_customer(conn, customer_id)
        totals[region] = totals.get(region, 0) + amount
    return dict(sorted(totals.items()))
