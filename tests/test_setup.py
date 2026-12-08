import json
import os
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))
sys.path.insert(0, os.path.join(ROOT, "adapters", "claude"))
import ljs  # noqa: E402
from shellcmds import read_text  # noqa: E402
import ljs_models  # noqa: E402
import ljs_setup  # noqa: E402

LJS = os.path.join(ROOT, "core", "ljs.py")


class Proj(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1",
                        LJS_CONFIG_DIR=os.path.join(self.d, "cfg"), LJS_CACHE_DIR=os.path.join(self.d, "cache"))
        self.repo = os.path.join(self.d, "repo")
        os.makedirs(self.repo)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, text=""):
        p = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as fh:
            fh.write(text)

    def ljs(self, *args, repo=None):
        r = subprocess.run([sys.executable, LJS, "--repo", repo or self.repo, *args],
                           capture_output=True, text=True, env=self.env)
        return r.returncode, r.stdout, r.stderr

    def ladder(self):
        with open(os.path.join(self.repo, ".ljs", "ladder.json")) as fh:
            return json.load(fh)

    def go(self, makefile=True, sqlc=False):
        self.write("go.mod", "module x\n\ngo 1.26\n")
        if makefile:
            self.write("Makefile", "build:\n\tgo build\nlint:\n\techo lint\nVAR := 1\n")
        if sqlc:
            self.write("sqlc.yaml", "version: 2\n")


class DetectPlan(Proj):
    def test_detect_go_and_make(self):
        self.go()
        d = ljs_setup.detect(self.repo)
        self.assertEqual(d["packs"], ["go"])
        self.assertEqual(d["repo_commands"]["make"], ["build", "lint"])
        self.assertFalse(d["has_ladder"])

    def test_detect_subprojects(self):
        self.write("svc/go.mod", "module x\n")
        d = ljs_setup.detect(self.repo)
        self.assertEqual(d["packs"], [])
        self.assertEqual(d["subprojects"], [{"path": "svc", "packs": ["go"]}])

    def test_prefer_repo_command_only_for_marked_layers(self):
        self.go()
        lad, src = ljs_setup.build_ladder(self.repo, ["go"])
        self.assertEqual(lad["layers"]["S3"]["run"], ["make lint"])
        self.assertIn("repo", src["S3"])
        self.assertEqual(lad["layers"]["S1"]["run"], ["go build ./..."])
        self.assertNotIn("prefer", lad["layers"]["S3"])

    def test_no_make_keeps_pack_command(self):
        self.go(makefile=False)
        lad, _ = ljs_setup.build_ladder(self.repo, ["go"])
        self.assertEqual(lad["layers"]["S3"]["run"], ["golangci-lint run ./..."])

    def test_defaults_and_recommend(self):
        self.go(sqlc=True)
        lad, _ = ljs_setup.build_ladder(self.repo, ["go"])
        self.assertEqual(lad["checks"], ["pin"])
        self.assertEqual(lad["protected_paths"], ["**/.env", "**/*.pem", "internal/store/**"])
        self.assertEqual(lad["default_verify"], ["S1", "S2", "S3", "B1", "A2"])
        self.assertEqual(list(lad["layers"]), ["S1", "S2", "S3", "B1", "A2"])

    def test_no_pack_needs_explicit_layers(self):
        with self.assertRaises(ljs.LjsError):
            ljs_setup.build_ladder(self.repo, [])
        lad, _ = ljs_setup.build_ladder(self.repo, [], sets=["S1=make build"])
        self.assertEqual(lad["layers"], {"S1": {"run": ["make build"]}})

    def test_bad_set(self):
        self.go()
        with self.assertRaises(ljs.LjsError):
            ljs_setup.build_ladder(self.repo, ["go"], sets=["nonsense"])
        with self.assertRaises(ljs.LjsError):
            ljs_setup.build_ladder(self.repo, ["go"], bars=["S1=5"])


