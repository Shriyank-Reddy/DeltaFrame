"""Summarise a deterministic stock export, skipping malformed quantities."""

from stock import load_records, totals_by_prefix


def export_lines():
    lines = []
    for i in range(40):
        prefix = ("BOLT", "NUT", "WASHER")[i % 3]
        qty = str((i * 13) % 50) if i % 7 else "n/a"  # every 7th row is malformed
        lines.append(f"{prefix}-{i:03d},{qty}")
    return lines


def main():
    records, skipped = load_records(export_lines())
    for prefix, qty in totals_by_prefix(records).items():
        print(f"{prefix:<7} {qty:>5}")
    print(f"skipped {skipped} malformed rows")


if __name__ == "__main__":
    main()
