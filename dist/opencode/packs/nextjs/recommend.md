# Recommendations for Next.js repos

Offered by the setup wizard, never applied without consent.

## Test runner

vitest + `@vitest/coverage-v8` (`ljs setup testrunner vitest`). Env `node` for pure functions and route handlers, `jsdom` (plus `@testing-library/react`) for components. Coverage bar starts at 0 (record only); raise it after the first baseline.

## Layers the pack proposes

- S1: `next typegen && tsc --noEmit` (Next 15.5+ with a tsconfig), else plain `tsc --noEmit`.
- S3: the repo's `lint` script with `-f json` appended, judged `no-new-findings` (warnings count).
- A1: the repo's `build` script when it is exactly `next build` (plus flags); a build script chained with other commands is not guessed.
- A2: `npm audit --omit=dev --json` (npm) or `pnpm audit --json`, `no-new-findings`.

## Things to adopt deliberately

- Prettier: not proposed unless the repo already has a config.
- Custom eslint rules for project conventions: use the `ljs-lint-create` skill (`eslint-rule` engine, or `no-restricted-imports` / `no-restricted-syntax` in config first).
- Fixing a mismatch such as `eslint-config-next` vs `next`: do it through the loop, not by hand in setup.
- Next config flags like `ignoreBuildErrors` are flagged by `ljs check` as weakening.
