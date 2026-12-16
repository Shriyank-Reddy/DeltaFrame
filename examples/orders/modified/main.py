"""Entry point: print revenue per region and a checksum of the report."""

import hashlib
import json

from db import create_database
from report import build_report


def format_cents(cents):
    return f"{cents // 100}.{cents % 100:02d}"


def main():
    conn = create_database()
    try:
        report = build_report(conn)
    finally:
        conn.close()
    for region, cents in report.items():
        print(f"{region:<6} {format_cents(cents):>10}")
    digest = hashlib.sha256(json.dumps(report, sort_keys=True).encode()).hexdigest()[:16]
    print(f"report checksum {digest}")


if __name__ == "__main__":
    main()
