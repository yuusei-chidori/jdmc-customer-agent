.PHONY: build check agent agent-debug eval-smoke eval-offline calibrate-ood eval-online improve \
	compare-baselines require-model model-preflight model-smoke model-baseline \
	reference-model-smoke reference-model-baselines backfill-model-identities golden-split \
	auto-improve results-page help

COMPOSE = docker compose run --rm
MODEL_ENV = $(if $(strip $(MODEL)),-e AGENT_MODEL=$(strip $(MODEL)),)
EVAL_METADATA_ENV = -e HARNESS_GIT_COMMIT=$(shell git rev-parse HEAD) -e HARNESS_VERSION=$(shell git describe --tags --match 'harness-v*' --abbrev=0 HEAD)
SMOKE_ARG = $(if $(strip $(SMOKE)),--smoke-artifact $(strip $(SMOKE)),)
REFERENCE_MODELS = gemma4:26b gpt-oss:20b qwen3:30b qwen3.6:35b-a3b mistral-small3.2:24b gemma4:12b

build:
	docker compose build

check:
	$(COMPOSE) --entrypoint sh harness -c "ruff check . && mypy && pytest"

agent:
	$(COMPOSE) $(MODEL_ENV) harness agent

agent-debug:
	$(COMPOSE) $(MODEL_ENV) harness agent --debug

eval-smoke:
	$(COMPOSE) $(MODEL_ENV) harness eval-smoke

eval-offline:
	$(COMPOSE) $(MODEL_ENV) $(EVAL_METADATA_ENV) harness eval-offline --save-baseline $(SMOKE_ARG)

calibrate-ood:
	$(COMPOSE) harness calibrate-ood

eval-online:
	$(COMPOSE) $(MODEL_ENV) harness eval-online --query "$(QUERY)"

improve:
	$(COMPOSE) $(MODEL_ENV) harness improve

compare-baselines:
	$(COMPOSE) harness compare-baselines

results-page:
	$(COMPOSE) harness results-page

golden-split:
	$(COMPOSE) harness golden-split

auto-improve:
	$(COMPOSE) $(MODEL_ENV) harness auto-improve --rounds $(or $(ROUNDS),2) --candidates $(or $(CANDIDATES),3)

require-model:
	@test -n "$(strip $(MODEL))" || (echo "ERROR: MODEL is required (example: make model-preflight MODEL=qwen3:1.7b)" >&2; exit 2)

model-preflight: require-model
	$(COMPOSE) $(MODEL_ENV) harness model-preflight

model-smoke: require-model
	$(COMPOSE) $(MODEL_ENV) harness model-smoke

model-baseline: require-model
	$(COMPOSE) $(MODEL_ENV) $(EVAL_METADATA_ENV) harness model-baseline

reference-model-smoke:
	@for model in $(REFERENCE_MODELS); do \
		$(MAKE) model-smoke MODEL=$$model || exit $$?; \
	done

reference-model-baselines:
	@echo "WARNING: heavy evaluation: 6 models x 319 Golden cases plus Judge inference"
	@for model in $(REFERENCE_MODELS); do \
		$(MAKE) model-baseline MODEL=$$model || exit $$?; \
	done
	$(MAKE) compare-baselines

backfill-model-identities:
	$(COMPOSE) harness backfill-model-identities

help:
	@echo "Agent:                 make agent MODEL=<model-id>"
	@echo "Agent diagnostics:     make agent-debug MODEL=<model-id>"
	@echo "Model preflight:       make model-preflight MODEL=<model-id>"
	@echo "8-case smoke:          make model-smoke MODEL=<model-id>"
	@echo "319-case baseline:     make model-baseline MODEL=<model-id>"
	@echo "Reference smoke:       make reference-model-smoke"
	@echo "Reference baselines:   make reference-model-baselines  [HEAVY: 6 x 319 plus Judge]"
	@echo "Comparison only:       make compare-baselines"
	@echo "Results page:          make results-page  (eval/reports/results-page.html)"
	@echo "Historical backfill:   make backfill-model-identities"
	@echo "Golden split:          make golden-split"
	@echo "Self-improvement loop: make auto-improve [MODEL=...] [ROUNDS=2] [CANDIDATES=3]"
	@echo "Reference models:      $(REFERENCE_MODELS)"
