import glob
import os
import shutil
import subprocess
import unittest
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class GuardPlugin(unittest.TestCase):
    def test_node_suite(self):
        tests = sorted(glob.glob(os.path.join(ROOT, "tests", "opencode", "*.test.mjs")))
        self.assertTrue(tests)
        r = subprocess.run(["node", "--test"] + tests, cwd=ROOT, capture_output=True, text=True, timeout=300)
        self.assertEqual(r.returncode, 0, r.stdout[-3000:] + r.stderr[-1000:])


if __name__ == "__main__":
    unittest.main()
