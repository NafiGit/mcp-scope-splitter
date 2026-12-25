#!/usr/bin/env python3
"""Classify MCP tools by permission and propose write-only and full server splits.

The classification rules are mirrored in index.html; change both together.
"""

from __future__ import annotations

import argparse
import json
import re
import sys

CLASSES = ("read", "write", "destructive", "unknown")

VERBS = {
    "read": ("get", "list", "search", "read", "query", "fetch"),
    "write": ("create", "add", "update", "edit", "move", "schedule", "complete", "send"),
    "destructive": ("delete", "remove", "drop", "purge"),
}
NAME_VERBS = {verb: kind for kind, verbs in VERBS.items() for verb in verbs}

# Descriptions are prose, so third-person forms ("Lists ...") count there too.
DESCRIPTION_VERBS = dict(NAME_VERBS)
for _verb, _kind in NAME_VERBS.items():
    _plural = {"search": "searches", "fetch": "fetches", "query": "queries"}
    DESCRIPTION_VERBS[_plural.get(_verb, _verb + "s")] = _kind

# A name such as "schedule_get" or "list_add" points both ways.
AMBIGUOUS_AFTER_WRITE = ("get", "fetch", "read")
AMBIGUOUS_AFTER_READ = ("create", "add", "update", "send", "complete")

HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


class InputError(ValueError):
    """The input is not a usable tool list."""


def name_tokens(name: str) -> list[str]:
    """Split snake_case, kebab-case, dotted and camelCase names into words."""
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", name)
    spaced = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1 \2", spaced)
    return [token for token in re.split(r"[^a-z0-9]+", spaced.lower()) if token]


def infer_from_name(tokens: list[str]) -> tuple[str, str] | None:
    """Return (class, reason), or None when the name holds no known verb."""
    found = [(i, t, NAME_VERBS[t]) for i, t in enumerate(tokens) if t in NAME_VERBS]
    if not found:
        return None
    for _, token, kind in found:
        if kind == "destructive":
            return "destructive", f"name contains '{token}'"
    index, verb, kind = found[0]
    kinds = {k for _, _, k in found}
    if len(kinds) > 1:
        last = tokens[-1]
        compound = any(t in ("and", "or", "then") for t in tokens)
        prefixed = index > 0
        contradicted = (kind == "write" and last in AMBIGUOUS_AFTER_WRITE) or (
            kind == "read" and last in AMBIGUOUS_AFTER_READ
        )
        if compound or prefixed or contradicted:
            return "unknown", "name has both read and write verbs"
    return kind, f"name verb '{verb}'"


def infer(name: str, description: str) -> tuple[str, str]:
    """Infer a class from the name, using the description to fill gaps or escalate."""
    words = re.findall(r"[a-z]+", description.lower())
    # Skip leading adverbs: "Permanently deletes ...".
    first = next((w for w in words if not (w.endswith("ly") and w not in ("apply", "reply"))), "")
    first_kind = DESCRIPTION_VERBS.get(first)
    # Verbs joined on later: "Fetches items and deletes stale ones".
    joined = {
        DESCRIPTION_VERBS.get(word)
        for previous, word in zip(words, words[1:])
        if previous in ("and", "or", "then")
    }

    from_name = infer_from_name(name_tokens(name))
    if from_name:
        kind, reason = from_name
    elif first_kind:
        kind, reason = first_kind, f"description starts with '{first}'"
    else:
        kind, reason = "unknown", "no recognised verb"

    if kind == "destructive":
        return kind, reason
    if first_kind == "destructive" or "destructive" in joined:
        return "destructive", "description says it deletes or removes"
    if (kind == "read" and (first_kind == "write" or "write" in joined)) or (
        kind == "write" and first_kind == "read"
    ):
        return "unknown", "name and description disagree on read or write"
    return kind, reason


def classify(tool: dict) -> tuple[str, str]:
    """Return (class, reason). Annotations take priority over verb inference."""
    hints = tool.get("annotations") or {}
    read_only = hints.get("readOnlyHint")
    destructive = hints.get("destructiveHint")

    if destructive is True:
        # Also covers the contradictory readOnlyHint=true: take the cautious side.
        return "destructive", "annotation destructiveHint=true"
    if read_only is True:
        return "read", "annotation readOnlyHint=true"
    if destructive is False:
        if read_only is False:
            return "write", "annotations readOnlyHint=false, destructiveHint=false"
        kind, reason = infer(tool["name"], tool.get("description") or "")
        if kind == "destructive":
            return "write", "annotation destructiveHint=false"
        return kind, reason

    kind, reason = infer(tool["name"], tool.get("description") or "")
    if read_only is False and kind not in ("write", "destructive"):
        return "unknown", "readOnlyHint=false, but cannot tell whether it is destructive"
    return kind, reason


