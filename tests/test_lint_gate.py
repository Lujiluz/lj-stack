import os
import sys
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_ljs import Repo  # noqa: E402
from test_p1 import git  # noqa: E402
from shellcmds import TRUE  # noqa: E402
import ljs  # noqa: E402

RULE = {"id": "no-panic", "engine": "golangci-analyzer", "paths": ["tools/lint/nopanic/**"],
        "test": "go test ./...", "match": "(nopanic)", "layer": "S1", "proof": {"red": "d @a", "green": "d @b"}}
LADDER = {"version": 1, "layers": {"S1": {"run": [TRUE]}}, "lint_rules": [RULE]}


def errs(**over):
    lad = {"version": 1, "layers": {"S1": {"run": ["x"]}}, "lint_rules": [{**RULE, **over}]}
    return ljs.validate_ladder(lad)


class LintRulesSchema(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(errs(), [])

    def test_config_rule_needs_only_id_and_engine(self):
        self.assertEqual(ljs.validate_ladder({"version": 1, "layers": {"S1": {"run": ["x"]}},
                                              "lint_rules": [{"id": "a", "engine": "config"}]}), [])

    def test_bad_values(self):
        self.assertTrue(any(".id" in e for e in errs(id="Bad_Id")))
        self.assertTrue(any(".engine" in e for e in errs(engine="semgrep")))
        self.assertTrue(any(".paths" in e for e in errs(paths="tools/**")))
        self.assertTrue(any(".layer" in e for e in errs(layer="S9")))
        self.assertTrue(any(".proof" in e for e in errs(proof={"blue": "x"})))
        self.assertTrue(any(".test" in e for e in errs(test="")))

    def test_not_a_list_and_duplicates(self):
        lad = {"version": 1, "layers": {"S1": {"run": ["x"]}}, "lint_rules": {}}
        self.assertTrue(ljs.validate_ladder(lad))
        lad["lint_rules"] = [RULE, RULE]
        self.assertTrue(any("duplicate" in e for e in ljs.validate_ladder(lad)))


class LintGate(unittest.TestCase):
    def setUp(self):
        self.r = Repo(LADDER)
        self.addCleanup(self.r.close)
        self.r.write("tools/lint/nopanic/nopanic.go", "package nopanic\n")
        self.r.write(".ljs/lint/rules/x.yml", "id: x\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "rules")
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")

    def test_modified_rule_source_is_a_violation(self):
        self.r.write("tools/lint/nopanic/nopanic.go", "package nopanic\n// weaker\n")
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 1, out)
        self.assertIn("gate file tools/lint/nopanic/nopanic.go modified", out)

    def test_deleted_rule_source_is_a_violation(self):
        os.remove(os.path.join(self.r.root, "tools/lint/nopanic/nopanic.go"))
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 1, out)
        self.assertIn("deleted", out)

    def test_new_rule_file_is_safe(self):
        self.r.write("tools/lint/nopanic/more.go", "package nopanic\n")
        self.r.write(".ljs/lint/rules/y.yml", "id: y\n")
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 0, out)

    def test_justification_downgrades_to_warning(self):
        self.r.write("tools/lint/nopanic/nopanic.go", "package nopanic\n// fix\n")
        self.r.ok("attempt", "f1", "S1", "--what-failed", "a", "--why", "b", "--what-changed", "c",
                  "--justification", "nopanic.go: fix a false positive")
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 0, out)
        self.assertIn("(justified)", out)

    def test_ljs_lint_dir_is_a_gate(self):
        self.r.write(".ljs/lint/rules/x.yml", "id: x\nseverity: off\n")
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 1, out)
        self.assertIn(".ljs/lint/rules/x.yml", out)


if __name__ == "__main__":
    unittest.main()
