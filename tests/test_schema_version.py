import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))
from test_ljs import LADDER, Repo  # noqa: E402
import ljs  # noqa: E402
import ljs_doctor  # noqa: E402

ROOT = os.path.join(HERE, "..")


class Versioned(unittest.TestCase):
    def setUp(self):
        self.r = Repo(LADDER)
        self.addCleanup(self.r.close)

    def set_version(self, fname, ver):
        p = os.path.join(self.r.root, ".ljs", fname)
        with open(p) as f:
            d = json.load(f)
        if ver is None:
            d.pop("version")
        else:
            d["version"] = ver
        with open(p, "w") as f:
            json.dump(d, f)

    def doctor(self):
        return {c["check"]: c for c in ljs_doctor.checks(self.r.root)}


class LoadMessages(Versioned):
    def test_ladder_older(self):
        self.set_version("ladder.json", 0)
        rc, out = self.r.ljs("verify", "f1")
        self.assertEqual(rc, 1)
        self.assertIn("ladder.json is schema v0, this lj-stack needs v1: run 'ljs migrate'", out)

    def test_ladder_newer(self):
        self.set_version("ladder.json", 2)
        rc, out = self.r.ljs("check")
        self.assertEqual(rc, 1)
        self.assertIn("ladder.json is schema v2, newer than this lj-stack (v1): update lj-stack", out)

    def test_ladder_missing_or_not_int(self):
        for bad in (None, "1", True):
            self.set_version("ladder.json", bad)
            with self.assertRaises(ljs.LjsError) as cm:
                ljs.load_ladder(self.r.root)
            self.assertIn("missing schema version", str(cm.exception))

    def test_features_older_and_newer(self):
        self.set_version("features.json", 0)
        with self.assertRaises(ljs.LjsError) as cm:
            ljs.load(self.r.root)
        self.assertIn("features.json is schema v0, this lj-stack needs v1: run 'ljs migrate'", str(cm.exception))
        self.set_version("features.json", 2)
        with self.assertRaises(ljs.LjsError) as cm:
            ljs.load(self.r.root)
        self.assertIn("newer than this lj-stack (v1): update lj-stack", str(cm.exception))

    def test_write_command_refuses_wrong_schema(self):
        self.set_version("features.json", 2)
        rc, _ = self.r.ljs("add", "f2", "--title", "t", "--behavior", "b")
        self.assertEqual(rc, 1)


class DoctorVersion(Versioned):
    def test_version_line_first_and_ok(self):
        checks = ljs_doctor.checks(self.r.root)
        self.assertEqual(checks[0]["check"], "version")
        self.assertEqual(checks[0]["status"], ljs_doctor.OK)
        self.assertTrue(checks[0]["message"].startswith("lj-stack "))

    def test_schema_mismatch_fails(self):
        self.set_version("ladder.json", 0)
        c = self.doctor()["ladder"]
        self.assertEqual(c["status"], ljs_doctor.FAIL)
        self.assertIn("run 'ljs migrate'", c["message"])
        self.set_version("ladder.json", 1)
        self.set_version("features.json", 2)
        c = self.doctor()["features.json"]
        self.assertEqual(c["status"], ljs_doctor.FAIL)
        self.assertIn("update lj-stack", c["message"])

    def test_unknown_keys_warn_only(self):
        p = os.path.join(self.r.root, ".ljs", "ladder.json")
        with open(p) as f:
            d = json.load(f)
        d["future_top"] = 1
        d["layers"]["S1"]["future_layer_key"] = 2
        with open(p, "w") as f:
            json.dump(d, f)
        checks = ljs_doctor.checks(self.r.root)
        warns = [c["message"] for c in checks if c["check"] == "unknown key"]
        self.assertEqual(len(warns), 2)
        self.assertTrue(any("'future_top' in ladder" in m for m in warns))
        self.assertTrue(any("'future_layer_key' in layer S1" in m for m in warns))
        self.assertTrue(all(c["status"] == ljs_doctor.WARN for c in checks if c["check"] == "unknown key"))
        self.assertEqual(self.doctor()["ladder"]["status"], ljs_doctor.OK)

    def test_known_keys_do_not_warn(self):
        self.assertFalse([c for c in ljs_doctor.checks(self.r.root) if c["check"] == "unknown key"])


class VersionFlag(unittest.TestCase):
    def test_dist_wrappers_print_version(self):
        with open(os.path.join(ROOT, "adapters", "common.py")) as f:
            want = next(l.split('"')[1] for l in f if l.startswith("VERSION ="))
        for rel in ("dist/claude/bin/ljs", "dist/opencode/bin/ljs"):
            r = subprocess.run([os.path.join(ROOT, rel), "--version"], capture_output=True, text=True, timeout=60)
            self.assertEqual((r.returncode, r.stdout.strip()), (0, "lj-stack " + want), rel)

    def test_source_run_is_unknown(self):
        r = subprocess.run([sys.executable, os.path.join(ROOT, "core", "ljs.py"), "--version"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), "lj-stack (unknown)")


if __name__ == "__main__":
    unittest.main()
