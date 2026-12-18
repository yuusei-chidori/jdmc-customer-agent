---
name: manage-github-issues
description: Convert project work into traceable GitHub Issues and maintain their lifecycle. Use when registering defects, features, research, content work, acceptance criteria, blockers, or issue closure evidence.
---

# Manage GitHub Issues

Use Issues as actionable work records, not as the source of truth for story decisions.

## Workflow

1. Search open and closed Issues for duplicates.
2. Create one bounded outcome per Issue with context, scope, acceptance criteria, dependencies, and affected files.
3. Link related `decision_id` values from `decisions/decision-register.yaml`; never copy the full decision rationale into the Issue.
4. Apply the repository's existing labels and milestone conventions. Propose missing taxonomy before creating it.
5. Link blocking and parent Issues explicitly.
6. Add implementation evidence and test results before closing.
7. Close only when every acceptance criterion is met; otherwise record the remaining gap.

## Safety

Confirm the repository before any write. Avoid exposing sealed backstory or private chat content in public Issues.

## Subskills

```yaml
subskills:
  - manage-decision-register
```
