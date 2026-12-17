"""Parse a small discount-rule configuration (example application for DeltaFrame)."""

RULES_TEXT = """
# category   min_qty  discount_pct
books        3        10
books        10       20
games        2        5
games        5        15
garden       1        0
garden       20       25
"""


def parse_rule(line):
    category, min_qty, pct = line.split()
    return category, int(min_qty), int(pct)


def parse_rules(text):
    rules = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        category, min_qty, pct = parse_rule(line)
        rules.setdefault(category, []).append((min_qty, pct))
    for tiers in rules.values():
        tiers.sort(reverse=True)
    return rules
