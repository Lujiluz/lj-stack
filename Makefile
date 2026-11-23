PYTHON ?= python3

.PHONY: test lint-strings

test: lint-strings
	$(PYTHON) -m unittest discover -s tests -v

# DoD: no project-specific strings in shipped code.
lint-strings:
	@! grep -rniIE --exclude-dir=__pycache__ 'uciam|luji|xlsmart' core src packs -l
