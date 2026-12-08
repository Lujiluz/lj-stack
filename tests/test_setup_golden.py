import json
import os
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLD = os.path.join(os.path.dirname(os.path.abspath(__file__)), "golden")
LJS = os.path.join(ROOT, "core", "ljs.py")

FILES = {
    "go.mod": "module x\n\ngo 1.26\n",
    "Makefile": "build:\n\tgo build\nlint:\n\techo lint\ntest:\n\tgo test\nvuln:\n\techo\n",
    "sqlc.yaml": "version: 2\n",
    "CLAUDE.md": "# Rules\n\n- Never edit generated code\n",
}


class GoGolden(unittest.TestCase):
    """The Go plan and detect output must stay byte-identical across pack-schema changes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self.tmp.name, "goldrepo")
        os.makedirs(self.repo)
        for name, text in FILES.items():
            with open(os.path.join(self.repo, name), "w") as fh:
                fh.write(text)
        self.env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", LJS_CONFIG_DIR=self.tmp.name + "/cfg",
                        LJS_CACHE_DIR=self.tmp.name + "/cache")

    def tearDown(self):
        self.tmp.cleanup()

    def run_ljs(self, *args):
        r = subprocess.run([sys.executable, LJS, "--repo", self.repo, "setup", *args],
                           capture_output=True, text=True, env=self.env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def gold(self, name):
        with open(os.path.join(GOLD, name)) as fh:
            return fh.read()

    def test_plan_json(self):
        self.assertEqual(self.run_ljs("plan", "--json"), self.gold("go_plan.json"))

    def test_plan_text(self):
        self.assertEqual(self.run_ljs("plan"), self.gold("go_plan.txt"))

    def test_detect_json(self):
        got = self.run_ljs("detect", "--json").replace(json.dumps(self.repo)[1:-1], "@ROOT@")
        self.assertEqual(got, self.gold("go_detect.json"))


if __name__ == "__main__":
    unittest.main()
