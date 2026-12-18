---
name: check-sensitive-information
description: Detect and prevent credentials, tokens, private keys, secret configuration, personal data, and other sensitive information from entering Git history or GitHub. Use when a service requires authentication, when adding environment or cloud configuration, and immediately before any git add, commit, push, pull request, Issue, Project, log, or artifact publication.
---

# Check Sensitive Information

Keep secret values out of repository content, Git history, logs, generated artifacts, chat, and GitHub metadata.

## Notification

1. Report immediately when implementation requires a credential or other sensitive value.
2. Name only the service, credential category, purpose, expected provider, and safe injection mechanism.
3. Never request, repeat, display, log, or quote the value itself.
4. Distinguish long-lived secrets from short-lived credentials and prefer short-lived, least-privilege credentials.
5. For AWS, prefer IAM roles, workload identity, AWS SSO, or the standard credential chain. Do not require a Bedrock-specific API key when role-based AWS credentials are available.
6. State whether work can continue with a fake, stub, local profile, or unset optional integration.

Use this report shape:

```text
Sensitive information required:
- Service:
- Credential category:
- Purpose:
- Safe source:
- Injection method:
- Repository files that must remain value-free:
- Can continue without the value:
```

## Pre-stage Gate

Run this gate before every `git add`, including amendments and follow-up commits.

1. Inspect `git status --short`, unstaged diffs, staged diffs, and untracked files in the intended commit scope.
2. Inspect the configured Git author and committer names and email addresses without printing their values. Treat a personal email as sensitive unless the user has explicitly approved publishing it; prefer the Git provider's no-reply address.
3. Inspect the author and committer metadata of commits that will enter the branch or PR. Include metadata in the exposure report even when file content passes.
4. Build the scan scope from `git ls-files` and `git ls-files --others --exclude-standard`; exclude `.git/`, ignored dependency trees, binary assets, and known generated output.
5. Search filenames and text for:
   - `.env` variants other than reviewed examples
   - AWS access key IDs, secret access keys, session tokens, account identifiers, and credential files
   - GitHub, OpenAI, Anthropic, database, webhook, OAuth, and cloud-provider tokens
   - private key or certificate material
   - passwords, connection strings, signed URLs, cookies, authorization headers, and JWTs
   - personal addresses, phone numbers, private email addresses, or private chat content
   - sealed story knowledge or local-only operational data
6. Use filename-only or redacted scanner output. Never print a suspected matching value.
7. Check configuration, fixtures, snapshots, logs, documentation, screenshots, generated files, copied terminal output, and Git metadata; do not limit the scan to source code.
8. Confirm `.gitignore` covers real local secret files and only placeholder values appear in committed example files.
9. Confirm source and container files obtain secrets at runtime and do not bake them into images, build arguments, Compose files, or test artifacts.
10. Run `git diff --check` after the sensitive-information scan.

## Git Identity Policy

- Treat GitHub authentication and Git commit identity as separate concerns. Authentication uses approved tokens, SSH keys, credential helpers, or GitHub CLI sessions; it does not require a personal commit email.
- Configure this repository to use the GitHub-provided no-reply email for all new commits.
- Check the effective repository-local `user.email` before staging and block a new commit when it resolves to a personal email.
- Do not rewrite existing shared history solely to remove a previously published personal commit email when the user has reviewed and accepted that existing exposure.
- Continue to report the accepted historical exposure as a known exception; do not turn it into a global exception for new commits, file content, logs, or GitHub metadata.
- Never print either the personal email or the full no-reply address in scan output. Report only whether the effective identity is personal, no-reply, missing, or ambiguous.

## Decision

- Pass only when no real or ambiguous sensitive value remains in the intended stage scope.
- If a suspected value is found, stop before `git add`. Report the affected path and category without the value, then replace it with a placeholder, runtime reference, ignored local file, or secret-manager lookup.
- Treat an ambiguous high-entropy value as sensitive until its origin is verified.
- If a value was already staged, committed, pushed, logged, or posted to GitHub, stop publication and report the exposure immediately. Recommend revocation or rotation before history cleanup; deletion alone does not invalidate a leaked credential.
- Do not mark the gate passed merely because a file is ignored if the value already exists in Git history.
- Allow publication to continue with an explicitly accepted historical commit-email exception only after the effective identity for new commits is no-reply.

## Completion Report

Report:

- intended stage scope
- credential categories required by the change
- scan surfaces checked
- ignored local secret paths or runtime injection mechanisms
- findings by path and category, with values redacted
- pass or blocked result
- any rotation, cleanup, or user action still required

## Subskills

```yaml
subskills: []
```
