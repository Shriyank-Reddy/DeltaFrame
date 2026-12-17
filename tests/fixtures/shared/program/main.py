"""Tiny fixture program for the shared valid/invalid trace fixtures."""


def leaf(n):
    return n * 2


def gen():
    yield 1
    yield 2


def work():
    total = sum(leaf(i) for i in range(3))
    total += sum(gen())
    try:  # noqa: SIM105 - the fixture needs a caught exception inside work()
        int("x")
    except ValueError:
        pass
    return total


work()