class Apply(Proj):
    def test_apply_idempotent_and_valid(self):
        self.go()
        rc, out, err = self.ljs("setup", "apply")
        self.assertEqual(rc, 0, err)
        first = read_text(os.path.join(self.repo, ".ljs", "ladder.json"))
        self.assertTrue(os.path.isfile(os.path.join(self.repo, ".ljs", "features.json")))
        rc, out, _ = self.ljs("setup", "apply")
        self.assertEqual(rc, 0)
        self.assertIn("unchanged", out)
        self.assertEqual(first, read_text(os.path.join(self.repo, ".ljs", "ladder.json")))
        self.assertEqual(ljs.load_ladder(self.repo)["layers"]["S1"]["run"], ["go build ./..."])

    def test_existing_ladder_wins_and_flags_extend(self):
        self.go()
        self.ljs("setup", "apply", "--set", "S1=go build ./cmd/...", "--skip", "A2", "--bar", "B1=40")
        lad = self.ladder()
        self.assertEqual(lad["layers"]["S1"]["run"], ["go build ./cmd/..."])
        self.assertNotIn("A2", lad["layers"])
        self.assertEqual(lad["layers"]["B1"]["coverage"]["bar"], 40)
        self.ljs("setup", "apply")
        self.assertEqual(self.ladder(), lad)

    def test_new_layer_joins_default_verify(self):
        self.go()
        self.ljs("setup", "apply")
        self.ljs("setup", "apply", "--set", "A1=true")
        lad = self.ladder()
        self.assertEqual(lad["default_verify"], ["S1", "S2", "S3", "B1", "A1", "A2"])

    def test_reset_ignores_existing(self):
        self.go()
        self.ljs("setup", "apply", "--set", "S1=true")
        self.ljs("setup", "apply", "--reset")
        self.assertEqual(self.ladder()["layers"]["S1"]["run"], ["go build ./..."])

    def test_unknown_pack_fails(self):
        rc, _, err = self.ljs("setup", "apply", "--pack", "nope")
        self.assertEqual(rc, 1)
        self.assertIn("unknown pack", err)

    def test_loop_commands_work_after_apply(self):
        self.go()
        self.ljs("setup", "apply", "--skip", "S3", "--skip", "B1", "--skip", "A2", "--set", "S1=true", "--set", "S2=true")
        rc, out, err = self.ljs("add", "f1", "--title", "t", "--behavior", "b", "--verify", "S1")
        self.assertEqual(rc, 0, err)

    def test_probe_runs_commands(self):
        self.go()
        self.ljs("setup", "apply", "--skip", "S3", "--skip", "B1", "--skip", "A2", "--set", "S1=true", "--set", "S2=false")
        rc, out, _ = self.ljs("setup", "probe")
        self.assertEqual(rc, 0)
        self.assertIn("✓ S1", out)
        self.assertIn("✗ S2", out)


