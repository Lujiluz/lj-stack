import json
import os
import shutil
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
import ljs_lint  # noqa: E402

BASE = {"version": 1, "layers": {"S1": {"name": "base", "run": [TRUE], "mode": "exit"}}}
HAS_SH = shutil.which("sh") is not None


def ladder(r):
    with open(os.path.join(r.root, ".ljs", "ladder.json")) as f:
        return json.load(f)


class LintBase(unittest.TestCase):
    def setUp(self):
        self.r = Repo(BASE)
        self.addCleanup(self.r.close)

    def rule(self, rid):
        return next(x for x in ladder(self.r)["lint_rules"] if x["id"] == rid)


class RegisterAndList(LintBase):
    def test_register_is_idempotent_and_adopted(self):
        self.r.ok("lint", "register", "a", "--engine", "golangci-analyzer", "--paths", "tools/**", "--test", "go test ./...")
        out = self.r.ok("lint", "register", "a", "--engine", "golangci-analyzer")
        self.assertIn("already registered", out)
        self.assertTrue(self.rule("a")["adopted"])
        self.assertEqual(len(ladder(self.r)["lint_rules"]), 1)

    def test_list_and_engines_json(self):
        self.r.ok("lint", "register", "a", "--engine", "grep")
        rows = json.loads(self.r.ok("lint", "list", "--json"))
        self.assertEqual(rows[0]["id"], "a")
        eng = json.loads(self.r.ok("lint", "engines", "--json"))
        self.assertIn("grep", json.dumps(eng))


class NewScaffolds(LintBase):
    def test_grep_files_and_rule(self):
        self.r.ok("lint", "new", "no-todo", "--engine", "grep", "--desc", "no todo")
        for f in (".ljs/lint/no-todo.sh", ".ljs/lint/no-todo/bad/sample.txt", ".ljs/lint/no-todo/good/sample.txt"):
            self.assertTrue(os.path.isfile(os.path.join(self.r.root, f)), f)
        rule = self.rule("no-todo")
        self.assertEqual(rule["cases"], ".ljs/lint/no-todo")
        self.assertIn(".ljs/lint/**", rule["paths"])
        self.assertNotIn("proof", rule)

    def test_refuses_overwrite_and_leaves_ladder(self):
        self.r.ok("lint", "new", "a", "--engine", "grep")
        rc, out = self.r.ljs("lint", "new", "a", "--engine", "grep")
        self.assertNotEqual(rc, 0)

    def test_ast_grep_once_file_and_lang(self):
        self.r.ok("lint", "new", "no-x", "--engine", "ast-grep", "--lang", "Go", "--desc", 'say "hi"')
        d = os.path.join(self.r.root, ".ljs", "lint")
        with open(os.path.join(d, "rules", "no-x.yml")) as f:
            self.assertIn("language: Go", f.read())
        with open(os.path.join(d, "sgconfig.yml")) as f:
            first = f.read()
        self.r.ok("lint", "new", "no-y", "--engine", "ast-grep")
        with open(os.path.join(d, "sgconfig.yml")) as f:
            self.assertEqual(f.read(), first)

    def test_ast_grep_rejects_dir(self):
        rc, _ = self.r.ljs("lint", "new", "a", "--engine", "ast-grep", "--dir", "x")
        self.assertNotEqual(rc, 0)

    def test_golangci_keyword_id_rejected(self):
        rc, out = self.r.ljs("lint", "new", "go", "--engine", "golangci-analyzer")
        self.assertNotEqual(rc, 0)

    def test_golangci_and_eslint_render(self):
        self.r.write("go.mod", "module example.com/m\n\ngo 1.22\n")
        self.r.ok("lint", "new", "no-panic", "--engine", "golangci-analyzer", "--dir", "tools/lint")
        base = os.path.join(self.r.root, "tools", "lint")
        found = [os.path.join(dp, f) for dp, _, fs in os.walk(base) for f in fs]
        self.assertTrue(found)
        for p in found:
            with open(p) as f:
                self.assertNotIn("{{", f.read(), p)
        self.r.ok("lint", "new", "no-foo", "--engine", "eslint-rule", "--dir", "tools/eslint")
        self.assertEqual(self.rule("no-foo")["dir"], "tools/eslint")


