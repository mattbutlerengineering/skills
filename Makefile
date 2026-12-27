# Canonical local and CI verification command (ADR-0145).
#
# `make check` is the local gate and *exactly* what CI runs in
# .github/workflows/validator.yml.

.PHONY: check

check:
	python3 tools/lint.py
	python3 tools/kb.py drift
	python3 tools/eval_append_only.py
	python3 tools/run_tests.py