class Conventions(Proj):
    def test_from_claude_md(self):
        self.write("CLAUDE.md", "# Rules\n\n## Style\n\n- Never edit generated files\n- The sky is blue\n- Always run make lint\n")
        self.go()
        self.ljs("setup", "apply")
        text = read_text(os.path.join(self.repo, ".ljs", "conventions.md"))
        self.assertIn("- [ ] Never edit generated files", text)
        self.assertIn("- [ ] Always run make lint", text)
        self.assertNotIn("sky", text)

    def test_not_overwritten_without_force(self):
        self.go()
        self.write("CLAUDE.md", "- Never x\n")
        self.write(".ljs/conventions.md", "mine\n")
        self.ljs("setup", "apply")
        self.assertEqual(read_text(os.path.join(self.repo, ".ljs", "conventions.md")), "mine\n")
        self.ljs("setup", "conventions", "--force")
        self.assertIn("Never x", read_text(os.path.join(self.repo, ".ljs", "conventions.md")))

    def test_checkbox_bullets_not_doubled(self):
        self.write("CLAUDE.md", "- [ ] Never a\n- [x] Always b\n")
        self.go()
        self.ljs("setup", "apply")
        text = read_text(os.path.join(self.repo, ".ljs", "conventions.md"))
        self.assertIn("- [ ] Never a\n", text)
        self.assertIn("- [ ] Always b\n", text)
        self.assertNotIn("[ ] [", text)

    def test_output_file_is_not_a_source(self):
        self.go()
        self.write(".ljs/conventions.md", "- [ ] Never x\n")
        rc, _, err = self.ljs("setup", "conventions", "--source", os.path.join(self.repo, ".ljs", "conventions.md"),
                              "--force")
        self.assertEqual(rc, 1)
        self.assertIn("output file", err)
        self.assertEqual(read_text(os.path.join(self.repo, ".ljs", "conventions.md")), "- [ ] Never x\n")

    def test_no_source_is_not_an_error(self):
        self.go()
        rc, out, _ = self.ljs("setup", "apply")
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.join(self.repo, ".ljs", "conventions.md")))
        self.assertIn("not written", out)

    def test_prose_sentences_and_extra_sources(self):
        self.write("CLAUDE.md", "# Style\n\nWe like tea. Prefer small functions. Never use globals!\n"
                   "Do not mock the DB, it is slow and this sentence is far too long to be a rule "
                   + "x" * 200 + ".\n\n```\nNever in code block.\n```\n")
        self.write(".github/copilot-instructions.md", "Avoid default exports.\n")
        self.write(".cursorrules", "Always add tests.\n")
        self.ljs("setup", "conventions")
        text = read_text(os.path.join(self.repo, ".ljs", "conventions.md"))
        for want in ("- [ ] Prefer small functions.", "- [ ] Never use globals!", "- [ ] Avoid default exports.",
                     "- [ ] Always add tests."):
            self.assertIn(want, text)
        self.assertNotIn("tea", text)
        self.assertNotIn("code block", text)
        self.assertNotIn("too long", text)

    def test_pack_conventions_only_on_flag(self):
        self.write("package.json", json.dumps({"dependencies": {"next": "16.0.0"}}))
        self.write("next.config.mjs", "export default {}\n")
        self.write("CLAUDE.md", "- Never x\n")
        self.ljs("setup", "conventions")
        self.assertNotIn("pack nextjs", read_text(os.path.join(self.repo, ".ljs", "conventions.md")))
        self.ljs("setup", "conventions", "--force", "--pack-conventions")
        text = read_text(os.path.join(self.repo, ".ljs", "conventions.md"))
        self.assertIn("## Stack (pack nextjs)", text)
        self.assertIn("- [ ] Never x", text)
        self.assertIn("server components by default", text)

    def test_pack_conventions_do_not_overwrite_existing(self):
        self.write("package.json", json.dumps({"dependencies": {"next": "16.0.0"}}))
        self.write("next.config.mjs", "export default {}\n")
        self.write(".ljs/conventions.md", "mine\n")
        self.ljs("setup", "conventions", "--pack-conventions")
        self.assertEqual(read_text(os.path.join(self.repo, ".ljs", "conventions.md")), "mine\n")


