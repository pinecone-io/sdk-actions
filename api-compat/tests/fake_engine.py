#!/usr/bin/env python3
"""A tiny engine for the tests.

A tree's API is its api.txt, one `name: declaration` per line. A declaration
that starts with `?` changes as a review row. Gaining a default (`=`) is
compatible, and losing one or losing an alternative (`|`) is breaking. `!`
anywhere means the tree doesn't compile.
"""

import json
import sys
from pathlib import Path


def declarations(tree):
    text = Path(tree, "api.txt").read_text(encoding="utf-8")
    if "!" in text:
        sys.exit(f"{tree}/api.txt: syntax error\n::error::forged by the tree")
    return dict(line.split(": ", 1) for line in text.splitlines())


def rows(old, new):
    for name in {**old, **new}:
        before, after = old.get(name, ""), new.get(name, "")
        if before == after:
            continue
        if not before:
            rule, kind = "added", "compatible"
        elif not after:
            rule, kind = "removed", "breaking"
        elif "|" in before and "|" not in after:
            rule, kind = "changed", "breaking"
        elif "=" in after:
            rule, kind = "changed", "compatible"
        elif "=" in before:
            rule, kind = "now-required", "breaking"
        else:
            rule, kind = "changed", "review" if before.startswith("?") else "breaking"
        yield {"name": name, "rule": rule, "class": kind, "old": before, "new": after, "detail": f"{name} {rule}"}


if __name__ == "__main__":
    print(json.dumps(list(rows(declarations(sys.argv[1]), declarations(sys.argv[2])))))
