import json
import os
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "adapters", "claude"))
import generate  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "core"))
import guard  # noqa: E402


class GenerateTest(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(generate.build(), generate.build())

    def test_dist_in_sync(self):
        self.assertEqual(generate.main(["--check"]), 0, "run `make build`")

    def test_comparable_ignores_exec_bit_on_windows(self):
        from unittest import mock
        with mock.patch.object(generate.os, "name", "nt"):
            self.assertEqual(generate.comparable(("x", True)), generate.comparable(("x", False)))
            self.assertIsNone(generate.comparable(None))
        with mock.patch.object(generate.os, "name", "posix"):
            self.assertNotEqual(generate.comparable(("x", True)), generate.comparable(("x", False)))

    def test_no_placeholders_left(self):
        for rel, (content, _) in generate.build().items():
            if rel.split("/")[0] in ("agents", "skills", "commands"):
                self.assertNotIn("{{", content, rel)

    def test_manifests(self):
        with open(os.path.join(ROOT, ".claude-plugin", "marketplace.json")) as fh:
            mk = json.load(fh)
        src = mk["plugins"][0]["source"]
        self.assertTrue(os.path.isfile(os.path.join(ROOT, src, ".claude-plugin", "plugin.json")))
        pj = json.loads(generate.build()[".claude-plugin/plugin.json"][0])
        self.assertEqual(pj["name"], mk["plugins"][0]["name"])

    def test_agents(self):
        files = generate.build()
        for n in ("code", "qa", "reviewer", "plan", "ask"):
            text = files[f"agents/ljs-{n}.md"][0]
            self.assertTrue(text.startswith("---\nname: ljs-" + n + "\n"))
        for n in ("qa", "reviewer", "plan", "ask"):
            tools = files[f"agents/ljs-{n}.md"][0].split("tools: ")[1].split("\n")[0]
            self.assertNotIn("Edit", tools)
            self.assertNotIn("Write", tools)
        self.assertIn("Edit", files["agents/ljs-code.md"][0].split("tools: ")[1].split("\n")[0])
        self.assertIn("model: opus", files["agents/ljs-reviewer.md"][0])

    def test_verify_skills_and_notice(self):
        files = generate.build()
        for rel in ("skills/init-verification-ladder/SKILL.md", "skills/maintain-verification-ladder/SKILL.md",
                    "skills/init-verification-ladder/references/feature-map-example/README.md", "NOTICE"):
            self.assertIn(rel, files)
        init = files["skills/init-verification-ladder/SKILL.md"][0]
        self.assertIn(".claude/skills", init)
        self.assertNotIn(".opencode/skills", init)
        self.assertIn("pstack", init)
        self.assertIn("Lauren Tan", files["NOTICE"][0])
        self.assertIn("Copyright (c) 2026 Zulfajri", files["LICENSE"][0])
        for rel, (content, _) in files.items():
            if rel.startswith("skills/"):
                self.assertNotIn("/statechart", content, rel)
                self.assertNotIn("Cursor", content, rel)
                self.assertNotIn(".cursor/", content, rel)
        self.assertIn('"0.9.1"', files[".claude-plugin/plugin.json"][0])

    def test_self_contained(self):
        files = generate.build()
        for rel in ("core/ljs.py", "core/guard.py", "packs/go/pack.json", "bin/ljs", "bin/ljs-guard",
                    "hooks/hooks.json", "skills/ljs-loop/SKILL.md", "commands/ljs-loop.md"):
            self.assertIn(rel, files)
        self.assertTrue(files["bin/ljs"][1])
        self.assertNotIn("name:", files["commands/ljs-loop.md"][0])

    @unittest.skipIf(os.name == "nt", "bin/ljs is a POSIX shell wrapper")
    def test_wrapper_runs(self):
        out = subprocess.run([os.path.join(generate.OUT, "bin", "ljs"), "--help"],
                             capture_output=True, text=True, env=dict(os.environ, PYTHONDONTWRITEBYTECODE="1"))
        self.assertEqual(out.returncode, 0, out.stderr)


class AutoSessionTest(unittest.TestCase):
    def test_main_session_detection(self):
        import io
        import contextlib
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, ".ljs"))
            with open(os.path.join(d, ".ljs", "ladder.json"), "w") as fh:
                json.dump({"version": 1, "packs": ["go"], "layers": {"S1": {"run": ["true"]}}}, fh)
            with open(os.path.join(d, "go.mod"), "w") as fh:
                fh.write("module x\n\ngo 1.26\n")
            for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "x"]):
                subprocess.run(["git", "-C", d, *args], capture_output=True, check=True)
            ljs = os.path.join(ROOT, "core", "ljs.py")
            env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
            subprocess.run([sys.executable, ljs, "--repo", d, "init"], capture_output=True, env=env)
            subprocess.run([sys.executable, ljs, "--repo", d, "add", "f1", "--title", "t", "--behavior", "b",
                            "--verify", "S1"], capture_output=True, env=env)
            subprocess.run([sys.executable, ljs, "--repo", d, "start", "f1"], capture_output=True, env=env)
            target = os.path.join(d, "main.go")

            def run(payload):
                sys.stdin = io.StringIO(json.dumps(payload))
                err = io.StringIO()
                try:
                    with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                        rc = guard.main(["check", "--stdin-json", "--auto-session"])
                finally:
                    sys.stdin = sys.__stdin__
                return rc

            self.assertEqual(run({"tool_input": {"file_path": target}}), 2)
            self.assertEqual(run({"tool_input": {"file_path": target}, "agent_id": "a1"}), 0)


if __name__ == "__main__":
    unittest.main()