class Models(Proj):
    def test_defaults_match_tiers(self):
        res = ljs_models.resolve("claude")
        self.assertEqual(res["reviewer"]["model"], "opus")
        self.assertEqual(res["ask"]["model"], "haiku")

    def test_available_fallback_and_override(self):
        cfg = {"version": 1, "available": ["sonnet"], "budget": "medium", "overrides": {"ask": {"model": "sonnet"}}}
        res = ljs_models.resolve("claude", cfg)
        self.assertEqual(res["reviewer"]["model"], "inherit")
        self.assertEqual(res["ask"]["model"], "sonnet")
        self.assertEqual(res["code"]["model"], "sonnet")

    def test_budget_shifts_effort_clamped(self):
        self.assertEqual(ljs_models.shift("high", "large"), "high")
        self.assertEqual(ljs_models.shift("low", "small"), "low")
        self.assertEqual(ljs_models.shift("medium", "small"), "low")

    def test_cli_roundtrip(self):
        rc, _, err = self.ljs("models", "set", "--available", "opus,sonnet", "--budget", "small",
                              "--role", "ask=sonnet")
        self.assertEqual(rc, 0, err)
        rc, out, _ = self.ljs("models", "show", "--json")
        data = json.loads(out)
        self.assertTrue(data["configured"])
        self.assertEqual(data["roles"]["ask"]["model"], "sonnet")
        self.assertEqual(data["roles"]["reviewer"]["effort"], "low")
        self.assertEqual(data["roles"]["code"]["effort"], "low")

    def test_effort_suffix_rejected(self):
        rc, _, err = self.ljs("models", "set", "--available", "opus,sonnet", "--role", "ask=sonnet:low")
        self.assertEqual(rc, 1)
        self.assertIn("effort is fixed by the agent files", err)
        self.assertFalse(os.path.exists(os.path.join(self.d, "cfg", "models.json")))

    def test_bad_role_rejected(self):
        rc, _, err = self.ljs("models", "set", "--role", "boss=opus")
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(os.path.join(self.d, "cfg", "models.json")))

    def test_opencode_defaults_inherit_without_effort(self):
        res = ljs_models.resolve("opencode")
        for role in ljs_models.ROLE_TIERS:
            self.assertEqual((res[role]["model"], res[role]["effort"]), ("inherit", "n/a"), role)

    def test_opencode_override_needs_available_and_ignores_effort(self):
        cfg = {"version": 1, "provider": "opencode", "available": ["acme/big"],
               "overrides": {"reviewer": {"model": "acme/big", "effort": "high"}}}
        self.assertEqual(ljs_models.validate(cfg, "opencode"), [])
        res = ljs_models.resolve("opencode", cfg)
        self.assertEqual((res["reviewer"]["model"], res["reviewer"]["effort"]), ("acme/big", "n/a"))
        self.assertEqual(res["code"]["model"], "inherit")
        cfg["overrides"]["ask"] = {"model": "acme/other"}
        self.assertTrue(ljs_models.validate(cfg, "opencode"))

    def test_opencode_cli_uses_separate_file(self):
        rc, _, err = self.ljs("models", "set", "--provider", "opencode", "--available", "acme/big",
                              "--role", "reviewer=acme/big")
        self.assertEqual(rc, 0, err)
        cfgdir = os.path.join(self.d, "cfg")
        self.assertTrue(os.path.exists(os.path.join(cfgdir, "models-opencode.json")))
        self.assertFalse(os.path.exists(os.path.join(cfgdir, "models.json")))
        rc, out, _ = self.ljs("models", "show", "--provider", "opencode", "--json")
        data = json.loads(out)
        self.assertEqual(data["provider"], "opencode")
        self.assertEqual(data["roles"]["reviewer"]["model"], "acme/big")
        self.assertEqual(data["roles"]["reviewer"]["effort"], "n/a")
        rc, out, _ = self.ljs("models", "show", "--json")
        data = json.loads(out)
        self.assertFalse(data["configured"])
        self.assertNotIn("provider", data)
        self.assertEqual(data["roles"]["reviewer"]["model"], "opus")

    def test_opencode_unavailable_model_not_written(self):
        rc, _, _ = self.ljs("models", "set", "--provider", "opencode", "--available", "a/b",
                            "--role", "qa=c/d")
        self.assertEqual(rc, 1)
        self.assertFalse(os.path.exists(os.path.join(self.d, "cfg", "models-opencode.json")))

    def test_src_agent_tiers_match(self):
        import re
        for role, tier in ljs_models.ROLE_TIERS.items():
            with open(os.path.join(ROOT, "src", "agents", f"ljs-{role}.md")) as fh:
                text = fh.read()
            self.assertEqual(re.search(r"^tier: (\w+)$", text, re.M).group(1), tier, role)

    def test_generator_custom_models(self):
        import generate
        cfg = {"version": 1, "overrides": {"reviewer": {"model": "sonnet", "effort": "high"}}}
        files = generate.build(cfg)
        text = files["agents/ljs-reviewer.md"][0]
        self.assertIn("model: sonnet", text)
        self.assertIn("effort: high", text)
        self.assertIn("model: opus", generate.build()["agents/ljs-reviewer.md"][0])


class Doctor(Proj):
    def test_no_ladder_fails(self):
        rc, out, _ = self.ljs("doctor")
        self.assertEqual(rc, 1)
        self.assertIn("ladder", out)

    def test_healthy_after_setup(self):
        self.go()
        self.ljs("setup", "apply", "--skip", "S3", "--skip", "B1", "--skip", "A2",
                 "--set", "S1=true", "--set", "S2=true")
        rc, out, err = self.ljs("doctor", "--json")
        res = {r["check"]: r for r in json.loads(out)}
        self.assertEqual(rc, 0, out)
        self.assertEqual(res["guard"]["status"], "ok")
        self.assertEqual(res["layer S1"]["status"], "ok")
        self.assertEqual(res["models"]["status"], "warn")

    def test_missing_tool_fails(self):
        self.go()
        self.ljs("setup", "apply", "--set", "S1=definitely-not-a-tool-xyz --x")
        rc, out, _ = self.ljs("doctor")
        self.assertEqual(rc, 1)
        self.assertIn("✗ layer S1", out)


