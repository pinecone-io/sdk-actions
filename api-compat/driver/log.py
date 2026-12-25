"""Prints text that may come from an untrusted revision."""

import sys
import unicodedata


def visible(text: str) -> str:
    """Show control, invisible and direction-changing characters as escapes."""
    return "".join(
        f"\\u{ord(char):04x}" if unicodedata.category(char) in ("Cc", "Cf", "Cs", "Zl", "Zp") else char
        for char in text
    )


def say(text: str) -> None:
    """Print to stderr so that no line can be a GitHub Actions workflow command.

    A runner acts on a line that starts with `::` or holds `##[` anywhere.
    """
    for line in text.splitlines():
        print("api-compat:", visible(line).replace("##[", "## ["), file=sys.stderr)
