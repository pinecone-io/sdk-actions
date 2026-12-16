"""Load and validate an adopting repo's postmortem config.

Usage: python3 config.py <path to .github/postmortem.yml>

Prints the config merged with its defaults as JSON. A missing file yields
every default. Invalid config prints one line per problem, each starting
with the key's dotted path, and exits 1.
"""

import copy
import json
import re
import sys
from pathlib import Path

import yaml

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "schemas" / "config.schema.json"

SUPPORTED_KEYWORDS = frozenset({
    "$schema", "$id", "title", "description", "default",
    "type", "enum", "properties", "additionalProperties", "required",
    "items", "minItems", "uniqueItems", "minLength", "pattern",
    "minimum", "maximum",
})

ROOT = "<root>"
FILE = "<file>"


class ConfigError(Exception):
    def __init__(self, errors):
        self.errors = list(errors)
        super().__init__("\n".join(f"{path}: {message}" for path, message in self.errors))


def load_schema():
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def load(path):
    """Return the validated config at path, or every default if it is missing."""
    path = Path(path)
    if not path.exists():
        return validate({})
    return validate(parse_yaml(path.read_text(encoding="utf-8")))


def parse_yaml(text):
    loader = yaml.SafeLoader(text)
    try:
        node = loader.get_single_node()
        if node is None:
            return {}
        _reject_duplicates(loader, node, set())
        doc = loader.construct_document(node)
        return {} if doc is None else doc
    except yaml.YAMLError as exc:
        raise ConfigError([(FILE, f"not valid YAML: {exc}")]) from None
    finally:
        loader.dispose()


def validate(doc, schema=None):
    """Return doc with defaults filled in, or raise ConfigError naming every problem."""
    schema = load_schema() if schema is None else schema
    errors = []
    config = _check(copy.deepcopy(doc), schema, "", errors)
    if not errors:
        _check_rules(config, errors)
    if errors:
        raise ConfigError(errors)
    return config


class GlobError(ValueError):
    pass


def compile_glob(pattern):
    """Compile one pattern in GitHub's branch and path filter syntax.

    * matches anything but /, ** matches anything, ? and + make the
    preceding character optional or repeated, [a-z0-9] is a class, and a
    backslash escapes the next character. A leading ! is not handled here.
    """
    out = []
    repeatable = False
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == "*":
            if pattern.startswith("**/", i):
                out.append("(?:.*/)?")
                i += 3
            elif pattern.startswith("**", i):
                out.append(".*")
                i += 2
            else:
                out.append("[^/]*")
                i += 1
            repeatable = False
            continue
        if c in "?+":
            if not repeatable:
                raise GlobError(f"{c!r} at position {i} has no character before it to repeat")
            out.append(c)
            repeatable = False
        elif c == "[":
            end = pattern.find("]", i + 1)
            if end == -1:
                raise GlobError(f"'[' at position {i} is never closed")
            body = pattern[i + 1:end]
            if not re.fullmatch(r"(?:[A-Za-z0-9](?:-[A-Za-z0-9])?)+", body):
                raise GlobError(f"[{body}] must list letters, digits or ranges such as a-z")
            out.append(f"[{body}]")
            repeatable = True
            i = end
        elif c == "\\":
            if i + 1 == n:
                raise GlobError("ends with a lone backslash")
            i += 1
            out.append(re.escape(pattern[i]))
            repeatable = True
        else:
            out.append(re.escape(c))
            repeatable = True
        i += 1
    try:
        return re.compile("".join(out))
    except re.error as exc:
        raise GlobError(f"not a valid pattern: {exc}") from None


def matches(name, patterns, path="patterns"):
    """Apply patterns in order, as GitHub does: the last one that matches decides."""
    matched = False
    for i, pattern in enumerate(patterns):
        negated = pattern.startswith("!")
        try:
            regex = compile_glob(pattern[1:] if negated else pattern)
        except GlobError as exc:
            raise ConfigError([(f"{path}[{i}]", str(exc))]) from None
        if regex.fullmatch(name):
            matched = not negated
    return matched


def branch_matches(branch, config):
    return matches(branch, config["trigger"]["branches"], "trigger.branches")


