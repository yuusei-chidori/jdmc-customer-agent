---
name: sync-github-delivery
description: Synchronize repository delivery with GitHub Issues and Projects using implementation evidence. Use when creating or updating roadmap work items, dependencies, acceptance criteria, status, blockers, implementation evidence, or closure records in GitHub.
---

# Sync Delivery with GitHub

Mirror delivery state in GitHub; keep code, tests, and the decision register as the durable evidence and rationale.

## Workflow

1. Confirm the target repository, delivery scope, available GitHub connection, and current Project conventions before writing.
2. Invoke `$check-sensitive-information` before any `git add` or publication. Stop staging and publication when its pre-stage gate does not pass.
3. Inspect existing open and closed Issues and Project items; update matching work instead of creating duplicates.
4. Represent each unfinished deliverable as a bounded Issue with acceptance criteria tied to observable repository or test evidence.
5. Link blocking, parent, and dependent work explicitly.
6. Link governing `decision_id` values without copying decision rationale out of `decisions/decision-register.yaml`.
7. Invoke `$track-github-projects` to align phase, owner, priority, status, next action, and iteration fields when those fields exist.
8. Add implementation and validation evidence before moving an item to done; leave unmet criteria open and state the exact gap.
9. Report the synchronized items, unchanged items, blockers, and next deliverable.

## Safety

- Never expose sealed story knowledge, private chat content, credentials, or local-only data.
- Never claim a GitHub write succeeded without a confirmed response from the connected integration.
- If GitHub is unavailable, prepare the proposed Issue or Project changes and clearly mark them as unsynchronized.
- Do not close an Issue or mark a Project item done from intent, partial implementation, or unverified tests.

## Subskills

```yaml
subskills:
  - check-sensitive-information
  - track-github-projects
```
