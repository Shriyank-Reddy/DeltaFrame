"""Price a deterministic batch of order lines and print the totals per category."""

from pricing import line_total

CATEGORIES = ("books", "games", "garden")


def order_lines(n):
    for i in range(n):
        yield CATEGORIES[i % 3], 199 + (i * 37) % 900, 1 + (i * 7) % 25


def main():
    totals = {}
    for category, unit, qty in order_lines(60):
        totals[category] = totals.get(category, 0) + line_total(category, unit, qty)
    for category in sorted(totals):
        print(f"{category:<7} {totals[category]:>9}")


if __name__ == "__main__":
    main()
