"""Aggregate stock levels from CSV-like rows."""

from parsing import parse_quantity


def load_records(lines):
    records = []
    skipped = 0
    for line in lines:
        sku, raw_qty = line.split(",", 1)
        try:
            qty = parse_quantity(raw_qty)
        except ValueError:
            qty = None
        if qty is None:
            skipped += 1
            continue
        records.append((sku, qty))
    return records, skipped


def totals_by_prefix(records):
    totals = {}
    for sku, qty in records:
        prefix = sku.split("-", 1)[0]
        totals[prefix] = totals.get(prefix, 0) + qty
    return dict(sorted(totals.items()))
