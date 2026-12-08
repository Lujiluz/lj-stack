import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))
from test_ljs import Repo  # noqa: E402
import ljs  # noqa: E402

SK = ".claude/skills/formal-x"
SKILL_MD = "---\nname: formal-x\ndescription: d\n---\nbody\n"
SCRIPT = ('#!/bin/sh\ncd "$(dirname "$0")/.." || exit 2\n'
          'if grep -q GOOD model/m.txt; then echo ok > "$LJS_EVIDENCE/summary.txt"; exit 0; fi\n'
          'echo "Invariant NoLost is violated"; exit 12\n')
CHECK = {"id": "no-lost", "property": "no lost update", "tool": "tlc", "covers": ["lib/*.txt"],
         "break": "breaks/b.patch", "red_pattern": "Invariant NoLost is violated"}


def ladder(**extra):
    layer = {"run": [SK + "/scripts/formal.sh all"], "skill": SK}
    layer.update(extra)
    return {"version": 1, "layers": {"S1": {"run": ["true"]}, "A3": layer}, "default_verify": ["S1"]}


class FormalBase(unittest.TestCase):
    def setUp(self):
        self.r = Repo(ladder())
        self.addCleanup(self.r.close)
        r = self.r
        r.write(SK + "/SKILL.md", SKILL_MD)
        r.write(SK + "/scripts/formal.sh", SCRIPT)
        os.chmod(os.path.join(r.root, SK, "scripts", "formal.sh"), 0o755)
        r.write(SK + "/model/m.txt", "GOOD\n")
        r.write("lib/a.txt", "one\n")
        self.make_patch("b.patch", SK + "/model/m.txt", "GOOD\n", "BAD\n")
        self.commit()

    def commit(self):
        g = self.r.git_root
        subprocess.run(["git", "-C", g, "add", "-A"], check=True)
        subprocess.run(["git", "-C", g, "commit", "-qm", "x"], check=True)

    def make_patch(self, name, rel, old, new):
        text = (f"--- a/{rel}\n+++ b/{rel}\n@@ -1 +1 @@\n-{old.strip()}\n+{new.strip()}\n")
        self.r.write(rel, old)
        self.r.write(SK + "/breaks/" + name, text)

    def register(self, **over):
        c = dict(CHECK)
        c.update(over)
        self.r.write("c.json", json.dumps(c))
        return self.r.ljs("formal", "register", "A3", "--from", os.path.join(self.r.root, "c.json"))

    def check(self, cid="no-lost"):
        with open(os.path.join(self.r.root, ".ljs", "ladder.json")) as f:
            lad = json.load(f)
        return next(c for c in lad["layers"]["A3"]["formal"]["checks"] if c["id"] == cid)


class Validate(unittest.TestCase):
    def errs(self, formal, skill=True):
        spec = {"run": ["true"], "formal": formal}
        if skill:
            spec["skill"] = SK
        return ljs.validate_ladder({"version": 1, "layers": {"A3": spec}})

    def test_valid(self):
        self.assertEqual(self.errs({"checks": [dict(CHECK)]}), [])

    def test_needs_skill(self):
        self.assertTrue(self.errs({"checks": [dict(CHECK)]}, skill=False))

    def test_bad_shapes(self):
        self.assertTrue(self.errs({"checks": []}))
        self.assertTrue(self.errs({"checks": [dict(CHECK, id="Bad Id")]}))
        self.assertTrue(self.errs({"checks": [dict(CHECK), dict(CHECK)]}))
        self.assertTrue(self.errs({"checks": [dict(CHECK, covers=[])]}))
        self.assertTrue(self.errs({"checks": [dict(CHECK, red_pattern="")]}))
        self.assertTrue(self.errs({"checks": [dict(CHECK, **{"break": "/abs"})]}))
        self.assertTrue(self.errs({"checks": [dict(CHECK, proof={"red": 1})]}))


class Register(FormalBase):
    def test_new_check_gets_sync(self):
        rc, out = self.register()
        self.assertEqual(rc, 0, out)
        c = self.check()
        self.assertTrue(c["sync_commit"] and c["sync_hash"])
        self.assertNotIn("proof", c)

    def test_overwrite_keeps_sync_and_drops_proof(self):
        self.register()
        c = self.check()
        c["proof"] = {"red": "d @a", "green": "d @a"}
        lad = json.load(open(os.path.join(self.r.root, ".ljs", "ladder.json")))
        lad["layers"]["A3"]["formal"]["checks"][0] = c
        self.r.write(".ljs/ladder.json", json.dumps(lad))
        old = c["sync_hash"]
        self.r.write("lib/a.txt", "two\n")
        self.register(property="changed")
        n = self.check()
        self.assertEqual(n["sync_hash"], old)
        self.assertNotIn("proof", n)
        self.assertEqual(n["property"], "changed")

    def test_invalid_check_rejected(self):
        rc, _ = self.register(covers=[])
        self.assertNotEqual(rc, 0)


