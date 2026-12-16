"""Revenue-by-region report (baseline: two queries in total)."""

from db import run_query


def load_orders(conn):
    return run_query(conn, "SELECT id, customer_id, amount_cents FROM orders ORDER BY id")


def load_customers(conn, customer_ids):
    ids = sorted(set(customer_ids))
    placeholders = ",".join("?" for _ in ids)
    rows = run_query(
        conn, f"SELECT id, name, region FROM customers WHERE id IN ({placeholders})", ids
    )
    return {cid: (name, region) for cid, name, region in rows}


def build_report(conn):
    orders = load_orders(conn)
    customers = load_customers(conn, [o[1] for o in orders])
    totals = {}
    for _order_id, customer_id, amount in orders:
        _name, region = customers[customer_id]
        totals[region] = totals.get(region, 0) + amount
    return dict(sorted(totals.items()))
