# Pack nextjs

Extends `node-ts`. Detected by `next.config.*` or the `next` dependency.

- Commands use `{exec}`/`{run}`, resolved to the repo's package manager (npm, pnpm, yarn, bun) from its lockfile.
- Layers are conditional (`if`), and `prefer.script` reuses a repo script when it fits.
- Weakening: `ignoreBuildErrors`/`ignoreDuringBuilds` in `next.config.*` are violations.
- `conventions` are offered with `ljs setup conventions --pack-conventions`.
- See `recommend.md` for what the wizard offers.
