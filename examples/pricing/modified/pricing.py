"""Price calculation (modified: the cache was dropped during a "cleanup").

INTENTIONAL REGRESSION FOR THE DELTAFRAME DEMO: the rule configuration is re-parsed on
every lookup. Prices are unchanged; the parser now runs once per order line.
"""

from rules import RULES_TEXT, parse_rules


def get_rules():
    return parse_rules(RULES_TEXT)


def discount_for(category, qty):
    for min_qty, pct in get_rules().get(category, []):
        if qty >= min_qty:
            return pct
    return 0


def line_total(category, unit_cents, qty):
    pct = discount_for(category, qty)
    return unit_cents * qty * (100 - pct) // 100