class Prove(FormalBase):
    def test_prove_red_green(self):
        self.register()
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertEqual(rc, 0, out)
        self.assertIn("proof", self.check())
        self.assertRegex(self.check()["proof"]["red"], r"^\d{4}-\d{2}-\d{2} @\w+$")

    def test_red_evidence_kept(self):
        self.r.write(SK + "/scripts/formal.sh", SCRIPT.replace(
            'echo "Invariant NoLost', 'echo trace > "$LJS_EVIDENCE/trace.txt"; echo "Invariant NoLost'))
        self.commit()
        self.register()
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertEqual(rc, 0, out)
        d = os.path.join(ljs.cache_dir(self.r.root), "formal-A3-no-lost-red")
        self.assertIn(d, out)
        self.assertTrue(os.path.isfile(os.path.join(d, "trace.txt")))
        self.assertTrue(os.path.isfile(d + ".log"))

    def test_break_not_applying(self):
        self.register()
        self.r.write(SK + "/model/m.txt", "GOOD changed\n")
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertNotEqual(rc, 0)
        self.assertIn("break no longer applies", out)

    def test_exit_zero_on_broken_variant(self):
        self.r.write(SK + "/model/m.txt", "GOOD\n")
        self.r.write(SK + "/breaks/b.patch",
                     f"--- a/{SK}/model/m.txt\n+++ b/{SK}/model/m.txt\n@@ -1 +1,2 @@\n GOOD\n+more\n")
        self.register()
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertNotEqual(rc, 0)
        self.assertIn("cannot fail", out)

    def test_wrong_pattern(self):
        self.register(red_pattern="something else entirely")
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertNotEqual(rc, 0)
        self.assertIn("another reason", out)

    def test_green_failing(self):
        self.r.write(SK + "/model/m.txt", "BAD\n")
        self.r.write(SK + "/breaks/b.patch",
                     f"--- a/{SK}/model/m.txt\n+++ b/{SK}/model/m.txt\n@@ -1 +1 @@\n-BAD\n+WORSE\n")
        self.register()
        rc, out = self.r.ljs("formal", "prove", "A3", "no-lost")
        self.assertNotEqual(rc, 0)
        self.assertIn("green failed", out)


class Bookkeeping(FormalBase):
    def write_ladder(self, edit):
        p = os.path.join(self.r.root, ".ljs", "ladder.json")
        with open(p) as f:
            lad = json.load(f)
        edit(lad["layers"]["A3"]["formal"]["checks"][0])
        self.r.write(".ljs/ladder.json", json.dumps(lad))

    def test_prove_and_stamp_do_not_fail_check(self):
        self.register()
        self.commit()
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")
        self.r.ok("formal", "prove", "A3", "no-lost")
        self.assertIn("proof", self.check())
        rc, out = self.r.ljs("check")
        self.assertNotIn("gate file", out)

    def test_bookkeeping_edit_is_not_weakening(self):
        self.register()
        self.commit()
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")
        self.write_ladder(lambda c: c.update(proof={"red": "x", "green": "x"}, sync_commit="abc", sync_hash="sha256:0"))
        rc, out = self.r.ljs("check")
        self.assertNotIn("gate file .ljs/ladder.json", out)

    def test_bookkeeping_plus_real_change_is_weakening(self):
        self.register()
        self.commit()
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")
        self.write_ladder(lambda c: c.update(proof={"red": "x", "green": "x"}, covers=["nothing/*"]))
        rc, out = self.r.ljs("check")
        self.assertIn("gate file .ljs/ladder.json modified", out)

    def test_red_pattern_change_is_weakening(self):
        self.register()
        self.commit()
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")
        self.write_ladder(lambda c: c.update(red_pattern="."))
        rc, out = self.r.ljs("check")
        self.assertIn("gate file .ljs/ladder.json modified", out)


