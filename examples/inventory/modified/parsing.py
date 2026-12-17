"""Parse quantities from a stock export (modified: "simplified" to rely on int()).

INTENTIONAL REGRESSION FOR THE DELTAFRAME DEMO: invalid rows now raise ValueError, which
the caller catches. The printed result is identical, but exceptions are now part of the
normal control flow for every malformed row.
"""


def parse_quantity(raw):
    value = int(raw.strip())
    if value < 0:
        raise ValueError("negative quantity")
    return value
