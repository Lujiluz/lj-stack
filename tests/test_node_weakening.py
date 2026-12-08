import json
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

LADDER = {"version": 1, "packs": ["nextjs", "node-ts"], "layers": {"S1": {"run": [TRUE]}}}
SPEC = """import { it, expect } from 'vitest'

it('adds', () => {
  expect(1 + 1).toBe(2)
})

it('subtracts', () => {
  expect(2 - 1).toBe(1)
})
"""
PKG = {"name": "x", "scripts": {"lint": "eslint", "dev": "next dev"}}


class NodeWeakening(unittest.TestCase):
    def check(self):
        return self.r.ljs("check")

    def setUp(self):
        self.r = Repo(LADDER)
        self.addCleanup(self.r.close)
        self.r.write("src/a.test.ts", SPEC)
        self.r.write("src/a.ts", "export const a = 1\n")
        self.r.write("package.json", json.dumps(PKG, indent=2) + "\n")
        self.r.write("src/b.ts", "// eslint-disable-next-line x\nexport const b = 1\n")
        self.r.write("eslint.config.mjs", "export default []\n")
        self.r.write("src/__snapshots__/a.snap", "x\n")
        git(self.r, "add", "-A")
        git(self.r, "commit", "-qm", "node")
        self.r.ok("add", "f1", "--title", "t", "--behavior", "b")
        self.r.ok("start", "f1")

    def test_clean(self):
        rc, out = self.check()
        self.assertEqual(rc, 0, out)

    def test_skip_and_only_and_removed_test(self):
        self.r.write("src/a.test.ts", SPEC.replace("it('adds'", "it.skip('adds'"))
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("adds a test skip", out)
        self.r.write("src/a.test.ts", SPEC.replace("it('adds'", "it.only('adds'"))
        rc, out = self.check()
        self.assertIn("adds a test skip", out)

    def test_fewer_assertions_warns(self):
        self.r.write("src/a.test.ts", SPEC.split("it('subtracts'")[0] + "it('subtracts', () => {})\n")
        rc, out = self.check()
        self.assertIn("fewer assertions", out)

    def test_suppressions(self):
        cases = ["// eslint-disable-next-line no-console\nconsole.log(1)\n",
                 "/* eslint no-console: off */\n",
                 "// @ts-ignore\nconst x: number = 'a'\n"]
        for body in cases:
            self.r.write("src/a.ts", "export const a = 1\n" + body)
            rc, out = self.check()
            self.assertEqual(rc, 1, body)
            self.assertIn("weakening: src/a.ts adds", out)

    def test_as_any_only_warns(self):
        self.r.write("src/a.ts", "export const a = (1 as any)\n")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("as any", out)

    def test_existing_suppression_not_flagged(self):
        self.r.write("src/b.ts", "// eslint-disable-next-line x\nexport const b = 2\n")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)

    def test_gate_files(self):
        self.r.write("eslint.config.mjs", "export default [{rules: {}}]\n")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("gate file eslint.config.mjs modified", out)

    def test_gate_keys(self):
        pkg = json.loads(json.dumps(PKG))
        pkg["dependencies"] = {"react": "1"}
        self.r.write("package.json", json.dumps(pkg))
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        pkg["scripts"]["lint"] = "true"
        self.r.write("package.json", json.dumps(pkg))
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("changes scripts.lint", out)
        pkg["scripts"]["lint"] = "eslint"
        pkg["scripts"]["test"] = "vitest run"
        self.r.write("package.json", json.dumps(pkg))
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("adds scripts.test", out)

    def test_broken_package_json(self):
        self.r.write("package.json", "{ nope")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("not valid JSON", out)

    def test_ignore_build_errors(self):
        self.r.write("next.config.mjs", "export default { typescript: { ignoreBuildErrors: true } }\n")
        rc, out = self.check()
        self.assertEqual(rc, 1)
        self.assertIn("build ignores TypeScript errors", out)

    def test_snapshot_warns(self):
        self.r.write("src/__snapshots__/a.snap", "y\n")
        rc, out = self.check()
        self.assertEqual(rc, 0, out)
        self.assertIn("a.snap changed", out)


if __name__ == "__main__":
    unittest.main()
