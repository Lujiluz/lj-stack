import os
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import ljs  # noqa: E402


def abs_parser(text):
    return {line for line in text.splitlines() if line}


def none_parser(text):
    return None


PACKS = {"finding_parsers": {"abs": abs_parser, "none": none_parser}, "coverage_re": {}}
SPEC = {"mode": "no-new-findings", "parser": "abs"}
BASE = {"sha": "x", "findings": {"S3": []}}


class TestRelativize(unittest.TestCase):
    def test_strips_root_and_realpath(self):
        with tempfile.TemporaryDirectory() as d:
            real = os.path.realpath(d)
            link = d + "-link"
            os.symlink(real, link)
            try:
                got = ljs.relativize({f"{link}/a/b.ts: r msg", f"{real}/c.ts: r", "d.ts: r"}, link)
            finally:
                os.unlink(link)
            self.assertEqual(got, {"a/b.ts: r msg", "c.ts: r", "d.ts: r"})

    def test_noop_without_root(self):
        self.assertEqual(ljs.relativize({"/x/y: z"}, None), {"/x/y: z"})

    def test_file_scheme(self):
        self.assertEqual(ljs.strip_path_prefix("file:///abs/x.ts"), "/abs/x.ts")
        self.assertEqual(ljs.strip_path_prefix("./a.ts"), "a.ts")


class TestJudgeRoot(unittest.TestCase):
    def test_absolute_keys_match_relative_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            real = os.path.realpath(d)
            base = {"sha": "x", "findings": {"S3": ["a.ts: r msg"]}}
            res = ljs.judge(SPEC, "S3", 1, f"{real}/a.ts: r msg\n", base, PACKS, d)
            self.assertTrue(res.startswith("PASS"), res)
            res = ljs.judge(SPEC, "S3", 1, f"{real}/b.ts: r msg\n", base, PACKS, d)
            self.assertTrue(res.startswith("FAIL 1 new"), res)

    def test_none_is_fail_whatever_rc(self):
        for rc in (0, 1):
            res = ljs.judge({"mode": "no-new-findings", "parser": "none"}, "S3", rc, "stylish", BASE, PACKS, "/r")
            self.assertTrue(res.startswith("FAIL output not parseable by none"), res)

    def test_empty_set_rc0_still_passes(self):
        self.assertTrue(ljs.judge(SPEC, "S3", 0, "", BASE, PACKS, "/r").startswith("PASS"))

    def test_nonzero_empty_still_tool_error(self):
        self.assertIn("tool error", ljs.judge(SPEC, "S3", 2, "", BASE, PACKS, "/r"))

    def test_old_parsers_unchanged(self):
        res = ljs.judge({"mode": "no-new-findings"}, "S3", 1, "a.go:3:1: bad 12\n", {"sha": "x", "findings": {"S3": ["a.go: bad N"]}})
        self.assertTrue(res.startswith("PASS"), res)


if __name__ == "__main__":
    unittest.main()
