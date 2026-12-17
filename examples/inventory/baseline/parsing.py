"""Parse quantities from a stock export (baseline: validates before converting)."""


def parse_quantity(raw):
    text = raw.strip()
    if not text.isdigit():
        return None
    return int(text)
