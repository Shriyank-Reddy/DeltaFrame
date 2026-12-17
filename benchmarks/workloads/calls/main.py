"""Call-heavy CPU workload used to measure recorder overhead (worst case: tiny functions)."""


def fib(n):
    return n if n < 2 else fib(n - 1) + fib(n - 2)


def checksum(values):
    total = 0
    for v in values:
        total = (total * 31 + v) % 1_000_003
    return total


def main():
    values = [fib(n) for n in range(18)]
    print(checksum(values))


if __name__ == "__main__":
    main()
