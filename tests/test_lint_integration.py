import os
import shutil
import subprocess
import sys
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_ljs import Repo  # noqa: E402
from test_lint_cli import BASE, ladder  # noqa: E402

ON = os.environ.get("LJS_INTEGRATION") == "1"


def sh(cwd, cmd):
    return subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=600)


@unittest.skipUnless(ON, "set LJS_INTEGRATION=1 (make test-integration): needs network")
class GoScaffold(unittest.TestCase):
    @unittest.skipUnless(shutil.which("go"), "needs go")
    def test_new_then_red(self):
        r = Repo(BASE)
        self.addCleanup(r.close)
        r.write("go.mod", "module example.com/m\n\ngo 1.22\n")
        r.ok("lint", "new", "no-panic", "--engine", "golangci-analyzer", "--desc", "no panic")
        d = os.path.join(r.root, "tools", "lint")
        p = sh(d, "go get github.com/golangci/plugin-module-register golang.org/x/tools && go mod tidy")
        self.assertEqual(p.returncode, 0, p.stderr)
        r.ok("lint", "test", "no-panic", "--expect-red")
        self.assertIn("red", ladder(r)["lint_rules"][0]["proof"])


@unittest.skipUnless(ON, "set LJS_INTEGRATION=1 (make test-integration): needs network")
class EslintScaffold(unittest.TestCase):
    @unittest.skipUnless(shutil.which("npm"), "needs npm")
    def test_new_then_red(self):
        r = Repo(BASE)
        self.addCleanup(r.close)
        r.write("package.json", '{"name":"t","private":true}\n')
        p = sh(r.root, "npm install --no-audit --no-fund -D eslint@9 vitest")
        self.assertEqual(p.returncode, 0, p.stderr)
        r.ok("lint", "new", "no-foo", "--engine", "eslint-rule", "--desc", "no foo")
        r.ok("lint", "test", "no-foo", "--expect-red")
        self.assertIn("red", ladder(r)["lint_rules"][0]["proof"])


if __name__ == "__main__":
    unittest.main()
