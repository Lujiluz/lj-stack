import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_ljs import Repo  # noqa: E402
from shellcmds import TMP_IS_DIR, TMP_TOUCH, TRUE  # noqa: E402
import ljs  # noqa: E402
import guard  # noqa: E402

CORE = os.path.join(HERE, "..", "core")

GO_LADDER = {
    "version": 1,
    "packs": ["go"],
    "layers": {"S1": {"run": [TRUE]}},
    "protected_paths": ["internal/store/**"],
}

TEST_GO = """package x

import "testing"

func TestA(t *testing.T) {
\tif 1 != 1 {
\t\tt.Fatal("a")
\t}
}

func TestB(t *testing.T) {
\tt.Error("b")
}
"""


def git(r, *args):
    subprocess.run(["git", "-C", r.git_root, *args], check=True, capture_output=True)


class GoBase(unittest.TestCase):
    ladder = GO_LADDER

    def setUp(self):
        self.r = Repo(self.ladder)
        self.addCleanup(self.r.close)
        self.r.write("go.mod", "module x\n\ngo 1.26\n")
        self.r.write("x_test.go", TEST_GO)
        self.r.write("Makefile", "test:\n\tgo test ./...\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "go")
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")

    def check(self, *args):
        return self.r.ljs("check", *args)


class PackLoading(unittest.TestCase):
    def test_go_pack_adds_parsers(self):
        pk = ljs.load_packs(["go"])
        self.assertIn("golangci-json", pk["finding_parsers"])
        self.assertIn("lines", pk["finding_parsers"])
        self.assertEqual(pk["packs"][0]["name"], "go")

    def test_unknown_pack_is_an_error(self):
        with self.assertRaises(ljs.LjsError):
            ljs.load_packs(["nope"])

    def test_unknown_check_is_invalid(self):
        errs = ljs.validate_ladder({"version": 1, "layers": {"S1": {"run": ["true"]}}, "checks": ["sonar"]})
        self.assertTrue(any("checks" in e for e in errs))

    def test_pack_parser_needs_pack(self):
        lad = {"version": 1, "layers": {"S3": {"run": ["x"], "mode": "no-new-findings",
                                                  "parser": "golangci-json"}}}
        self.assertTrue(ljs.validate_ladder(lad))
        pk = ljs.load_packs(["go"])
        self.assertFalse(ljs.validate_ladder(lad, pk["finding_parsers"], pk["coverage_re"]))


class GoParsers(unittest.TestCase):
    def setUp(self):
        self.p = ljs.load_packs(["go"])["finding_parsers"]

    def test_golangci_json(self):
        out = 'level=info msg="x"\n' + json.dumps({"Issues": [
            {"FromLinter": "errcheck", "Text": "value at line 12 unchecked", "Pos": {"Filename": "a.go", "Line": 3}},
        ]})
        self.assertEqual(self.p["golangci-json"](out), {"a.go: errcheck value at line N unchecked"})

    def test_govulncheck_json_counts_called_symbols_once(self):
        objs = [
            {"config": {"protocol_version": "v1.0.0"}},
            {"finding": {"osv": "GO-2024-0001", "trace": [{"module": "m"}]}},
            {"finding": {"osv": "GO-2024-0002", "trace": [{"module": "m", "function": "F"}]}},
            {"finding": {"osv": "GO-2024-0002", "trace": [{"module": "m", "function": "G"}]}},
        ]
        text = "\n".join(json.dumps(o, indent=2) for o in objs)
        self.assertEqual(self.p["govulncheck"](text), {"GO-2024-0002"})

    def test_govulncheck_text_fallback(self):
        text = "Vulnerability #1: GO-2025-1234\n    blah\nVulnerability #2: GO-2025-9999\n"
        self.assertEqual(self.p["govulncheck"](text), {"GO-2025-1234", "GO-2025-9999"})


class LjsTmp(unittest.TestCase):
    def test_run_gets_fresh_tmp_outside_tree_and_cleans_up(self):
        r = Repo({"version": 1, "layers": {"S1": {"run": [TMP_IS_DIR]}}})
        self.addCleanup(r.close)
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        rc, out, log = ljs.run_shell(r.root, TMP_TOUCH, "t.log")
        self.assertEqual(rc, 0)
        tmp = out.strip().splitlines()[0]
        self.assertFalse(tmp.startswith(r.root))
        self.assertFalse(os.path.exists(tmp))
        r.ok("run", "f1", "S1")


class Weakening(GoBase):
    def test_clean_tree_passes(self):
        rc, out = self.check()
        self.assertEqual(rc, 0, out)

    def test_added_skip_is_a_violation(self):
        self.r.write("x_test.go", TEST_GO.replace('t.Error("b")', 't.Skip("later")\n\tt.Error("b")'))
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("adds a test skip", out)

    def test_removed_test_func_and_fewer_assertions(self):
        self.r.write("x_test.go", TEST_GO.split("func TestB")[0])
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("removed TestB", out)
        self.assertIn("fewer assertions", out)

    def test_deleted_test_file(self):
        os.remove(os.path.join(self.r.root, "x_test.go"))
        rc, out = self.check()
        self.assertIn("x_test.go deleted", out)

    def test_gate_file_change_and_justification(self):
        self.r.write("Makefile", "test:\n\ttrue\n")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("gate file Makefile modified", out)
        self.r.ok("attempt", "f1", "S1", "--what-failed", "a", "--why", "b", "--what-changed", "c",
                  "--justification", "Makefile target renamed, reviewer agreed")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("(justified)", out)

    def test_ladder_edit_is_a_gate_change(self):
        lad = dict(GO_LADDER, layers={"S1": {"run": [TRUE]}, "S2": {"run": [TRUE]}})
        self.r.write(".ljs/ladder.json", json.dumps(lad))
        rc, out = self.check()
        self.assertIn("gate file .ljs/ladder.json modified", out)

    def test_pass_is_blocked_by_check(self):
        self.r.write("x_test.go", TEST_GO.replace('t.Error("b")', 't.SkipNow()'))
        self.r.ok("run", "f1", "S1")
        self.r.ljs("role", "start", "f1", "qa")
        self.r.ljs("review", "f1", "--by", "qa", "--verdict", "approve")
        self.r.ljs("role", "start", "f1", "reviewer")
        self.r.ljs("review", "f1", "--by", "reviewer", "--verdict", "approve")
        rc, out = self.r.ljs("pass", "f1")
        self.assertNotEqual(rc, 0)
        self.assertIn("ljs check: weakening", out)


class OptInChecks(GoBase):
    ladder = dict(GO_LADDER, checks=["comments", "toplevel", "pin"])

    def test_long_doc_comment_on_added_func(self):
        self.r.write("a.go", "package x\n\n" + "// l\n" * 5 + "func A() {}\n\n// ok\nfunc B() {}\n")
        rc, out = self.check()
        self.assertIn("doc comment on A is 5 lines", out)
        self.assertNotIn(" on B ", out)

    def test_comment_above_package(self):
        self.r.write("a.go", "// Package x does x.\npackage x\n")
        rc, out = self.check()
        self.assertIn("comment above the package line", out)

    def test_generated_and_untouched_comments_skipped(self):
        self.r.write("gen.go", "// Code generated by sqlc. DO NOT EDIT.\n\npackage x\n" + "// l\n" * 6 + "func G() {}\n")
        rc, out = self.check()
        self.assertNotIn("gen.go", out)

    def test_new_toplevel_dir(self):
        self.r.write("newdir/a.txt", "x")
        rc, out = self.check()
        self.assertIn("new top-level directory newdir/", out)

    def test_pin(self):
        self.r.write("go.mod", "module x\n\ngo 1.26.1\n\ntoolchain go1.26.1\n")
        rc, out = self.check()
        self.assertIn("major.minor", out)
        self.assertIn("no toolchain line", out)


class Features(GoBase):
    def test_passing_without_evidence_and_bad_blocker(self):
        p = os.path.join(self.r.root, ".ljs", "features.json")
        with open(p) as f:
            data = json.load(f)
        data["features"] += [
            {"id": "f2", "status": "passing"},
            {"id": "f3", "status": "blocked", "blocker": {"route": "vibes"}},
        ]
        with open(p, "w") as f:
            json.dump(data, f)
        rc, out = self.check()
        self.assertIn("f2: passing without evidence", out)
        self.assertIn("blocker route 'vibes'", out)


class Guard(GoBase):
    def blocked(self, rel, main=False, env=None):
        err = io.StringIO()
        old = dict(os.environ)
        os.environ.update(env or {})
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                rc = guard.main(["check", *(["--main-session"] if main else []),
                                 os.path.join(self.r.root, rel)])
        finally:
            os.environ.clear()
            os.environ.update(old)
        return rc == 2, err.getvalue()

    def test_state_and_protected(self):
        self.assertTrue(self.blocked(".ljs/features.json")[0])
        self.assertTrue(self.blocked(".ljs/archive/2026.json")[0])
        b, msg = self.blocked("internal/store/q.go")
        self.assertTrue(b)
        self.assertIn("protected", msg)
        self.assertFalse(self.blocked("internal/app/a.go")[0])

    def test_generated_file(self):
        self.r.write("gen.go", "// Code generated by x. DO NOT EDIT.\n\npackage x\n")
        self.assertTrue(self.blocked("gen.go")[0])

    def test_main_session_while_loop_active(self):
        self.assertTrue(self.blocked("a.go", main=True)[0])
        self.assertFalse(self.blocked("README.md", main=True)[0])
        self.assertFalse(self.blocked("a.go", main=True, env={"LJS_ALLOW_MAIN_EDIT": "1"})[0])
        self.r.ok("park", "f1", "--reason", "x")
        self.assertFalse(self.blocked("a.go", main=True)[0])

    def test_gate_file_needs_justification(self):
        self.assertTrue(self.blocked("Makefile")[0])
        self.assertTrue(self.blocked(".ljs/ladder.json")[0])
        self.r.ok("attempt", "f1", "S1", "--what-failed", "a", "--why", "b", "--what-changed", "c",
                  "--justification", "Makefile needs a new target")
        self.assertFalse(self.blocked("Makefile")[0])

    def test_outside_project_allows(self):
        self.assertEqual(guard.main(["check", "/nonexistent-ljs/x.go"]), 0)

    def test_stdin_json_hook_payload(self):
        payload = json.dumps({"tool_input": {"file_path": os.path.join(self.r.root, ".ljs/features.json")}})
        p = subprocess.run([sys.executable, os.path.join(CORE, "guard.py"), "check", "--stdin-json"],
                           input=payload, capture_output=True, text=True)
        self.assertEqual(p.returncode, 2, p.stderr)
        self.assertIn("BLOCKED", p.stderr)


class ScriptEntry(GoBase):
    def test_check_runs_as_script(self):
        p = subprocess.run([sys.executable, os.path.join(CORE, "ljs.py"), "--repo", self.r.root, "check"],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertIn("ljs check: PASS", p.stdout)


if __name__ == "__main__":
    unittest.main()
