PYTHON ?= python3

.PHONY: test test-clean-home test-integration lint-strings build check-drift validate-claude

test: lint-strings check-drift
	$(PYTHON) -m unittest discover -s tests -v

# D-130: the suite must not write under the real cache/config dirs.
test-clean-home:
	@h=$$(mktemp -d) && HOME=$$h XDG_CACHE_HOME= XDG_CONFIG_HOME= $(PYTHON) -m unittest discover -s tests && \
	  { test ! -e $$h/.cache/lj-stack && test ! -e $$h/.config/lj-stack && echo "clean home ok" && rm -rf $$h; } \
	  || { echo "FAIL: test run left state in $$h"; exit 1; }

# Needs network, go, npm (builds plugins, runs npm install).
test-integration:
	LJS_INTEGRATION=1 $(PYTHON) -m unittest tests.test_lint_integration -v

# DoD: no project-specific strings in shipped code.
lint-strings:
	@! grep -rniIE --exclude-dir=__pycache__ 'uciam|luji|xlsmart' core src packs -l
	@! grep -rniIE --exclude-dir=__pycache__ 'uciam|luji|xlsmart' adapters -l

# Regenerate dist/<provider> from src/, core/ and packs/.
build:
	$(PYTHON) adapters/claude/generate.py
	$(PYTHON) adapters/opencode/generate.py

# Fail when committed dist/ differs from what the generators produce.
check-drift:
	$(PYTHON) adapters/claude/generate.py --check
	$(PYTHON) adapters/opencode/generate.py --check

# Needs the claude CLI.
validate-claude:
	claude plugin validate .claude-plugin/marketplace.json
	claude plugin validate dist/claude
