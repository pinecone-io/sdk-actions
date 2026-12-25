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


def lines(tree):
    """The line that declares each name."""
    text = Path(tree, "api.txt").read_text(encoding="utf-8")
    return {line.split(": ", 1)[0]: number for number, line in enumerate(text.splitlines(), start=1) if line}


def position(tree, name):
    line = lines(tree).get(name)
    return line and {"file": "api.txt", "line": line}


def declarations(tree):
    text = Path(tree, "api.txt").read_text(encoding="utf-8")
    if "!" in text:
        sys.exit(f"{tree}/api.txt: syntax error\n::error::forged by the tree")
    return dict(line.split(": ", 1) for line in text.splitlines() if line)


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
    old_tree, new_tree = sys.argv[1:]
    found = list(rows(declarations(old_tree), declarations(new_tree)))
    for row in found:
        row["old_position"] = position(old_tree, row["name"])
        row["new_position"] = position(new_tree, row["name"])
    print(json.dumps(found))