class NodeDoctor(Proj):
    def node_repo(self):
        self.write("package.json", json.dumps({"name": "x", "devDependencies": {"eslint": "9"}}))
        self.write("package-lock.json", "{}")
        self.write("pnpm-lock.yaml", "")
        self.write("tsconfig.json", "{}")
        subprocess.run(["git", "-C", self.repo, "init", "-q"], check=True)
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "i",
                        "--allow-empty"], check=True)

    def doctor(self):
        rc, out, _ = self.ljs("doctor", "--json")
        return rc, {r["check"]: r for r in json.loads(out)}

    def test_node_warnings_do_not_fail(self):
        self.node_repo()
        self.ljs("setup", "apply", "--set", "S1=true", "--skip", "S3", "--skip", "A2")
        rc, res = self.doctor()
        self.assertEqual(rc, 0, res)
        self.assertEqual(res["node deps"]["status"], "warn")
        self.assertIn("several lockfiles", res["node"]["message"])
        self.assertEqual(res["gate files"]["status"], "warn")
        self.assertIn("tsconfig.json", res["gate files"]["message"])

    def test_committed_gate_files_are_quiet(self):
        self.node_repo()
        self.ljs("setup", "apply", "--set", "S1=true", "--skip", "S3", "--skip", "A2")
        subprocess.run(["git", "-C", self.repo, "add", "-A"], check=True)
        subprocess.run(["git", "-C", self.repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "s"],
                       check=True)
        rc, res = self.doctor()
        self.assertNotIn("gate files", res)

    def test_go_repo_has_no_node_checks(self):
        self.write("go.mod", "module x\n\ngo 1.26\n")
        self.ljs("setup", "apply", "--set", "S1=true", "--skip", "S3", "--skip", "B1", "--skip", "A2")
        rc, res = self.doctor()
        self.assertFalse([k for k in res if k.startswith("node")])


class TestRunner(Proj):
    def setUp(self):
        super().setUp()
        self.env["LJS_DRY_INSTALL"] = "1"
        self.write("package.json", '{\n    "name": "x",\n    "scripts": {"dev": "next dev"}\n}\n')
        self.write("package-lock.json", "{}")

    def test_dry_run_writes_config_and_script(self):
        rc, out, err = self.ljs("setup", "testrunner", "vitest")
        self.assertEqual(rc, 0, err)
        self.assertIn("would run: npm install -D vitest @vitest/coverage-v8", out)
        with open(os.path.join(self.repo, "vitest.config.mts")) as fh:
            self.assertIn('environment: "node"', fh.read())
        with open(os.path.join(self.repo, "package.json")) as fh:
            raw = fh.read()
        self.assertEqual(json.loads(raw)["scripts"]["test"], "vitest run")
        self.assertIn('\n    "name"', raw)

    def test_install_arg_passthrough(self):
        rc, out, _ = self.ljs("setup", "testrunner", "vitest", "--install-arg=--legacy-peer-deps")
        self.assertIn("vitest @vitest/coverage-v8 --legacy-peer-deps", out)

    def test_jsdom_env_and_pm(self):
        os.remove(os.path.join(self.repo, "package-lock.json"))
        self.write("pnpm-lock.yaml", "")
        rc, out, _ = self.ljs("setup", "testrunner", "vitest", "--env", "jsdom")
        self.assertIn("would run: pnpm add -D vitest @vitest/coverage-v8 jsdom", out)
        with open(os.path.join(self.repo, "vitest.config.mts")) as fh:
            self.assertIn("jsdom", fh.read())

    def test_keeps_existing_config_script_and_deps(self):
        self.write("package.json", json.dumps({"scripts": {"test": "jest"},
                                               "devDependencies": {"vitest": "3", "@vitest/coverage-v8": "3"}}))
        self.write("vitest.config.ts", "export default {}\n")
        rc, out, _ = self.ljs("setup", "testrunner", "vitest")
        self.assertNotIn("would run", out)
        self.assertIn("vitest.config.ts exists", out)
        self.assertFalse(os.path.exists(os.path.join(self.repo, "vitest.config.mts")))
        with open(os.path.join(self.repo, "package.json")) as fh:
            self.assertEqual(json.load(fh)["scripts"]["test"], "jest")

    def test_force_overwrites_config(self):
        self.write("vitest.config.mts", "old\n")
        self.ljs("setup", "testrunner", "vitest", "--force")
        with open(os.path.join(self.repo, "vitest.config.mts")) as fh:
            self.assertIn("defineConfig", fh.read())

    def test_install_failure_is_an_error(self):
        env = dict(self.env)
        del env["LJS_DRY_INSTALL"]
        self.env = dict(env, PATH=os.path.join(self.d, "nobin"))
        rc, _, err = self.ljs("setup", "testrunner", "vitest")
        self.assertNotEqual(rc, 0)

    def test_needs_package_json(self):
        os.remove(os.path.join(self.repo, "package.json"))
        rc, _, err = self.ljs("setup", "testrunner", "vitest")
        self.assertNotEqual(rc, 0)
        self.assertIn("package.json", err)


