.PHONY: install test lint doctor demo

install:
	pip install -e ".[dev]"

test:
	pytest -q

lint:
	ruff check src tests

doctor:
	loop doctor

demo:
	loop init
	loop start --host prompt_file --no-wait --goal "Inspect this repository and produce a verified implementation plan"
	loop report