class DoctorHint(FormalBase):
    def formal_lines(self):
        rc, out = self.r.ljs("doctor", "--json")
        data, _ = json.JSONDecoder().raw_decode(out[out.index("["):])
        return rc, [x for x in data if x["check"].startswith("formal")]

    def test_hint_when_no_checks(self):
        rc, lines = self.formal_lines()
        self.assertEqual(lines[0]["status"], "info")
        self.assertIn("/init-formal-verification-ladder", lines[0]["message"])
        rc, out = self.r.ljs("doctor")
        self.assertNotIn("failed", out.split("doctor:")[0])
        self.assertIn("doctor: 0 failed", out)

    def test_declined_wording(self):
        self.r.ok("setup", "apply", "--decline", "formal")
        rc, lines = self.formal_lines()
        self.assertEqual(rc, 0)
        self.assertEqual([x["status"] for x in lines], ["info"])
        self.assertIn("declined in setup", lines[0]["message"])
        self.assertIn("/init-formal-verification-ladder", lines[0]["message"])

    def test_no_hint_with_checks(self):
        self.register()
        rc, lines = self.formal_lines()
        self.assertFalse([x for x in lines if x["status"] == "info"])


class StampAndStale(FormalBase):
    def start(self):
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")

    def feature_green(self):
        self.start()
        self.r.ok("run", "f1", "A3")

    def test_stale_warning_and_stamp(self):
        self.register()
        rc, out = self.r.ljs("check")
        self.assertNotIn("is stale", out)
        self.r.write("lib/a.txt", "two\n")
        rc, out = self.r.ljs("check")
        self.assertIn("formal A3/no-lost is stale", out)
        rc, out = self.r.ljs("formal", "stamp", "A3", "no-lost")
        self.assertNotEqual(rc, 0)
        self.assertIn("no green evidence", out)
        self.feature_green()
        self.r.ok("formal", "stamp", "A3", "no-lost")
        rc, out = self.r.ljs("check")
        self.assertNotIn("is stale", out)

    def test_uncovered_change_is_not_stale(self):
        self.register()
        self.r.write("other.txt", "x\n")
        rc, out = self.r.ljs("check")
        self.assertNotIn("is stale", out)

    def test_status_json(self):
        self.register()
        rc, out = self.r.ljs("formal", "status", "--json")
        self.assertEqual(rc, 0, out)
        rows = json.loads(out)
        self.assertEqual(rows[0]["id"], "no-lost")

    def test_default_when_from_covers(self):
        self.register()
        self.start()
        self.r.write("unrelated.txt", "x\n")
        out = self.r.ok("run", "f1", "A3")
        self.assertIn("skipped", out)
        self.r.write("lib/a.txt", "changed\n")
        out = self.r.ok("run", "f1", "A3")
        self.assertNotIn("skipped", out)

    def test_doctor_lines(self):
        self.register()
        rc, out = self.r.ljs("doctor", "--json")
        data, _ = json.JSONDecoder().raw_decode(out[out.index("["):])
        lines = [x for x in data if x["check"].startswith("formal")]
        self.assertTrue(lines)
        self.assertTrue(any(x["status"] == "warn" and "proof" in x["message"] for x in lines), lines)
        self.r.ok("formal", "prove", "A3", "no-lost")
        rc, out = self.r.ljs("doctor", "--json")
        data, _ = json.JSONDecoder().raw_decode(out[out.index("["):])
        lines = [x for x in data if x["check"].startswith("formal")]
        self.assertTrue(all(x["status"] == "ok" for x in lines), lines)


@unittest.skipUnless(shutil.which("java") and os.environ.get("TLA2TOOLS_JAR"), "needs java and TLA2TOOLS_JAR")
class TlcIntegration(unittest.TestCase):
    def test_tlc_runs(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "T.tla"), "w") as f:
            f.write("---- MODULE T ----\nEXTENDS Naturals\nVARIABLE x\nInit == x = 0\n"
                    "Next == x' = 1 - x\nSpec == Init /\\ [][Next]_x\nInv == x \\in {0,1}\n====\n")
        with open(os.path.join(d, "T.cfg"), "w") as f:
            f.write("SPECIFICATION Spec\nINVARIANT Inv\n")
        r = subprocess.run(["java", "-jar", os.environ["TLA2TOOLS_JAR"], "-metadir", os.path.join(d, "m"),
                            "-config", "T.cfg", "T.tla"], cwd=d, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout)


if __name__ == "__main__":
    unittest.main()
