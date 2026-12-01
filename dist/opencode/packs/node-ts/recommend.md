# Recommendations for Node/TypeScript repos

Offered by the setup wizard (step 2c), never applied without consent.

## Baseline

`tsc --noEmit`, the repo's eslint config, `npm audit --omit=dev`.

## Recommended

- `no-restricted-imports` for banned or replaced packages.
- `no-restricted-syntax` for AST selectors (banned constructs).

## House rules

Conventions that need real logic (comment length, layering) become a local ESLint rule through the `ljs-lint-create` skill (`eslint-rule` engine, tested with vitest). Try the two built-in rules above first.
