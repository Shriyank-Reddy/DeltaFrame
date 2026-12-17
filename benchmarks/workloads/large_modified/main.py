"""Viewer-scale workload: about 100k recorded call segments in a few levels of nesting.

Used to measure how the web viewer handles large real recordings
(see benchmarks/README.md). This is the modified version: one extra lookup per record.
"""

RECORDS = 16_000
TABLE = {i: i * 7 % 101 for i in range(101)}


def parse(i):
    return (i, i % 13, i % 101)


def normalize(value):
    return value % 1_000


def validate(record):
    return record[1] != 12


def transform(record):
    return normalize(record[0] * 3 + record[1])


def lookup(key):
    return TABLE[key]


def process_record(i):
    record = parse(i)
    if not validate(record):
        return 0
    return transform(record) + lookup(record[2]) * 0


def process_batch(start, stop):
    return sum(process_record(i) for i in range(start, stop))


def main():
    total = 0
    for start in range(0, RECORDS, 500):
        total += process_batch(start, min(start + 500, RECORDS))
    print(total)


if __name__ == "__main__":
    main()
