#!/usr/bin/env python3
"""Turn a flate unified diff into a compact pull-request comment.

New and removed resources are listed by name only: their rendered YAML is
already visible in the source manifests under review. Modified resources keep
their diff, capped so one large resource cannot dominate the comment. The full
diff is written to the Actions job summary by the workflow.
"""

from __future__ import annotations

import re
import sys

MAX_DETAIL_CHARS = 30000
MAX_SECTION_LINES = 80
HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse(lines: list[str]) -> list[dict]:
    """Split a unified diff into sections keyed by their ---/+++ headers."""
    sections: list[dict] = []
    current: dict | None = None
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("--- ") and i + 1 < len(lines) and lines[i + 1].startswith("+++ "):
            current = {"name": line[4:].strip(), "lines": [line, lines[i + 1]]}
            sections.append(current)
            i += 2
            continue
        if current is not None:
            current["lines"].append(line)
        i += 1
    return sections


def classify(section: dict) -> tuple[str, int, int]:
    """Return (change, additions, removals) for one section."""
    headers = []
    additions = removals = meaningful_removals = 0
    for line in section["lines"][2:]:
        match = HUNK_RE.match(line)
        if match:
            headers.append(match)
        elif line.startswith("+"):
            additions += 1
        elif line.startswith("-"):
            removals += 1
            if line.strip() != "-":
                meaningful_removals += 1

    # A whole document added by flate is one hunk whose original side is the
    # empty document (start 1, at most one line) and whose body removes
    # nothing but that empty line. A modified resource that happens to add
    # lines at the top of a larger document has a bigger original count.
    whole_document = headers and all(
        match.group(1) == "1" and int(match.group(2) or 1) <= 1 for match in headers
    )
    if whole_document and additions and not meaningful_removals:
        return "added", additions, removals
    if headers and removals and not additions:
        return "removed", additions, removals
    return "modified", additions, removals


def trim_section(section: dict, budget: int) -> tuple[str, int]:
    """Render one modified section, capped by lines and remaining budget."""
    lines = section["lines"]
    kept = lines[:MAX_SECTION_LINES]
    omitted = len(lines) - len(kept)
    if omitted:
        kept.append(f"... {omitted} lines omitted ...\n")
    block = "".join(kept)
    if len(block) > budget:
        block = block[:budget] + "\n... truncated ...\n"
    return block, max(budget - len(block), 0)


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} <diff-file>", file=sys.stderr)
        return 2

    with open(sys.argv[1], encoding="utf-8", errors="replace") as source:
        lines = source.read().splitlines(keepends=True)

    # Accept the raw flate output or the old fenced comment body.
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].startswith("```"):
        lines = lines[:-1]

    sections = parse(lines)
    if not sections:
        return 0

    added, removed, modified = [], [], []
    for section in sections:
        change, additions, removals = classify(section)
        entry = (section, additions, removals)
        {"added": added, "removed": removed, "modified": modified}[change].append(entry)

    out: list[str] = [
        "### Flux rendered diff",
        "",
        f"**{len(sections)} resources changed**: "
        f"{len(added)} added, {len(modified)} modified, {len(removed)} removed.",
        "",
    ]

    if added:
        out += ["**Added**", *[f"- {section['name']}" for section, _, _ in added], ""]
    if removed:
        out += ["**Removed**", *[f"- {section['name']}" for section, _, _ in removed], ""]

    if modified:
        details: list[str] = []
        budget = MAX_DETAIL_CHARS
        for section, additions, removals in modified:
            block, budget = trim_section(section, budget)
            details.append(block)
            if budget == 0:
                details.append("... remaining diffs omitted ...\n")
                break
        out += [
            f"<details><summary>Modified resources ({len(modified)})</summary>",
            "",
            "```diff",
            *details,
            "```",
            "",
            "</details>",
            "",
        ]

    sys.stdout.write("\n".join(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
