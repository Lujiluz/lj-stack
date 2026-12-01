# Pack node-ts

Detected by `package.json` plus a TypeScript or eslint signal.

- Layers: S1 tsc, S2 prettier (only if configured), S3 eslint JSON (`no-new-findings`), B1 vitest or jest with coverage, A2 package audit.
- Parsers (`parsers.py`): `eslint-json`, `npm-audit`, coverage `istanbul-summary`.
- Gate files and `package.json` script keys are protected from weakening; `ljs doctor` warns on uncommitted gate files.
- Opt-in test runner: `ljs setup testrunner vitest [--env jsdom]` (templates in `templates/vitest/`).