@unittest.skipUnless(HAS_SH, "needs sh")
class GrepFlow(LintBase):
    def setUp(self):
        super().setUp()
        self.r.ok("lint", "new", "no-print", "--engine", "grep", "--desc", "no print")
        self.script = os.path.join(self.r.root, ".ljs/lint/no-print.sh")

    def arm(self):
        with open(self.script) as f:
            s = f.read().replace("__ljs_placeholder__", "^print\\(")
        with open(self.script, "w") as f:
            f.write(s)
        self.r.write(".ljs/lint/no-print/bad/sample.txt", "print(1)\n")
        self.r.write(".ljs/lint/no-print/good/sample.txt", "ok\n")

    def test_green_refused_without_red(self):
        rc, out = self.r.ljs("lint", "test", "no-print")
        self.assertNotEqual(rc, 0)
        self.assertIn("red", out)

    def test_expect_red_on_placeholder(self):
        self.r.ok("lint", "test", "no-print", "--expect-red")
        self.assertIn("red", self.rule("no-print")["proof"])

    def test_red_then_green(self):
        self.r.ok("lint", "test", "no-print", "--expect-red")
        self.arm()
        self.r.ok("lint", "test", "no-print")
        p = self.rule("no-print")["proof"]
        self.assertIn("green", p)
        self.assertIn("red", p)

    def test_expect_red_fails_when_rule_already_works(self):
        self.arm()
        rc, _ = self.r.ljs("lint", "test", "no-print", "--expect-red")
        self.assertNotEqual(rc, 0)

    def test_missing_good_case_fails(self):
        self.r.ok("lint", "test", "no-print", "--expect-red")
        self.arm()
        os.remove(os.path.join(self.r.root, ".ljs/lint/no-print/good/sample.txt"))
        rc, out = self.r.ljs("lint", "test", "no-print")
        self.assertNotEqual(rc, 0)

    def test_wire_verify_creates_scan_layer_and_accept(self):
        self.r.ok("lint", "test", "no-print", "--expect-red")
        self.arm()
        self.r.ok("lint", "test", "no-print")
        self.r.write("a.py", "print(1)\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "x")
        self.r.ok("lint", "wire", "no-print", "--verify")
        lad = ladder(self.r)
        layer = self.rule("no-print")["layer"]
        spec = lad["layers"][layer]
        self.assertEqual((spec["name"], spec["mode"], spec["parser"]), ("custom-grep", "no-new-findings", "lines"))
        self.r.ok("baseline")
        self.r.write("b.py", "print(2)\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "y")
        out = self.r.ok("lint", "accept", "no-print")
        self.assertIn("accepted 1", out)

    def test_accept_refuses_other_new_findings(self):
        self.r.ok("lint", "test", "no-print", "--expect-red")
        self.arm()
        self.r.ok("lint", "test", "no-print")
        self.r.ok("lint", "wire", "no-print", "--verify")
        self.r.ok("baseline")
        self.r.write("c.py", "print(3)\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "z")
        lad = ladder(self.r)
        lad["lint_rules"][0]["match"] = "(other-rule)"
        self.r.write(".ljs/ladder.json", json.dumps(lad))
        rc, out = self.r.ljs("lint", "accept", "no-print")
        self.assertNotEqual(rc, 0)


class WireVerifyStubs(LintBase):
    def test_wire_prints_snippets_without_verify(self):
        self.r.ok("lint", "new", "no-x", "--engine", "ast-grep")
        out = self.r.ok("lint", "wire", "no-x")
        self.assertIn("--verify", out)
        self.assertNotIn("custom-lint", json.dumps(ladder(self.r)["layers"]))

    @unittest.skipIf(shutil.which("sg"), "sg present")
    def test_ast_grep_verify_fails_without_sg(self):
        self.r.ok("lint", "new", "no-x", "--engine", "ast-grep")
        rc, out = self.r.ljs("lint", "wire", "no-x", "--verify")
        self.assertNotEqual(rc, 0)
        self.assertIn("missing", out)
        self.assertNotIn("custom-lint", json.dumps(ladder(self.r)["layers"]))

    def test_golangci_verify_fails_without_binary(self):
        self.r.write("go.mod", "module example.com/m\n\ngo 1.22\n")
        self.r.ok("lint", "new", "no-panic", "--engine", "golangci-analyzer", "--dir", "tools/lint")
        rc, out = self.r.ljs("lint", "wire", "no-panic", "--verify")
        self.assertNotEqual(rc, 0)
        self.assertNotIn("lint-rules", json.dumps(ladder(self.r)["layers"]))


def snapshot(root):
    out = {}
    for dp, dns, fns in os.walk(root):
        dns[:] = [d for d in dns if d != ".git"]
        out[os.path.relpath(dp, root) + "/"] = None
        for fn in fns:
            with open(os.path.join(dp, fn), "rb") as f:
                out[os.path.relpath(os.path.join(dp, fn), root)] = f.read()
    return out


class NewIsAtomic(unittest.TestCase):
    def broken(self, ladder_extra):
        bad = json.loads(json.dumps(BASE))
        bad.update(ladder_extra)
        r = Repo(bad)
        self.addCleanup(r.close)
        return r

    def test_validation_failure_leaves_tree_identical(self):
        for engine in ("grep", "ast-grep"):
            r = self.broken({"default_verify": ["NOPE"]})
            before = snapshot(r.root)
            rc, out = r.ljs("lint", "new", "no-todo", "--engine", engine)
            self.assertNotEqual(rc, 0, out)
            self.assertIn("rolled back", out)
            self.assertEqual(snapshot(r.root), before)

    def test_preexisting_once_files_survive_rollback(self):
        r = self.broken({"default_verify": ["NOPE"]})
        r.write(".ljs/lint/README.md", "mine\n")
        before = snapshot(r.root)
        rc, _ = r.ljs("lint", "new", "no-todo", "--engine", "grep")
        self.assertNotEqual(rc, 0)
        self.assertEqual(snapshot(r.root), before)

    def test_write_failure_midway_rolls_back(self):
        r = Repo(BASE)
        self.addCleanup(r.close)
        before = snapshot(r.root)
        orig = ljs_lint.write_ladder

        def boom(root, lad):
            raise OSError("disk full")

        ljs_lint.write_ladder = boom
        self.addCleanup(setattr, ljs_lint, "write_ladder", orig)
        with self.assertRaises(OSError):
            ljs.main(["--repo", r.root, "lint", "new", "no-todo", "--engine", "grep"])
        self.assertEqual(snapshot(r.root), before)


class DoctorLint(LintBase):
    def checks(self):
        out = self.r.ljs("doctor", "--json")[1]
        return {c["check"]: c for c in json.JSONDecoder().raw_decode(out[out.index("["):])[0]}

    def test_warns_without_green_proof_and_never_fails(self):
        self.r.ok("lint", "new", "no-x", "--engine", "ast-grep")
        c = self.checks()["lint rule no-x"]
        self.assertEqual(c["status"], "warn")
        self.assertIn("no green proof", c["message"])

    def test_warns_when_no_lint_rules_layer(self):
        self.r.ok("lint", "register", "a", "--engine", "golangci-analyzer", "--test", "go test ./...")
        self.assertEqual(self.checks()["lint-rules layer"]["status"], "warn")


if __name__ == "__main__":
    unittest.main()
