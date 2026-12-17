"""Price calculation (baseline: rules parsed once and reused)."""

from rules import RULES_TEXT, parse_rules

_RULES = None


def get_rules():
    global _RULES
    if _RULES is None:
        _RULES = parse_rules(RULES_TEXT)
    return _RULES


def discount_for(category, qty):
    for min_qty, pct in get_rules().get(category, []):
        if qty >= min_qty:
            return pct
    return 0


def line_total(category, unit_cents, qty):
    pct = discount_for(category, qty)
    return unit_cents * qty * (100 - pct) // 100
