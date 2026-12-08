import json
import os
import re
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "core"))
import ljs  # noqa: E402
import ljs_setup  # noqa: E402

FIX = os.path.join(HERE, "fixtures", "node")
PK = ljs.load_packs(["node-ts"])
PARSERS, COV = PK["finding_parsers"], PK["coverage_re"]


def fixture(name):
    with open(os.path.join(FIX, name)) as fh:
        return fh.read()


class Parsers(unittest.TestCase):
    def test_eslint_findings_include_warnings_without_line_numbers(self):
        got = PARSERS["eslint-json"](fixture("eslint_bad.json"))
        self.assertTrue(any("no-var" in k for k in got), got)
        self.assertTrue(any("no-undef" in k for k in got), got)
        self.assertFalse(any(re.search(r":\d+:\d+", k) for k in got))

    def test_eslint_clean_is_empty_set_and_banner_is_skipped(self):
        self.assertEqual(PARSERS["eslint-json"]("> x@1 lint\n[]\n"), set())
        warns = PARSERS["eslint-json"]("> banner\n" + fixture("eslint_ok.json"))
        self.assertEqual(len(warns), 3)
        self.assertTrue(all(k.startswith("/repo/") for k in warns))

    def test_eslint_wrong_format_is_none(self):
        self.assertIsNone(PARSERS["eslint-json"]("\n/repo/a.ts\n  1:1  error  x  y\n"))
        self.assertIsNone(PARSERS["eslint-json"](""))

    def test_eslint_parse_error_has_no_rule(self):
        doc = [{"filePath": "/r/a.ts", "messages": [{"ruleId": None, "severity": 2, "message": "Parsing error: x 3"}]}]
        self.assertEqual(PARSERS["eslint-json"](json.dumps(doc)), {"/r/a.ts: parse-error Parsing error: x N"})

    def test_audit_clean(self):
        self.assertEqual(PARSERS["npm-audit"](fixture("npm_audit_clean.json")), set())

    def test_audit_v2(self):
        doc = {"auditReportVersion": 2, "vulnerabilities": {
            "lodash": {"severity": "high", "via": [{"source": 1, "url": "https://github.com/advisories/GHSA-abcd-1234-wxyz"}]},
            "app": {"severity": "high", "via": ["lodash"]},
            "old": {"via": [{"source": 77}]}}}
        self.assertEqual(PARSERS["npm-audit"]("noise\n" + json.dumps(doc)),
                         {"lodash: GHSA-abcd-1234-wxyz", "old: 77"})

    def test_audit_pnpm_shape(self):
        doc = {"advisories": {"12": {"module_name": "x", "github_advisory_id": "GHSA-aaaa-bbbb-cccc"},
                              "13": {"module_name": "y", "url": "https://github.com/advisories/GHSA-dddd-eeee-ffff"}}}
        self.assertEqual(PARSERS["npm-audit"](json.dumps(doc)), {"x: GHSA-aaaa-bbbb-cccc", "y: GHSA-dddd-eeee-ffff"})

    def test_audit_errors_are_none(self):
        self.assertIsNone(PARSERS["npm-audit"](json.dumps({"error": {"code": "ENOTFOUND"}})))
        self.assertIsNone(PARSERS["npm-audit"]("not json"))
        self.assertIsNone(PARSERS["npm-audit"]("{}"))

    def test_coverage(self):
        m = COV["istanbul-summary"].search(fixture("vitest_coverage.txt"))
        self.assertEqual(float(m.group(1)), 100.0)