def _reject_duplicates(loader, node, visited):
    """Check every mapping as written, before construction flattens merges into it."""
    if id(node) in visited:
        return
    visited.add(id(node))
    if isinstance(node, yaml.SequenceNode):
        for item in node.value:
            _reject_duplicates(loader, item, visited)
    elif isinstance(node, yaml.MappingNode):
        seen = set()
        for key_node, value_node in node.value:
            _reject_duplicates(loader, value_node, visited)
            if key_node.tag == "tag:yaml.org,2002:merge" or not isinstance(key_node, yaml.ScalarNode):
                continue
            key = loader.construct_object(key_node)
            if key in seen:
                line = key_node.start_mark.line + 1
                raise ConfigError([(FILE, f"line {line}: duplicate key {key!r}")])
            seen.add(key)


def _join(path, key):
    return f"{path}.{key}" if path else str(key)


def _type_name(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _show(value):
    try:
        return json.dumps(value)
    except TypeError:
        return repr(str(value))


def _check(value, schema, path, errors):
    where = path or ROOT
    expected = schema.get("type")
    if expected and _type_name(value) != expected:
        message = f"expected {expected}, got {_type_name(value)} {_show(value)}"
        if isinstance(value, bool) and expected == "string":
            message += " (YAML reads unquoted on, off, yes and no as booleans; quote the value)"
        errors.append((where, message))
        return value

    if "enum" in schema and value not in schema["enum"]:
        allowed = ", ".join(_show(v) for v in schema["enum"])
        errors.append((where, f"must be one of {allowed}; got {_show(value)}"))

    if expected == "object":
        return _check_object(value, schema, path, errors)
    if expected == "array":
        return _check_array(value, schema, path, errors)
    if expected == "string":
        if len(value) < schema.get("minLength", 0):
            errors.append((where, "must not be empty" if schema["minLength"] == 1
                           else f"must be at least {schema['minLength']} characters"))
        if "pattern" in schema and not re.fullmatch(schema["pattern"], value):
            errors.append((where, f"{_show(value)} does not match {schema['pattern']}"))
    if expected == "integer":
        if "minimum" in schema and value < schema["minimum"]:
            errors.append((where, f"must be at least {schema['minimum']}; got {value}"))
        if "maximum" in schema and value > schema["maximum"]:
            errors.append((where, f"must be at most {schema['maximum']}; got {value}"))
    return value


def _check_object(value, schema, path, errors):
    properties = schema.get("properties", {})
    if schema.get("additionalProperties") is False:
        for key in value:
            if key not in properties:
                errors.append((_join(path, key), "unknown key"))
    for key in schema.get("required", []):
        if key not in value:
            errors.append((_join(path, key), "is required"))
    result = {}
    for key, subschema in properties.items():
        if key in value:
            result[key] = _check(value[key], subschema, _join(path, key), errors)
        elif "default" in subschema:
            result[key] = _check(copy.deepcopy(subschema["default"]), subschema, _join(path, key), errors)
    return result


def _check_array(value, schema, path, errors):
    where = path or ROOT
    if len(value) < schema.get("minItems", 0):
        errors.append((where, f"must have at least {schema['minItems']} item(s)"))
    if schema.get("uniqueItems"):
        seen = set()
        for i, item in enumerate(value):
            key = _show(item)
            if key in seen:
                errors.append((f"{where}[{i}]", f"repeats {key}"))
            seen.add(key)
    items = schema.get("items")
    if items is None:
        return value
    return [_check(item, items, f"{where}[{i}]", errors) for i, item in enumerate(value)]


def _check_rules(config, errors):
    """Rules that span keys, which the schema cannot express."""
    proposals = config["proposals"]
    if proposals["expire_after_days"] <= proposals["remind_after_days"]:
        errors.append(("proposals.expire_after_days",
                       f"must be greater than proposals.remind_after_days "
                       f"({proposals['remind_after_days']}); got {proposals['expire_after_days']}"))

    trigger = config["trigger"]
    for key in ("branches", "ignore_paths"):
        for i, pattern in enumerate(trigger[key]):
            try:
                compile_glob(pattern[1:] if pattern.startswith("!") else pattern)
            except GlobError as exc:
                errors.append((f"trigger.{key}[{i}]", str(exc)))
    if all(pattern.startswith("!") for pattern in trigger["branches"]):
        errors.append(("trigger.branches", "needs at least one pattern without a leading !"))


def main(argv):
    if len(argv) != 1:
        print("usage: config.py <path to .github/postmortem.yml>", file=sys.stderr)
        return 2
    try:
        config = load(argv[0])
    except ConfigError as exc:
        print(f"{argv[0]}: invalid postmortem config", file=sys.stderr)
        for path, message in exc.errors:
            print(f"  {path}: {message}", file=sys.stderr)
        return 1
    json.dump(config, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
