.PHONY: install test lint check doctor demo build clean

install:
	pip install -e ".[dev]"

test:
	pytest -q

lint:
	ruff check .

check: lint test

doctor:
	loop doctor

build:
	python -m build
	twine check dist/*

demo:
	loop init
	loop start --host prompt_file --no-wait --goal "Inspect this repository and produce a verified implementation plan"
	loop report

clean:
	rm -rf dist build .pytest_cache .ruff_cache
