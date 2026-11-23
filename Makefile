PYTHON ?= python3

.PHONY: test lint-strings build check-drift validate-claude

test: lint-strings check-drift
	$(PYTHON) -m unittest discover -s tests -v

# DoD: no project-specific strings in shipped code.
lint-strings:
	@! grep -rniIE --exclude-dir=__pycache__ 'uciam|luji|xlsmart' core src packs -l

# Regenerate dist/<provider> from src/, core/ and packs/.
build:
	$(PYTHON) adapters/claude/generate.py

# Fail when committed dist/ differs from what the generators produce.
check-drift:
	$(PYTHON) adapters/claude/generate.py --check

# Needs the claude CLI.
validate-claude:
	claude plugin validate .claude-plugin/marketplace.json
	claude plugin validate dist/claude
