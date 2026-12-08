import argparse
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))
import ljs  # noqa: E402

README = os.path.join(ROOT, "README.md")
INSTALL = os.path.join(ROOT, "dist", "opencode", "install.py")


def code_snippets(text):
    """Lines of fenced code blocks, plus every inline code span outside them."""
    out, fenced = [], False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            out.append(line)
        else:
            out.extend(re.findall(r"`([^`\n]+)`", line))
    return out


def subparsers_of(parser):
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a.choices
    return None


def check_invocation(tokens, root):
    """Return a list of problems for the tokens that follow `ljs`."""
    errs, cur, i = [], root, 0
    while i < len(tokens) and tokens[i].startswith("-"):
        flag = tokens[i].split("=")[0]
        act = root._option_string_actions.get(flag)
        if act is None:
            errs.append(f"unknown global flag {flag}")
        elif act.nargs != 0 and "=" not in tokens[i]:
            i += 1
        i += 1
    path = []
    while i < len(tokens):
        subs = subparsers_of(cur)
        tok = tokens[i]
        if not subs or not re.fullmatch(r"[a-z][a-z-]*", tok):
            break
        if tok not in subs:
            errs.append(f"unknown subcommand 'ljs {' '.join(path + [tok])}'")
            return errs
        cur, path = subs[tok], path + [tok]
        i += 1
    for tok in tokens[i:]:
        if tok.startswith("--"):
            flag = tok.split("=")[0]
            if flag not in cur._option_string_actions and flag not in root._option_string_actions:
                errs.append(f"unknown flag {flag} for 'ljs {' '.join(path)}'")
    return errs


def ljs_invocations(text):
    for snip in code_snippets(text):
        snip = re.split(r"\s#\s", snip)[0]
        for m in re.finditer(r"(?:^|[\s/])ljs((?:\s+[^\s`|;&]+)*)", snip):
            yield snip, m.group(1).split()


class ReadmeCommands(unittest.TestCase):
    def setUp(self):
        with open(README, encoding="utf-8") as fh:
            self.text = fh.read()

    def test_readme_ljs_commands_exist(self):
        root = ljs.build_parser()
        seen = 0
        for snip, toks in ljs_invocations(self.text):
            if not toks:
                continue
            seen += 1
            self.assertEqual(check_invocation(toks, root), [], snip)
        self.assertGreater(seen, 10)

    def test_checker_flags_bad_commands(self):
        root = ljs.build_parser()
        self.assertTrue(check_invocation(["nosuch"], root))
        self.assertTrue(check_invocation(["models", "set", "--nosuch"], root))
        self.assertTrue(check_invocation(["models", "bogus"], root))
        self.assertEqual(check_invocation(["models", "set", "--budget", "small"], root), [])

    def test_readme_installer_flags_exist(self):
        with open(INSTALL, encoding="utf-8") as fh:
            known = set(re.findall(r'"(--[a-z][a-z-]*)"', fh.read()))
        self.assertIn("--dry-run", known)
        used = 0
        for snip in code_snippets(self.text):
            if "install.py" not in snip:
                continue
            for flag in re.findall(r"(?<![\w-])(--[a-z][a-z-]*)", snip):
                used += 1
                self.assertIn(flag, known, snip)
        self.assertGreaterEqual(used, 3)


if __name__ == "__main__":
    unittest.main()
