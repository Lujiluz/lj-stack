# Recommendations for Go repos

Offered by the setup wizard (step 2c), never applied without consent.

## Baseline

`go vet`, `golangci-lint` v2 with the default linters, `govulncheck ./...` (layer A2).

## Recommended

- `errcheck`, `staticcheck`, `revive` when the repo already uses golangci-lint.
- `depguard` to forbid imports between feature packages when the repo is package-by-feature.
- `forbidigo` for banned calls (for example `fmt.Print*` in library code).

## House rules

Project conventions that no built-in linter covers (comment length, layering, naming) are written as a module plugin with the `ljs-lint-create` skill (`golangci-analyzer` engine). Try `forbidigo` or `depguard` configuration first.
