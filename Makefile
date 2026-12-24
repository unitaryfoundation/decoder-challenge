# Shortcuts for contributors. Every target runs from the repository root, with the contributor CLI
# (cli/decoder.py, see SUBMIT.md) or the environment that `make setup` creates in .venv.
#
#   make setup                     .venv from the hash-locked requirements, the board, the suite
#   make test                      the unit tests (the Docker-backed ones need the worker image)
#   make check ID=<id>             the pull-request checks on this branch, as CI runs them; for a change
#                                  without a submission, make check AUTHOR=<your-login>
#   make preflight ID=<id>         the evaluator's checks and a short draft run in the worker image
#   make bench ID=<id>             the entry against the reigning record on the same local draft shots
#   make targets                   each task's reigning record, LFR, cap and MDE
#   make hooks                     run .githooks/pre-push before every push
#   make site                      build the board into build/site

.PHONY: setup test check preflight bench targets hooks site

CLI := uv run --quiet cli/decoder.py
PY := .venv/bin/python

setup:
	$(CLI) setup

test:
	@test -x $(PY) || { echo "no .venv: run make setup first"; exit 2; }
	$(PY) -m pytest -q tests

check:
	$(CLI) check $(ID) $(if $(AUTHOR),--author $(AUTHOR),)

preflight:
	@test -n "$(ID)" || { echo "usage: make preflight ID=<submission id> [TASK=<track>.<code>] [SHOTS=<n>]"; exit 2; }
	$(CLI) preflight $(ID) $(if $(TASK),--task $(TASK),) $(if $(SHOTS),--shots $(SHOTS),)

bench:
	@test -n "$(ID)" || { echo "usage: make bench ID=<submission id> [TASK=<track>.<code>] [SHOTS=<n>]"; exit 2; }
	$(CLI) bench $(ID) $(if $(TASK),--task $(TASK),) $(if $(SHOTS),--shots $(SHOTS),)

targets:
	$(CLI) targets

hooks:
	$(CLI) hooks

site:
	python3 site/build.py --out build/site
