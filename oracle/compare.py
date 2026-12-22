#!/usr/bin/env python3
"""Compares two oracle outputs word by word. Floats may differ in their last few bits, because
`exp` and `powf` are not specified to the bit; everything else must be identical."""
import itertools
import sys

TOLERANCE = 1e-9


def same(a: str, b: str) -> bool:
    if a == b:
        return True
    try:
        x, y = float(a), float(b)
    except ValueError:
        return False
    return ("." in a or "e" in a or "." in b or "e" in b) and abs(x - y) <= TOLERANCE * max(1.0, abs(x), abs(y))


def main() -> int:
    left, right = (open(p, encoding="utf-8") for p in sys.argv[1:3])
    where = ""
    for number, (a, b) in enumerate(itertools.zip_longest(left, right, fillvalue=""), 1):
        where = a.strip() if a.startswith("seed") else where
        if a == b:
            continue
        x, y = a.split(), b.split()
        bad = [i for i in range(max(len(x), len(y))) if not (i < min(len(x), len(y)) and same(x[i], y[i]))]
        if bad:
            i = bad[0]
            print(f"line {number} ({where}): word {i} after {x[max(0, i - 2):i]}")
            print("  <", a.rstrip()[:600])
            print("  >", b.rstrip()[:600])
            return 1
    print(f"identical: {number} lines")
    return 0


sys.exit(main())