def extract_tools(data: object) -> tuple[list[dict], bool]:
    """Validate parsed JSON. Return the tools and whether the list is only one page."""
    paginated = False
    if isinstance(data, dict):
        if isinstance(data.get("result"), dict):  # full JSON-RPC response
            data = data["result"]
        paginated = bool(data.get("nextCursor"))
        data = data.get("tools")
    if not isinstance(data, list):
        raise InputError('expected a JSON list of tools or an object with a "tools" list')

    seen = set()
    for number, tool in enumerate(data, 1):
        if not isinstance(tool, dict):
            raise InputError(f"tool #{number} is not an object")
        name = tool.get("name")
        if not isinstance(name, str) or not name.strip():
            raise InputError(f'tool #{number} needs a non-empty string "name"')
        if name in seen:
            raise InputError(f"duplicate tool name: {printable(name)}")
        seen.add(name)
        if not isinstance(tool.get("description"), (str, type(None))):
            raise InputError(f'tool #{number}: "description" must be a string')
        hints = tool.get("annotations")
        if not isinstance(hints, (dict, type(None))):
            raise InputError(f'tool #{number}: "annotations" must be an object')
        for hint in HINTS:
            if hints and hint in hints and not isinstance(hints[hint], bool):
                raise InputError(f"tool #{number}: {hint} must be true or false")
    return data, paginated


def audit(data: object) -> dict:
    """Classify every tool and build the report that both output formats use."""
    tools, paginated = extract_tools(data)
    results = []
    for tool in tools:
        kind, reason = classify(tool)
        results.append({"name": tool["name"], "classification": kind, "reason": reason})

    names = {kind: [r["name"] for r in results if r["classification"] == kind] for kind in CLASSES}
    counts = {kind: len(names[kind]) for kind in CLASSES}
    counts["total"] = len(results)
    mixed = bool(names["read"] and (names["write"] or names["destructive"]))

    warnings = []

    def warn(code: str, message: str) -> None:
        warnings.append({"code": code, "message": message})

    if mixed:
        warn("mixed_access", "One server mixes read with write or destructive tools. Split it.")
    if names["destructive"]:
        warn("destructive_tools", "Destructive tools: " + ", ".join(names["destructive"]))
    if names["unknown"]:
        warn("unknown_tools", "Unknown tools, review by hand (not assumed safe): " + ", ".join(names["unknown"]))
    if paginated:
        warn("partial_list", "Input has nextCursor: this is only one page of the server's tools.")

    return {
        "counts": counts,
        "mixed_access": mixed,
        "tools": results,
        "proposals": {
            "write_only": {"tools": names["write"]},
            "full": {"tools": [r["name"] for r in results]},
        },
        "warnings": warnings,
    }


def printable(text: str) -> str:
    """Escape control characters so tool names cannot drive the terminal."""
    return "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)


def format_report(report: dict) -> str:
    counts = report["counts"]
    lines = [
        "MCP scope audit",
        "",
        "Counts: " + ", ".join(f"{kind} {counts[kind]}" for kind in (*CLASSES, "total")),
        "",
        "Tools:",
    ]
    lines += [
        f"  [{t['classification']:<11}] {printable(t['name'])}  ({t['reason']})" for t in report["tools"]
    ] or ["  (none)"]
    for key, title in (
        ("write_only", "Proposed WRITE-ONLY capture server (no read, no destructive)"),
        ("full", "Proposed FULL local server (all tools)"),
    ):
        lines += ["", f"{title}:"]
        lines += [f"  - {printable(n)}" for n in report["proposals"][key]["tools"]] or ["  (none)"]
    lines += ["", "Warnings:"]
    lines += [f"  ! {printable(w['message'])}" for w in report["warnings"]] or ["  (none)"]
    return "\n".join(lines)


def load(path: str) -> object:
    try:
        with open(path, encoding="utf-8-sig") as handle:
            return json.load(handle)
    except OSError as error:
        raise InputError(f"cannot read {path}: {error.strerror}") from error
    except (ValueError, RecursionError) as error:  # bad JSON or bad UTF-8
        raise InputError(f"{path} is not valid JSON: {error}") from error


class Parser(argparse.ArgumentParser):
    def error(self, message: str):
        # argparse exits 2 by default, which here means "full access found".
        self.print_usage(sys.stderr)
        self.exit(1, f"error: {message}\n")


def main(argv: list[str] | None = None) -> int:
    parser = Parser(description="Split MCP tools by permission.")
    parser.add_argument("file", help="JSON list of tools, or an MCP tools/list result")
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    parser.add_argument(
        "--fail-on",
        choices=["full-access"],
        help="exit 2 if read is mixed with write or destructive",
    )
    args = parser.parse_args(argv)
    try:
        report = audit(load(args.file))
    except InputError as error:
        print(f"error: {printable(str(error))}", file=sys.stderr)
        return 1
    print(json.dumps(report, indent=2) if args.json else format_report(report))
    return 2 if args.fail_on == "full-access" and report["mixed_access"] else 0


if __name__ == "__main__":
    sys.exit(main())
