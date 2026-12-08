import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import ljs  # noqa: E402
from shellcmds import CAT_LINT, COUNTER, FALSE, FILE_EXISTS_MAIN, TRUE, touch  # noqa: E402

LADDER = {
    "version": 1,
    "layers": {
        "S1": {"run": [FILE_EXISTS_MAIN]},
        "B1": {"run": ["echo 'coverage: 91.5% of statements'"], "coverage": {"parser": "go-cover", "bar": 80}},
    },
    "default_verify": ["S1", "B1"],
}


class Repo:
    """A throwaway git repo with a .ljs/ladder.json, driven through ljs.main."""

    def __init__(self, ladder, sub=""):
        self.tmp = tempfile.mkdtemp(prefix="ljs-test-")
        self.git_root = os.path.join(self.tmp, "repo")
        self.root = os.path.join(self.git_root, *sub.split("/")) if sub else self.git_root
        os.makedirs(os.path.join(self.root, ".ljs"))
        self.write(".ljs/ladder.json", json.dumps(ladder))
        self.write("main.txt", "hello\n")
        for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.com"],
                     ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "init"]):
            subprocess.run(["git", "-C", self.git_root, *args], check=True)
        os.environ["LJS_CACHE_DIR"] = os.path.join(self.tmp, "cache")
        self.ljs("init")

    def write(self, rel, text):
        p = os.path.join(self.root, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)

    def ljs(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = ljs.main(["--repo", self.root, *args])
        return rc, out.getvalue() + err.getvalue()

    def ok(self, *args):
        rc, out = self.ljs(*args)
        assert rc == 0, f"ljs {' '.join(args)} failed:\n{out}"
        return out

    def feature(self, fid="f1"):
        with open(os.path.join(self.root, ".ljs", "features.json")) as f:
            return next(x for x in json.load(f)["features"] if x["id"] == fid)

    def close(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class Base(unittest.TestCase):
    ladder = LADDER
    sub = ""

    def setUp(self):
        self.r = Repo(self.ladder, self.sub)
        self.addCleanup(self.r.close)
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")

    def review_all(self):
        for role in ("qa", "reviewer"):
            self.r.ok("role", "start", "f1", role)
            self.r.ok("review", "f1", "--by", role, "--verdict", "approve")


class TestEvidenceAndPass(Base):
    def test_run_writes_evidence_bound_to_tree(self):
        self.r.ok("run", "f1", "S1")
        fp = ljs.fingerprint(self.r.root)
        ev = self.r.feature()["evidence"]
        self.assertEqual(len(ev), 1)
        self.assertRegex(ev[0], r"^\d{4}-\d{2}-\d{2}: S1 " + re.escape(FILE_EXISTS_MAIN) + r" — exit 0 @ \w+ tree:" + fp + "$")

    def test_failed_run_writes_no_evidence(self):
        os.remove(os.path.join(self.r.root, "main.txt"))
        rc, _ = self.r.ljs("run", "f1", "S1")
        self.assertEqual(rc, 1)
        self.assertEqual(self.r.feature()["evidence"], [])

    def test_pass_happy_path(self):
        self.r.ok("verify", "f1")
        self.review_all()
        self.r.ok("pass", "f1")
        self.assertEqual(self.r.feature()["status"], "passing")

    def test_pass_rejects_when_tree_changed_after_evidence(self):
        self.r.ok("verify", "f1")
        self.review_all()
        self.r.write("main.txt", "changed\n")
        rc, out = self.r.ljs("pass", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("no evidence on current tree", out)
        self.assertIn("approved an older tree", out)
        self.assertEqual(self.r.feature()["status"], "in_progress")

    def test_run_that_changes_tree_records_no_evidence(self):
        rc, out = self.r.ljs("run", "f1", "S1", "--cmd", touch("build.out"))
        self.assertEqual(rc, 1)
        self.assertIn("changed the tree while running", out)
        self.assertIn("build.out", out)
        self.assertEqual(self.r.feature()["evidence"], [])

    def test_ignored_outputs_do_not_change_tree(self):
        self.r.write(".gitignore", "build.out\n")
        subprocess.run(["git", "-C", self.r.root, "add", ".gitignore"], check=True)
        subprocess.run(["git", "-C", self.r.root, "commit", "-qm", "ignore"], check=True)
        self.r.ok("run", "f1", "S1", "--cmd", touch("build.out"))

    def test_untracked_file_changes_tree(self):
        before = ljs.fingerprint(self.r.root)
        self.r.write("new.txt", "x")
        self.assertNotEqual(before, ljs.fingerprint(self.r.root))

    def test_state_files_do_not_change_tree(self):
        before = ljs.fingerprint(self.r.root)
        self.r.ok("run", "f1", "S1")
        self.r.write(".ljs/archive/features-2026-Q1.json", "{}")
        self.assertEqual(before, ljs.fingerprint(self.r.root))

    def test_pass_requires_both_reviews(self):
        self.r.ok("verify", "f1")
        rc, out = self.r.ljs("pass", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("qa approval missing", out)
        self.assertIn("reviewer approval missing", out)

    def test_changes_verdict_blocks_pass(self):
        self.r.ok("verify", "f1")
        self.review_all()
        self.r.ok("role", "start", "f1", "reviewer")
        self.r.ok("review", "f1", "--by", "reviewer", "--verdict", "changes")
        rc, out = self.r.ljs("pass", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("reviewer approval missing", out)


class TestRoleFingerprint(Base):
    def test_review_without_role_start_is_rejected(self):
        rc, out = self.r.ljs("review", "f1", "--by", "qa", "--verdict", "approve")
        self.assertEqual(rc, 1)
        self.assertIn("role start", out)

    def test_review_rejected_when_role_edited_tree(self):
        self.r.ok("role", "start", "f1", "qa")
        self.r.write("main.txt", "qa touched this\n")
        rc, out = self.r.ljs("review", "f1", "--by", "qa", "--verdict", "approve")
        self.assertEqual(rc, 1)
        self.assertIn("tree changed while qa was running", out)
        self.assertEqual(self.r.feature().get("reviews"), [])

    def test_pass_rejects_review_without_role_tree(self):
        self.r.ok("verify", "f1")
        self.review_all()
        p = os.path.join(self.r.root, ".ljs", "features.json")
        with open(p) as f:
            data = json.load(f)
        for r in data["features"][0]["reviews"]:
            r.pop("role_tree")
        with open(p, "w") as f:
            json.dump(data, f)
        rc, out = self.r.ljs("pass", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("tree changed while qa was running", out)

    def test_unknown_role_rejected(self):
        rc, out = self.r.ljs("role", "start", "f1", "coder")
        self.assertEqual(rc, 1)
        self.assertIn("unknown role", out)


class TestFindings(Base):
    ladder = {
        "version": 1,
        "layers": {"S3": {"run": [CAT_LINT], "mode": "no-new-findings"}},
    }

    def setUp(self):
        super().setUp()
        self.r.write("lint.out", "a.go:3:1: unused variable x1\n")
        self.r.ok("baseline")

    def test_preexisting_finding_passes(self):
        self.r.write("lint.out", "a.go:9:1: unused variable x7\n")
        out = self.r.ok("run", "f1", "S3")
        self.assertIn("PASS 0 new findings", out)

    def test_new_finding_fails(self):
        self.r.write("lint.out", "a.go:3:1: unused variable x1\nb.go:1: shadowed err\n")
        rc, out = self.r.ljs("run", "f1", "S3")
        self.assertEqual(rc, 1)
        self.assertIn("+ b.go: shadowed err", out)
        self.assertIn("1 new finding(s)", out)

    def test_nonzero_exit_without_findings_is_tool_error(self):
        self.r.write("lint.out", "panic: config not found\n")
        rc, out = self.r.ljs("run", "f1", "S3")
        self.assertEqual(rc, 1)
        self.assertIn("tool error", out)


class TestNoBaseline(Base):
    ladder = TestFindings.ladder

    def test_findings_layer_without_baseline_fails(self):
        if os.path.exists(ljs.baseline_path(self.r.root)):
            os.remove(ljs.baseline_path(self.r.root))
        self.r.write("lint.out", "")
        rc, out = self.r.ljs("run", "f1", "S3")
        self.assertEqual(rc, 1)
        self.assertIn("no baseline", out)


class TestStartBaseline(unittest.TestCase):
    ladder = TestFindings.ladder

    def setUp(self):
        self.r = Repo(self.ladder)
        self.addCleanup(self.r.close)
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")

    def test_start_records_missing_baseline(self):
        self.r.write("lint.out", "a.go:3:1: unused variable x1\n")
        out = self.r.ok("start", "f1")
        self.assertIn("1 pre-existing finding", out)
        self.assertIsNotNone(ljs.load_baseline(self.r.root))
        self.r.ok("run", "f1", "S3")

    def test_start_survives_baseline_tool_error(self):
        self.r.write("lint.out", "panic: config not found\n")
        out = self.r.ok("start", "f1")
        self.assertIn("baseline failed", out)
        self.assertIsNone(ljs.load_baseline(self.r.root))
        self.assertEqual(self.r.feature("f1")["status"], "in_progress")


class TestLayerName(Base):
    ladder = {"version": 1, "layers": {
        "S1": {"name": "build", "run": ["echo a-very-long-command"]},
        "S2": {"name": "vet", "run": [TRUE, TRUE]},
    }}

    def test_name_replaces_command_in_output_and_evidence(self):
        out = self.r.ok("run", "f1", "S1")
        self.assertIn("S1 build — exit 0", out)
        ev = self.r.feature("f1")["evidence"]
        self.assertIn(" S1 build — exit 0 ", ev[-1])
        self.assertNotIn("a-very-long-command", ev[-1])
        self.r.ok("run", "f1", "S2")
        ev = self.r.feature("f1")["evidence"]
        self.assertIn(" S2 vet[0] ", ev[-2])
        self.assertIn(" S2 vet[1] ", ev[-1])

    def test_cmd_override_keeps_raw_command(self):
        self.r.ok("run", "f1", "S1", "--cmd", "echo override")
        self.assertIn("S1 echo override", self.r.feature("f1")["evidence"][-1])

    def test_bad_name_is_invalid(self):
        for bad in ("", "a\nb", 3):
            lad = {"version": 1, "layers": {"S1": {"name": bad, "run": [TRUE]}}}
            self.assertTrue(any(".name" in e for e in ljs.validate_ladder(lad)), bad)


class TestEvidenceDedupe(Base):
    def test_rerun_on_same_tree_replaces_line(self):
        self.r.ok("run", "f1", "S1")
        self.r.ok("run", "f1", "S1")
        self.r.ok("run", "f1", "B1")
        fp = ljs.fingerprint(self.r.root)
        ev = [e for e in self.r.feature("f1")["evidence"] if e.endswith("tree:" + fp)]
        self.assertEqual([ljs.EVID_LAYER.match(e).group(1) for e in ev], ["S1", "B1"])

    def test_other_tree_evidence_kept(self):
        self.r.ok("run", "f1", "S1")
        self.r.write("main.txt", "changed\n")
        self.r.ok("run", "f1", "S1")
        self.assertEqual(len(self.r.feature("f1")["evidence"]), 2)


class TestFlakyAndCoverage(Base):
    ladder = {
        "version": 1,
        "layers": {
            "B1": {"run": [COUNTER]},
            "B2": {"run": ["echo 'coverage: 50.0% of statements'"], "coverage": {"parser": "go-cover", "bar": 80}},
            "S1": {"run": [FALSE]},
        },
    }

    def setUp(self):
        super().setUp()
        os.environ["LJS_COUNTER"] = os.path.join(self.r.tmp, "counter")
        self.addCleanup(os.environ.pop, "LJS_COUNTER", None)

    def test_b_layer_flake_is_reported_not_passed(self):
        rc, out = self.r.ljs("run", "f1", "B1")
        self.assertEqual(rc, 1)
        self.assertIn("FLAKY exit 1 then [0", out)
        self.assertEqual(self.r.feature()["evidence"], [])

    def test_s_layer_is_not_retried(self):
        rc, out = self.r.ljs("run", "f1", "S1")
        self.assertEqual(rc, 1)
        self.assertNotIn("FLAKY", out)

    def test_coverage_below_bar_fails(self):
        os.remove(ljs.baseline_path(self.r.root))
        rc, out = self.r.ljs("run", "f1", "B2")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL coverage 50.0% < 80", out)


class TestWhen(Base):
    ladder = {
        "version": 1,
        "layers": {
            "S1": {"run": [TRUE]},
            "A3": {"run": [FALSE], "when": {"paths": ["internal/auth/**"]}},
        },
    }

    def test_skip_is_recorded_as_evidence(self):
        self.r.ok("run", "f1", "A3")
        ev = self.r.feature()["evidence"]
        self.assertEqual(len(ev), 1)
        self.assertIn("A3 skipped:no-matching-paths", ev[0])

    def test_matching_change_runs_layer(self):
        self.r.write("internal/auth/session.go", "package auth\n")
        rc, out = self.r.ljs("run", "f1", "A3")
        self.assertEqual(rc, 1)
        self.assertIn("FAIL exit 1", out)

    def test_verify_counts_skip_toward_pass(self):
        self.r.ok("verify", "f1")
        self.review_all()
        self.r.ok("pass", "f1")


class TestVerifyFailFast(Base):
    ladder = {"version": 1, "layers": {"S1": {"run": [FALSE]}, "B1": {"run": [touch("ran")]}}}

    def test_stops_at_first_failure(self):
        rc, out = self.r.ljs("verify", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("stopped at S1", out)
        self.assertFalse(os.path.exists(os.path.join(self.r.root, "ran")))


class TestAttempts(Base):
    def attempt(self, what):
        return self.r.ljs("attempt", "f1", "B1", "--what-failed", "x", "--why", "y", "--what-changed", what)

    def test_same_hypothesis_rejected(self):
        self.assertEqual(self.attempt("fix nil map")[0], 0)
        self.r.ok("outcome", "f1", "failed")
        rc, out = self.attempt("Fix nil map ")
        self.assertEqual(rc, 1)
        self.assertIn("same hypothesis", out)

    def test_budget_exhausted_after_max_attempts(self):
        for i in range(3):
            self.assertEqual(self.attempt(f"try {i}")[0], 0)
            self.r.ok("outcome", "f1", "failed")
        rc, out = self.attempt("try 4")
        self.assertEqual(rc, 1)
        self.assertIn("budget exhausted (3", out)

    def test_flaky_does_not_use_budget(self):
        for i in range(3):
            self.attempt(f"flake {i}")
            self.r.ok("outcome", "f1", "flaky")
        self.assertEqual(self.attempt("real fix")[0], 0)

    def test_pending_attempt_blocks_new_one_and_pass(self):
        self.attempt("a")
        rc, out = self.attempt("b")
        self.assertEqual(rc, 1)
        self.assertIn("still pending", out)
        rc, out = self.r.ljs("pass", "f1")
        self.assertIn("pending attempt open", out)

    def test_block_closes_pending(self):
        self.attempt("a")
        self.r.ok("block", "f1", "--what-failed", "x", "--why", "y", "--tried", "a",
                  "--next", "ask", "--route", "user-decision")
        f = self.r.feature()
        self.assertEqual(f["status"], "blocked")
        self.assertEqual(f["attempts"][-1]["outcome"], "failed")
        self.assertEqual(f["blocker"]["route"], "user-decision")


class TestLifecycle(Base):
    def test_single_active_feature(self):
        self.r.ok("add", "f2", "--title", "t", "--behavior", "b")
        rc, out = self.r.ljs("start", "f2")
        self.assertEqual(rc, 1)
        self.assertIn("already in_progress: f1", out)
        self.r.ok("park", "f1", "--reason", "later")
        self.r.ok("start", "f2")

    def test_add_rejects_unknown_layer_and_dependency(self):
        rc, out = self.r.ljs("add", "f3", "--title", "t", "--behavior", "b", "--verify", "Z9")
        self.assertEqual(rc, 1)
        rc, out = self.r.ljs("add", "f3", "--title", "t", "--behavior", "b", "--depends", "nope")
        self.assertIn("unknown dependencies", out)

    def test_context_lists_pass_problems(self):
        out = self.r.ok("context", "f1")
        view = json.loads(out)
        self.assertEqual(view["in_progress"], ["f1"])
        self.assertTrue(any("no evidence" in p for p in view["feature"]["pass_problems"]))

    def test_archive_moves_old_passing_features(self):
        self.r.ok("verify", "f1")
        self.review_all()
        self.r.ok("pass", "f1")
        p = os.path.join(self.r.root, ".ljs", "features.json")
        with open(p) as f:
            data = json.load(f)
        data["features"][0]["passed_at"] = "2020-01-15"
        with open(p, "w") as f:
            json.dump(data, f)
        self.r.ok("archive")
        with open(p) as f:
            self.assertEqual(json.load(f)["features"], [])
        self.assertTrue(os.path.isfile(os.path.join(self.r.root, ".ljs", "archive", "features-2020-Q1.json")))


class TestSubproject(Base):
    sub = "services/api"

    def test_root_found_from_nested_dir_and_tree_scoped(self):
        nested = os.path.join(self.r.root, "pkg")
        os.makedirs(nested)
        self.assertEqual(ljs.find_root(nested), self.r.root)
        before = ljs.fingerprint(self.r.root)
        with open(os.path.join(self.r.git_root, "sibling.txt"), "w") as f:
            f.write("outside the sub-project")
        self.assertEqual(before, ljs.fingerprint(self.r.root))
        self.r.write("x.txt", "inside")
        self.assertNotEqual(before, ljs.fingerprint(self.r.root))


class TestUnits(unittest.TestCase):
    def test_glob(self):
        cases = [
            ("internal/auth/**", "internal/auth/a/b.go", True),
            ("internal/auth/**", "internal/authz/x.go", False),
            ("**/.env", ".env", True),
            ("**/.env", "a/b/.env", True),
            ("*.pem", "a/key.pem", False),
            ("**/*.pem", "a/key.pem", True),
            ("src/?.ts", "src/a.ts", True),
        ]
        for pat, path, want in cases:
            self.assertEqual(ljs.matches_any(path, [pat]), want, (pat, path))

    def test_parse_lines_normalizes_digits_and_prefix(self):
        got = ljs.parse_lines("./a/b.go:12:3: line too long (130 > 120)\nnoise\n")
        self.assertEqual(got, {"a/b.go: line too long (N > N)"})

    def test_parse_sarif(self):
        doc = {"runs": [{"results": [{"ruleId": "R1", "message": {"text": "bad 42"},
                                      "locations": [{"physicalLocation": {"artifactLocation": {"uri": "src/x.ts"}}}]}]}]}
        self.assertEqual(ljs.parse_sarif("warn\n" + json.dumps(doc)), {"src/x.ts: R1 bad N"})
        self.assertEqual(ljs.parse_sarif("not json"), set())

    def test_validate_ladder(self):
        self.assertEqual(ljs.validate_ladder(LADDER), [])
        bad = {"version": 2, "layers": {"X1": {"run": []}, "B1": {"run": ["x"], "mode": "nope",
                                                                  "when": "touches"}},
               "default_verify": ["A9"]}
        errs = "\n".join(ljs.validate_ladder(bad))
        for want in ("newer than this lj-stack", "layers.X1", "layers.X1.run", "layers.B1.mode",
                     "layers.B1.when", "unknown layers: A9"):
            self.assertIn(want, errs)

    def test_schema_files_are_valid_json(self):
        for name in ("ladder", "features"):
            with open(os.path.join(HERE, "..", "core", "schema", f"{name}.schema.json")) as f:
                self.assertEqual(json.load(f)["$schema"], "https://json-schema.org/draft/2020-12/schema")


if __name__ == "__main__":
    unittest.main()
