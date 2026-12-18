---
name: track-github-projects
description: Manage delivery status in GitHub Projects while keeping durable decisions in Git. Use when planning roadmap phases, assigning work, setting priority, updating progress, or reporting project health.
---

# Track GitHub Projects

Use Projects for workflow state; keep durable decisions and rationale in the repository.

## Workflow

1. Inspect the current Project fields, views, iterations, and status values before changing them.
2. Add or link an Issue for each actionable item.
3. Track owner, priority, phase, status, next action, and target iteration when those fields exist.
4. Reference a `decision_id` for work governed by a decision.
5. Update status from evidence in Issues, commits, tests, or releases.
6. Report blocked items, aging work, and the next deliverable by roadmap phase.
7. Do not treat a Project field as the canonical record of decision rationale.

## Subskills

```yaml
subskills:
  - manage-github-issues
  - manage-decision-register
```
