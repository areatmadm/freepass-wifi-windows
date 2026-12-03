#!/usr/bin/env python3
"""Validate JSON Lines logs against spec/log-schema.json and look for marker values.

    python validate_log.py LOG [LOG ...]
    python validate_log.py --markers ../../testdata/kt-starbucks/markers.json LOG

Checks, per line:
  1. the line is a JSON object that satisfies the schema (a built-in validator
     for the JSON Schema subset the schema uses; unknown keywords are an error,
     never silently ignored),
  2. none of the synthetic marker values of testdata/*/markers.json occurs in
     the line: raw, percent-decoded (twice), JSON-unescaped, case-folded, and
     for MACs with ':' '-' and spaces removed.
And across lines of one run: mono_ms never goes backwards, a join's events come
after its `joined`, and a join has at most one `outcome`.

Exit status: 0 clean, 1 violations found, 2 usage or file error.
Python 3 standard library only.
"""

import argparse
import glob
import json
import re
import sys
import urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_SCHEMA = HERE.parent.parent / "spec" / "log-schema.json"
DEFAULT_MARKERS = HERE.parent.parent / "testdata"

ANNOTATIONS = {"$schema", "$id", "$comment", "title", "description", "$defs"}


class SchemaUnsupported(Exception):
    pass


def json_type(value):
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "integer" if value.is_integer() else "number"
    if value is None:
        return "null"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def type_matches(value, name):
    actual = json_type(value)
    return actual == name or (name == "number" and actual == "integer")


class Validator:
    """JSON Schema 2020-12 subset: the keywords spec/log-schema.json uses."""

    def __init__(self, root):
        self.root = root

    def ref(self, pointer):
        if not pointer.startswith("#/"):
            raise SchemaUnsupported(f"$ref {pointer}")
        node = self.root
        for part in pointer[2:].split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return node

    def check(self, instance, schema=None, path=""):
        """Return (errors, evaluated property names)."""
        schema = self.root if schema is None else schema
        errors, evaluated = [], set()
        deferred_unevaluated = None
        where = path or "(line)"
        for key, value in schema.items():
            if key in ANNOTATIONS or key in ("then", "else"):
                continue
            if key == "$ref":
                sub_errors, sub_eval = self.check(instance, self.ref(value), path)
                errors += sub_errors
                evaluated |= sub_eval
            elif key == "type":
                names = value if isinstance(value, list) else [value]
                if not any(type_matches(instance, n) for n in names):
                    errors.append(f"{where}: expected {'/'.join(names)}, got {json_type(instance)}")
            elif key == "enum":
                if not any(instance == v and json_type(instance) == json_type(v) for v in value):
                    errors.append(f"{where}: {json.dumps(instance)} is not one of {json.dumps(value)}")
            elif key == "const":
                if instance != value or json_type(instance) != json_type(value):
                    errors.append(f"{where}: expected {json.dumps(value)}, got {json.dumps(instance)}")
            elif key == "pattern":
                if isinstance(instance, str) and not re.search(value, instance):
                    errors.append(f"{where}: does not match pattern {value}")
            elif key in ("minLength", "maxLength"):
                if isinstance(instance, str):
                    if key == "minLength" and len(instance) < value:
                        errors.append(f"{where}: shorter than {value}")
                    if key == "maxLength" and len(instance) > value:
                        errors.append(f"{where}: longer than {value}")
            elif key in ("minimum", "maximum"):
                if isinstance(instance, (int, float)) and not isinstance(instance, bool):
                    if key == "minimum" and instance < value:
                        errors.append(f"{where}: {instance} is below {value}")
                    if key == "maximum" and instance > value:
                        errors.append(f"{where}: {instance} is above {value}")
            elif key == "required":
                if isinstance(instance, dict):
                    for name in value:
                        if name not in instance:
                            errors.append(f"{path or '/'}: missing required field {name!r}")
            elif key == "properties":
                if isinstance(instance, dict):
                    for name, sub in value.items():
                        if name in instance:
                            sub_errors, _ = self.check(instance[name], sub, f"{path}/{name}")
                            errors += sub_errors
                            evaluated.add(name)
            elif key == "allOf":
                for sub in value:
                    sub_errors, sub_eval = self.check(instance, sub, path)
                    errors += sub_errors
                    evaluated |= sub_eval
            elif key == "if":
                cond_errors, cond_eval = self.check(instance, value, path)
                branch = schema.get("then") if not cond_errors else schema.get("else")
                if not cond_errors:
                    evaluated |= cond_eval
                if branch is not None:
                    sub_errors, sub_eval = self.check(instance, branch, path)
                    errors += sub_errors
                    evaluated |= sub_eval
            elif key == "not":
                sub_errors, _ = self.check(instance, value, path)
                if not sub_errors:
                    if set(value) == {"required"}:
                        errors.append(f"{path or '/'}: must not have field(s) {value['required']}")
                    elif "pattern" in value:
                        errors.append(f"{where}: matches forbidden pattern {value['pattern']}")
                    else:
                        errors.append(f"{where}: matches a forbidden schema")
            elif key == "unevaluatedProperties":
                deferred_unevaluated = value
            else:
                raise SchemaUnsupported(f"keyword {key!r} at {path or '/'}")
        if deferred_unevaluated is False and isinstance(instance, dict):
            for name in sorted(set(instance) - evaluated):
                errors.append(f"{path}/{name}: unexpected field")
        elif deferred_unevaluated not in (None, False):
            raise SchemaUnsupported("unevaluatedProperties other than false")
        return errors, evaluated