class NodeProj(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.d = self.tmp.name

    def write(self, rel, text=""):
        with open(os.path.join(self.d, rel), "w") as fh:
            fh.write(text)

    def pkg(self, **kw):
        self.write("package.json", json.dumps(dict({"name": "x"}, **kw)))

    def eslint(self):
        self.write("eslint.config.mjs", "export default []\n")

    def plan(self):
        return ljs_setup.proposal(self.d, ["node-ts"])


class Detection(NodeProj):
    def test_needs_ts_or_eslint_signal(self):
        self.pkg()
        self.assertNotIn("node-ts", ljs_setup.detect_packs(self.d))
        self.pkg(devDependencies={"eslint": "9"})
        self.assertIn("node-ts", ljs_setup.detect_packs(self.d))

    def test_tsconfig_is_a_signal(self):
        self.pkg()
        self.write("tsconfig.json", "{}")
        self.assertIn("node-ts", ljs_setup.detect_packs(self.d))

    def test_no_package_json_no_match(self):
        self.write("tsconfig.json", "{}")
        self.assertNotIn("node-ts", ljs_setup.detect_packs(self.d))


class Plans(NodeProj):
    def test_minimal_ts_repo(self):
        self.pkg()
        self.write("tsconfig.json", "{}")
        plan = self.plan()
        self.assertEqual(list(plan["layers"]), ["S1"])
        self.assertEqual(plan["layers"]["S1"]["run"], ["npx --no -- tsc --noEmit"])
        self.assertIn("skipped", plan["sources"]["S3"])
        self.assertEqual(plan["checks"], [])

    def test_eslint_prefers_lint_script_with_json(self):
        self.eslint()
        self.pkg(scripts={"lint": "eslint"}, devDependencies={"eslint": "9"})
        self.write("package-lock.json", "{}")
        plan = self.plan()
        self.assertEqual(plan["layers"]["S3"]["run"], ["npm run -s lint -- -f json"])
        self.assertEqual(plan["layers"]["S3"]["parser"], "eslint-json")
        self.assertEqual(plan["layers"]["A2"]["run"], ["npm audit --omit=dev --json"])
        self.assertIn("package-lock.json", plan["protected_paths"])

    def test_lint_script_with_extra_commands_falls_back(self):
        self.eslint()
        self.pkg(scripts={"lint": "eslint . && tsc"}, devDependencies={"eslint": "9"})
        self.assertEqual(self.plan()["layers"]["S3"]["run"], ["npx --no -- eslint -f json ."])

    def test_pnpm_flavour(self):
        self.eslint()
        self.pkg(scripts={"lint": "eslint ."}, devDependencies={"eslint": "9"})
        self.write("pnpm-lock.yaml", "")
        plan = self.plan()
        self.assertEqual(plan["layers"]["S3"]["run"], ["pnpm -s run lint -f json"])
        self.assertEqual(plan["layers"]["A2"]["run"], ["pnpm audit --prod --json"])
        self.assertIn("pnpm-lock.yaml", plan["protected_paths"])

    def test_no_a2_without_npm_or_pnpm_lockfile(self):
        self.pkg(devDependencies={"eslint": "9"})
        self.write("yarn.lock", "")
        self.assertNotIn("A2", self.plan()["layers"])

    def test_prettier_adds_s2_and_vitest_adds_b1(self):
        self.pkg(devDependencies={"prettier": "3", "vitest": "3"})
        self.write("tsconfig.json", "{}")
        plan = self.plan()
        self.assertEqual(plan["layers"]["S2"]["run"], ["npx --no -- prettier --check ."])
        b1 = plan["layers"]["B1"]
        self.assertIn("vitest run", b1["run"][0])
        self.assertIn("$LJS_TMP/coverage", b1["run"][0])
        self.assertEqual(b1["coverage"], {"parser": "istanbul-summary", "bar": 0})
        self.assertNotIn("if", b1)

    def test_jest_candidate(self):
        self.pkg(devDependencies={"jest": "30"})
        self.write("tsconfig.json", "{}")
        self.assertIn("jest --ci", self.plan()["layers"]["B1"]["run"][0])

    def test_no_unresolved_placeholders(self):
        self.pkg(devDependencies={"eslint": "9", "vitest": "3", "prettier": "3"})
        self.write("tsconfig.json", "{}")
        for spec in self.plan()["layers"].values():
            for cmd in spec["run"]:
                self.assertNotRegex(cmd, r"\{(exec|run)\}")


if __name__ == "__main__":
    unittest.main()


class NextPlans(NodeProj):
    def next_repo(self, version="^16.4.0", scripts=None):
        self.pkg(scripts=scripts or {"lint": "eslint", "build": "next build"},
                 dependencies={"next": version}, devDependencies={"eslint": "9", "typescript": "5"})
        self.write("next.config.mjs", "export default {}\n")
        self.write("tsconfig.json", "{}")
        self.write("eslint.config.mjs", "export default []\n")
        self.write("package-lock.json", "{}")

    def plan(self):
        return ljs_setup.proposal(self.d, ["nextjs"])

    def test_detect_and_extends(self):
        self.next_repo()
        self.assertEqual(ljs_setup.detect_packs(self.d)[:2].count("nextjs"), 1)
        self.assertEqual(self.plan()["packs"], ["nextjs", "node-ts"])

    def test_detect_by_dep_only(self):
        self.pkg(dependencies={"next": "16"})
        self.assertIn("nextjs", ljs_setup.detect_packs(self.d))

    def test_expected_ladder(self):
        self.next_repo()
        layers = self.plan()["layers"]
        self.assertEqual(layers["S1"]["run"], ["npx --no -- next typegen && npx --no -- tsc --noEmit"])
        self.assertEqual(layers["S3"]["run"], ["npm run -s lint -- -f json"])
        self.assertEqual(layers["A1"]["run"], ["npm run -s build"])
        self.assertEqual(layers["A2"]["run"], ["npm audit --omit=dev --json"])
        self.assertEqual(sorted(layers), ["A1", "A2", "S1", "S3"])

    def test_old_next_falls_back_to_plain_tsc(self):
        self.next_repo("15.0.0")
        self.assertEqual(self.plan()["layers"]["S1"]["run"], ["npx --no -- tsc --noEmit"])

    def test_build_script_that_does_more_falls_back(self):
        self.next_repo(scripts={"build": "prisma generate && next build"})
        self.assertEqual(self.plan()["layers"]["A1"]["run"], ["npx --no -- next build"])
