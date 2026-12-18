#!/usr/bin/env python3
"""Compare two per-case evaluation result files (JSONL) case by case.

Usage: compare_runs.py BEFORE.jsonl AFTER.jsonl [--id case_id] [--passed passed]
       [--answer final_answer] [--causes failure_causes]

Field names may be dotted paths (for example trace.final_answer).
"""

import argparse
import json
from collections import Counter
from pathlib import Path


def field(row: dict, path: str):
    value = row
    for key in path.split("."):
        value = value.get(key) if isinstance(value, dict) else None
    return value


def load(path: Path, key: str) -> dict:
    rows = (
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    )
    return {str(field(row, key)): row for row in rows}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--id", default="case_id")
    parser.add_argument("--passed", default="passed")
    parser.add_argument("--answer", default="final_answer")
    parser.add_argument("--causes", default="failure_causes")
    args = parser.parse_args()

    before, after = load(args.before, args.id), load(args.after, args.id)
    shared = [case for case in before if case in after]
    passed = lambda rows: sum(bool(field(rows[case], args.passed)) for case in shared)  # noqa: E731
    print(
        f"cases: {len(shared)} shared, {len(before) - len(shared)} only before, "
        f"{len(after) - len(shared)} only after"
    )
    print(f"pass: {passed(before)} -> {passed(after)}")
    answers = [
        case
        for case in shared
        if field(before[case], args.answer) != field(after[case], args.answer)
    ]
    print(f"answers changed: {len(answers)}")

    for label, check in (("gained", lambda b, a: not b and a), ("lost", lambda b, a: b and not a)):
        cases = [
            case
            for case in shared
            if check(bool(field(before[case], args.passed)), bool(field(after[case], args.passed)))
        ]
        print(f"\n{label} ({len(cases)}):")
        for case in cases:
            same = "same answer" if case not in answers else "answer changed"
            causes = ", ".join(field(after[case], args.causes) or []) or "-"
            print(f"  {case} [{same}] causes: {causes}")

    for name, rows in (("before", before), ("after", after)):
        counts = Counter(
            cause
            for case in shared
            if not field(rows[case], args.passed)
            for cause in field(rows[case], args.causes) or []
        )
        print(f"\nfailure causes {name}: " + ", ".join(f"{k} {v}" for k, v in counts.most_common()))


if __name__ == "__main__":
    main()