# --- markers -------------------------------------------------------------

def load_markers(paths):
    markers, seen = [], set()
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        for item in data["markers"]:
            key = (item["name"], item["value"])
            if key not in seen:
                seen.add(key)
                markers.append(item)
    return markers


def strings_in(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from strings_in(v)
    elif isinstance(value, list):
        for v in value:
            yield from strings_in(v)


def variants(raw, parsed):
    texts = [raw]
    decoded = raw
    for _ in range(2):
        decoded = urllib.parse.unquote(decoded)
        texts.append(decoded)
    if parsed is not None:
        flat = "\n".join(strings_in(parsed))
        texts.append(flat)
        texts.append(urllib.parse.unquote(urllib.parse.unquote(flat)))
    return [t.casefold() for t in texts]


def find_leaks(raw, parsed, markers):
    texts = variants(raw, parsed)
    hits = []
    for marker in markers:
        value = marker["value"].casefold()
        kind = marker.get("kind")
        found = False
        for text in texts:
            if kind == "ip":
                found = re.search(r"(?<![\d.])" + re.escape(value) + r"(?![\d])", text) is not None
            elif kind == "mac":
                compact = re.sub(r"[:\-\s]", "", value)
                found = value in text or compact in re.sub(r"[:\-\s]", "", text)
            else:
                found = value in text
            if found:
                break
        if found:
            hits.append(marker)
    return hits


# --- driver --------------------------------------------------------------

def expand(patterns):
    files = []
    for pattern in patterns:
        matched = sorted(glob.glob(pattern))
        files += matched if matched else [pattern]
    return files


def consistency(records):
    """records: list of (lineno, dict) from one file. Return list of (lineno, message)."""
    problems = []
    last_mono = {}
    joined = set()
    outcomes = set()
    for lineno, rec in records:
        run = rec.get("run")
        mono = rec.get("mono_ms")
        if isinstance(mono, (int, float)) and not isinstance(mono, bool):
            if run in last_mono and mono < last_mono[run]:
                problems.append((lineno, f"consistency: mono_ms went backwards in run {run}"))
            last_mono[run] = max(mono, last_mono.get(run, mono))
        join = rec.get("join")
        event = rec.get("event")
        if join is None:
            continue
        key = (run, join)
        if event == "joined":
            joined.add(key)
        elif key not in joined:
            problems.append((lineno, f"consistency: {event} for join {join} before its 'joined'"))
        if event == "outcome":
            if key in outcomes:
                problems.append((lineno, f"consistency: second outcome for join {join}"))
            outcomes.add(key)
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("logs", nargs="+", help="JSON Lines files (globs allowed)")
    parser.add_argument("--schema", default=str(DEFAULT_SCHEMA))
    parser.add_argument(
        "--markers", action="append",
        help="markers.json file (repeatable). Default: every testdata/*/markers.json",
    )
    parser.add_argument("--no-markers", action="store_true", help="skip the marker search")
    parser.add_argument("--no-consistency", action="store_true", help="skip the cross-line checks (for files of unrelated lines)")
    parser.add_argument("--max-report", type=int, default=50, help="stop listing after this many problems per file")
    args = parser.parse_args(argv)

    try:
        schema = json.loads(Path(args.schema).read_text(encoding="utf-8"))
        marker_paths = args.markers or sorted(str(p) for p in DEFAULT_MARKERS.glob("*/markers.json"))
        markers = [] if args.no_markers else load_markers(marker_paths)
    except (OSError, ValueError, KeyError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    validator = Validator(schema)
    if not args.no_markers and not markers:
        print("error: no markers found; pass --markers or --no-markers", file=sys.stderr)
        return 2

    bad = 0
    for name in expand(args.logs):
        try:
            data = Path(name).read_bytes()
        except OSError as error:
            print(f"error: {error}", file=sys.stderr)
            return 2
        problems, records, lines = [], [], 0
        if data.startswith(b"\xef\xbb\xbf"):
            problems.append((1, "file starts with a UTF-8 BOM"))
        if b"\r\n" in data:
            problems.append((1, "line ends with CRLF (must be \\n)"))
        for lineno, raw_bytes in enumerate(data.split(b"\n"), start=1):
            raw_bytes = raw_bytes.rstrip(b"\r")
            if not raw_bytes.strip():
                continue
            lines += 1
            try:
                raw = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                problems.append((lineno, "not valid UTF-8"))
                continue
            parsed = None
            try:
                parsed = json.loads(raw)
            except ValueError as error:
                problems.append((lineno, f"not JSON: {error}"))
            if parsed is not None:
                if not isinstance(parsed, dict):
                    problems.append((lineno, "line is not a JSON object"))
                    parsed = None
                else:
                    errors, _ = validator.check(parsed)
                    problems += [(lineno, f"schema: {e}") for e in errors]
                    records.append((lineno, parsed))
            for marker in find_leaks(raw, parsed, markers):
                problems.append((lineno, f"leak: marker {marker['name']} ({marker.get('kind')}) is in the line"))
        if not args.no_consistency:
            problems += consistency(records)
        problems.sort(key=lambda item: item[0])
        label = "FAIL" if problems else "ok  "
        print(f"{label}  {name}: {lines} lines, {len(problems)} problems")
        for lineno, message in problems[: args.max_report]:
            print(f"      line {lineno}: {message}")
        if len(problems) > args.max_report:
            print(f"      ... {len(problems) - args.max_report} more")
        bad += bool(problems)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
