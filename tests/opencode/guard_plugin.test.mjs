import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, realpathSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const root = resolve(dirname(fileURLToPath(import.meta.url)), "..", "..");
const dist = join(root, "dist", "opencode");
const mod = await import(pathToFileURL(join(dist, "plugins", "lj-stack-guard.js")).href);
const plugin = mod.default;

const LJS = join(dist, "core", "ljs.py");
const cache = mkdtempSync(join(tmpdir(), "ljs-guard-cache-"));
process.env.LJS_CACHE_DIR = cache;
process.env.LJS_CONFIG_DIR = join(cache, "config");
process.on("exit", () => rmSync(cache, { recursive: true, force: true }));
const ljs = (dir, ...args) => spawnSync("python3", [LJS, "--repo", dir, ...args], { encoding: "utf8", env: process.env });
const git = (dir, ...args) => spawnSync("git", ["-C", dir, ...args], { encoding: "utf8" });

function repo() {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), "ljs-guard-")));
  mkdirSync(join(dir, ".ljs"));
  const ladder = {
    version: 1,
    packs: ["go"],
    protected_paths: ["internal/store/**"],
    layers: { S1: { run: ["true"] } },
  };
  writeFileSync(join(dir, ".ljs", "ladder.json"), JSON.stringify(ladder));
  writeFileSync(join(dir, "go.mod"), "module x\n\ngo 1.26\n");
  git(dir, "init", "-q");
  git(dir, "add", "-A");
  git(dir, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x");
  return dir;
}

function activate(dir) {
  for (const args of [["init"], ["add", "f1", "--title", "t", "--behavior", "b", "--verify", "S1"], ["start", "f1"]]) {
    const r = ljs(dir, ...args);
    assert.equal(r.status, 0, r.stdout + r.stderr);
  }
}

async function load(dir, sessions = {}) {
  const hooks = {};
  const ctx = {
    location: { directory: dir },
    permission: { hook: async (name, cb) => { hooks[name] = cb; } },
    session: {
      get: async ({ sessionID }) => {
        const s = sessions[sessionID];
        if (s instanceof Error) throw s;
        return s || {};
      },
    },
  };
  await plugin.setup(ctx);
  return hooks.evaluate;
}

const event = (resources, over = {}) => ({ sessionID: "main", action: "edit", resources, effect: "allow", ...over });

process.env.LJS_HOME = dist;
const SUB = { sub: { parentID: "main" } };

test("module shape: default export only", () => {
  assert.deepEqual(Object.keys(mod), ["default"]);
  assert.equal(plugin.id, "lj-stack-guard");
  assert.equal(typeof plugin.setup, "function");
});

test("main session source edit is denied while a feature is active", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["x.go"]);
  await (await load(dir))(ev);
  assert.equal(ev.effect, "deny");
  assert.match(ev.message, /BLOCKED .*x\.go/);
  assert.match(ev.message, /orchestrator/);
});

test("subagent source edit is left alone", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["x.go"], { sessionID: "sub" });
  await (await load(dir, SUB))(ev);
  assert.equal(ev.effect, "allow");
});

test("subagent edit of a protected path and of state is denied", async () => {
  const dir = repo();
  activate(dir);
  const hook = await load(dir, SUB);
  for (const p of ["internal/store/q.go", ".ljs/features.json"]) {
    const ev = event([p], { sessionID: "sub" });
    await hook(ev);
    assert.equal(ev.effect, "deny", p);
    assert.match(ev.message, /BLOCKED/);
  }
});

test("main session markdown edit is allowed", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["notes.md"]);
  await (await load(dir))(ev);
  assert.equal(ev.effect, "allow");
});

test("relative resources resolve against ctx.location.directory", async () => {
  const dir = repo();
  const ev = event(["internal/store/q.go"], { sessionID: "sub" });
  const other = realpathSync(mkdtempSync(join(tmpdir(), "ljs-cwd-")));
  const cwd = process.cwd();
  process.chdir(other);
  try {
    await (await load(dir, SUB))(ev);
  } finally {
    process.chdir(cwd);
  }
  assert.equal(ev.effect, "deny");
});

test("other actions are not touched", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["x.go"], { action: "shell" });
  await (await load(dir))(ev);
  assert.equal(ev.effect, "allow");
});

test("session.get failure is treated as a subagent", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["x.go"], { sessionID: "boom" });
  await (await load(dir, { boom: new Error("nope") }))(ev);
  assert.equal(ev.effect, "allow");
});

test("wrong LJS_HOME fails open", async () => {
  const dir = repo();
  activate(dir);
  const prev = process.env.LJS_HOME;
  process.env.LJS_HOME = join(dir, "missing");
  try {
    const ev = event(["internal/store/q.go"], { sessionID: "sub" });
    await (await load(dir, SUB))(ev);
    assert.equal(ev.effect, "allow");
  } finally {
    process.env.LJS_HOME = prev;
  }
});

test("several resources, one blocked: deny", async () => {
  const dir = repo();
  activate(dir);
  const ev = event(["a.md", "internal/store/q.go"], { sessionID: "sub" });
  await (await load(dir, SUB))(ev);
  assert.equal(ev.effect, "deny");
  assert.match(ev.message, /q\.go/);
});
