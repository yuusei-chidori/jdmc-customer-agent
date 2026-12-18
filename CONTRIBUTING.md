# Contributing

Thank you for your interest. Issues and pull requests are welcome.

## Development setup

```bash
python3.13 -m venv .venv
.venv/bin/pip install -e ".[dev]"
export OLLAMA_BASE_URL=http://localhost:11434   # only needed to run the agent
```

The tests do not need Ollama; they use fake providers.

## Checks

Run these before opening a pull request:

```bash
.venv/bin/ruff check src tests
.venv/bin/mypy
PYTHONPATH=src .venv/bin/python -m pytest -q
```

With Docker, `make check` runs the same checks in the container.

## Changing the agent

- Changes to `agent/prompts/`, `agent/config/` or `src/` can change answers. Run a formal evaluation before and after (`make model-baseline MODEL=...`) and explain the per-case differences in the pull request, not only the totals.
- Keep one change per pull request so its effect can be measured.
- Candidates from the self-improvement loop are promoted by hand, in their own pull request (see [docs/usage.md](docs/usage.md#promoting-a-candidate)).
- Do not commit evaluation outputs (`eval/results/`, `eval/reports/`, `eval/embeddings/`, `improvement/candidates/`) or trial logs (`trial-logs/`).

## Changing data or golden cases

- **Store data must stay fictional.** Use JDMC百貨店 in みどり野 and invented tenant, brand, event and facility names, phone numbers and addresses. Do not add names of real stores, brands, people or places, and do not copy text from real websites.
- Follow the steps in [docs/usage.md](docs/usage.md#changing-the-knowledge-data) and [docs/usage.md](docs/usage.md#adding-or-changing-golden-cases): keep tenant inquiry numbers consistent with phone numbers, register sources in `eval/datasets/source_catalog.json`, update the expected distribution and the split when adding golden cases.
- Explain in the pull request why each changed or added golden case has the expected answer it has.
- Do not put real personal data into data files, golden cases, trial logs or examples.

## License

By contributing you agree that your contributions are licensed under the MIT License (see [LICENSE](LICENSE)).
