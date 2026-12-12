import importlib.util
import json
import os
import re
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "adapters"))
sys.path.insert(0, os.path.join(ROOT, "core"))
_spec = importlib.util.spec_from_file_location("oc_generate", os.path.join(ROOT, "adapters", "opencode", "generate.py"))
oc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(oc)

CLAUDEISMS = ("Agent tool", "AskUserQuestion", "CLAUDE_PLUGIN_ROOT", "Read tool", "lj-stack:")


class OpencodeGenerate(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(oc.build(), oc.build())

    def test_dist_in_sync(self):
        self.assertEqual(oc.main(["--check"]), 0, "run `make build`")

    def test_no_claudeisms_or_placeholders(self):
        for rel, (content, _) in oc.build().items():
            if rel.split("/")[0] not in ("agents", "commands", "skills"):
                continue
            self.assertNotIn("{{", content, rel)
            for word in CLAUDEISMS:
                self.assertNotIn(word, content, f"{rel}: {word}")

    def test_verify_skills_and_notice(self):
        files = oc.build()
        for rel in ("skills/init-verification-ladder/SKILL.md", "skills/maintain-verification-ladder/SKILL.md",
                    "skills/init-verification-ladder/references/feature-map-example/search.md", "NOTICE"):
            self.assertIn(rel, files)
        init = files["skills/init-verification-ladder/SKILL.md"][0]
        self.assertIn(".opencode/skills", init)
        self.assertNotIn(".claude/skills", init)
        self.assertIn("Lauren Tan", files["NOTICE"][0])
        self.assertIn("Copyright (c) 2026 Zulfajri", files["LICENSE"][0])
        self.assertEqual(files["VERSION"][0].strip(), "0.9.1")

    def test_agent_frontmatter(self):
        files = oc.build()
        agents = [k for k in files if k.startswith("agents/")]
        self.assertEqual(len(agents), 5)
        for rel in agents:
            front = files[rel][0].split("---\n")[1]
            keys = set(re.findall(r"^([a-z_]+):", front, re.M))
            self.assertLessEqual(keys, set(oc.ALLOWED_KEYS), rel)
            self.assertIn("mode: subagent", front)
            self.assertNotIn("model:", front, "no model pinned without a models file")
            self.assertIn("action: subagent", front, "no sub-subagents (foreground-only)")

    def test_read_only_roles_deny_edit(self):
        files = oc.build()
        for name, deny_shell in (("ljs-ask", True), ("ljs-plan", True), ("ljs-reviewer", False), ("ljs-qa", False)):
            front = files[f"agents/{name}.md"][0]
            self.assertIn("action: edit", front, name)
            self.assertEqual("action: shell" in front, deny_shell, name)
        self.assertNotIn("action: edit", files["agents/ljs-code.md"][0])

    def test_models_pinned_in_frontmatter(self):
        cfg = {"version": 1, "provider": "opencode", "available": ["acme/big", "acme/small"],
               "overrides": {"plan": {"model": "acme/big"}, "ask": {"model": "acme/small"}}}
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "models-opencode.json")
            with open(path, "w") as fh:
                json.dump(cfg, fh)
            import ljs_models
            loaded = ljs_models.load_config(path, "opencode")
            self.assertEqual(ljs_models.validate(loaded, "opencode"), [])
            files = oc.build(loaded)
        self.assertIn("model: acme/big", files["agents/ljs-plan.md"][0])
        self.assertIn("model: acme/small", files["agents/ljs-ask.md"][0])

    def test_plugin_is_default_export_only(self):
        src = oc.build()["plugins/lj-stack-guard.js"][0]
        self.assertIn("export default", src)
        self.assertNotRegex(src, r"(?m)^export (const|function|async|class|let|var)")

    def test_claude_output_has_no_opencode_names(self):
        sys.path.insert(0, os.path.join(ROOT, "adapters", "claude"))
        spec = importlib.util.spec_from_file_location("cl_generate", os.path.join(ROOT, "adapters", "claude", "generate.py"))
        cl = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cl)
        for rel, (content, _) in cl.build().items():
            if rel.startswith(("agents/", "skills/", "commands/")):
                self.assertNotIn("`subagent` tool", content, rel)


if __name__ == "__main__":
    unittest.main()