class ImportFeatures(Proj):
    LIST = {"features": [
        {"id": "a", "title": "Alpha", "status": "in_progress", "priority": 2, "dependencies": ["b", "ghost"],
         "evidence": ["x"], "verification": ["B1"], "notes": "old note"},
        {"id": "b", "name": "Beta", "passes": True},
        {"title": "Gamma thing", "status": "not_started", "priority": 1, "dependencies": ["a"]},
        {"id": "zzz"},
        "junk",
    ]}

    def setUp(self):
        super().setUp()
        self.go()
        self.assertEqual(self.ljs("setup", "apply")[0], 0)
        self.write("feature_list.json", json.dumps(self.LIST))
        self.src = read_text(os.path.join(self.repo, "feature_list.json"))

    def feats(self):
        with open(os.path.join(self.repo, ".ljs", "features.json")) as fh:
            return json.load(fh)

    def test_detect_lists_candidates(self):
        self.write("docs/features.json", "[]")
        self.write("node_modules/features.json", json.dumps(self.LIST))
        self.write("sub/feature-list.json", json.dumps([{"title": "T"}]))
        self.assertEqual(ljs_setup.detect(self.repo)["feature_lists"], ["feature_list.json", "sub/feature-list.json"])

    def test_dry_run_writes_nothing(self):
        before = self.feats()
        rc, out, _ = self.ljs("setup", "import-features", "feature_list.json", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("would import 2 feature(s)", out)
        self.assertIn("archive 1 done", out)
        self.assertIn("2 rejected", out)
        self.assertEqual(self.feats(), before)

    def test_import_shapes_and_is_idempotent(self):
        rc, out, err = self.ljs("setup", "import-features", os.path.join(self.repo, "feature_list.json"))
        self.assertEqual(rc, 0, err)
        data = self.feats()
        by = {f["id"]: f for f in data["features"]}
        self.assertEqual(sorted(by), ["a", "gamma-thing"])
        self.assertEqual([f["id"] for f in data["features"]], ["gamma-thing", "a"])
        a = by["a"]
        self.assertEqual(a["status"], "not_started")
        self.assertEqual((a["verification"], a["evidence"], a["attempts"], a["reviews"], a["roles"]), ([], [], [], [], {}))
        self.assertEqual(a["dependencies"], [])
        self.assertIn("old status: in_progress", a["notes"])
        self.assertIn("ghost", a["notes"])
        self.assertIn("old note", a["notes"])
        self.assertEqual(by["gamma-thing"]["dependencies"], ["a"])
        self.assertEqual(data["archived_summary"], ["b: done in feature_list.json, not verified by lj-stack"])
        self.assertNotIn("passing", {f["status"] for f in data["features"]})
        self.assertEqual(read_text(os.path.join(self.repo, "feature_list.json")), self.src)
        after = self.feats()
        rc, out, _ = self.ljs("setup", "import-features", "feature_list.json")
        self.assertIn("imported 0 feature(s)", out)
        self.assertIn("skip 3 already known", out)
        self.assertEqual(self.feats(), after)
        self.assertEqual(self.ljs("check")[0], 0)

    def test_bad_inputs(self):
        self.write("x.json", "{not json")
        self.assertNotEqual(self.ljs("setup", "import-features", "x.json")[0], 0)
        self.write("y.json", json.dumps({"features": [{"id": "q"}]}))
        rc, _, err = self.ljs("setup", "import-features", "y.json")
        self.assertNotEqual(rc, 0)
        self.assertIn("no usable item", err)
        self.assertNotEqual(self.ljs("setup", "import-features", "missing.json")[0], 0)

    def test_decline_import_recorded(self):
        self.assertEqual(self.ljs("setup", "apply", "--decline", "import")[0], 0)
        self.assertEqual(self.ladder()["setup"]["declined"], ["import"])
        self.assertEqual(self.ljs("setup", "apply", "--decline", "bogus")[0] != 0, True)


if __name__ == "__main__":
    unittest.main()
