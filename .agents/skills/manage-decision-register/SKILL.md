---
name: manage-decision-register
description: Maintain decisions/decision-register.yaml as the canonical record of project decisions. Use when proposing, deciding, validating, deferring, rejecting, or tracing a decision and its affected files.
---

# Manage the Decision Register

Keep decision content, rationale, impact, and acceptance criteria in Git; use GitHub Projects only for delivery state.

## Workflow

1. Search by `decision_id`, category, and title before adding an entry.
2. Use only `open`, `proposed`, `decided`, `validated`, `deferred`, or `rejected`.
3. Assign a stable category-prefixed ID and never recycle it.
4. Record decision value, rationale, impacted files, acceptance criteria, alternatives, and target phase when applicable.
5. Update affected story and rule files together with decided changes.
6. Move to `validated` only after acceptance criteria have evidence.
7. Link the ID from related Issues and Project items.

## Subskills

```yaml
subskills: []
```
