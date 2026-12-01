import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = os.path.join(ROOT, "dist", "opencode", "install.py")


class Env:
    def __init__(self, test):
        self.tmp = tempfile.TemporaryDirectory()
        test.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.home = os.path.join(t, "home")
        self.config = os.path.join(t, "config")
        self.data = os.path.join(t, "data")
        self.bin = os.path.join(t, "bin")
        os.makedirs(self.home)
        self.runtime = os.path.join(self.data, "lj-stack", "opencode")
        self.oc = os.path.join(self.config, "opencode")

    def run(self, *args):
        env = dict(os.environ, HOME=self.home, XDG_CONFIG_HOME=self.config, XDG_DATA_HOME=self.data)
        env.pop("LJS_CONFIG_DIR", None)
        return subprocess.run([sys.executable, INSTALL, "--bin-dir", self.bin] + list(args),
                              capture_output=True, text=True, env=env, timeout=120)


def git(repo, *args):
    subprocess.run(["git", "-C", repo, *args], check=True, capture_output=True)


@unittest.skipIf(os.name == "nt", "installer uses symlinks and sh wrappers")
class Install(unittest.TestCase):
    def test_fresh_install_layout(self):
        e = Env(self)
        r = e.run()
        self.assertEqual(r.returncode, 0, r.stderr)
        for p in ("agents/ljs-code.md", "commands", "skills/ljs-loop/SKILL.md", "plugins/lj-stack-guard.js"):
            self.assertTrue(os.path.exists(os.path.join(e.oc, p)), p)
        for p in ("core/ljs.py", "core/guard.py", "packs", "VERSION", "install-manifest.json"):
            self.assertTrue(os.path.exists(os.path.join(e.runtime, p)), p)
        link = os.path.join(e.bin, "ljs")
        self.assertTrue(os.path.islink(link))
        self.assertIn("not on PATH", r.stderr)
        out = subprocess.run([link, "--help"], capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)

    def test_idempotent(self):
        e = Env(self)
        e.run()
        r = e.run()
        self.assertEqual(r.returncode, 0)
        self.assertIn("0 changed", r.stdout)

    def test_edited_file_is_refused_then_forced(self):
        e = Env(self)
        e.run()
        agent = os.path.join(e.oc, "agents", "ljs-ask.md")
        with open(agent, "w") as fh:
            fh.write("something else\n")
        r = e.run()
        self.assertEqual(r.returncode, 1)
        self.assertIn("refuse", r.stdout)
        self.assertEqual(open(agent).read(), "something else\n")
        self.assertEqual(e.run("--force").returncode, 0)
        self.assertNotEqual(open(agent).read(), "something else\n")

    def test_foreign_file_is_refused(self):
        e = Env(self)
        os.makedirs(os.path.join(e.oc, "agents"))
        foreign = os.path.join(e.oc, "agents", "ljs-code.md")
        with open(foreign, "w") as fh:
            fh.write("not ours\n")
        r = e.run()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(open(foreign).read(), "not ours\n")

    def test_dry_run_writes_nothing(self):
        e = Env(self)
        r = e.run("--dry-run")
        self.assertEqual(r.returncode, 0)
        self.assertFalse(os.path.exists(e.oc))
        self.assertFalse(os.path.exists(e.data))
        self.assertFalse(os.path.exists(e.bin))

    def test_uninstall_removes_everything(self):
        e = Env(self)
        e.run()
        r = e.run("--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(os.path.exists(e.runtime))
        self.assertEqual(os.listdir(e.bin), [])
        left = [os.path.join(dp, f) for dp, _, fs in os.walk(e.oc) for f in fs]
        self.assertEqual(left, [])

    def test_uninstall_keeps_edited_file(self):
        e = Env(self)
        e.run()
        agent = os.path.join(e.oc, "agents", "ljs-ask.md")
        with open(agent, "a") as fh:
            fh.write("\nmine\n")
        r = e.run("--uninstall")
        self.assertEqual(r.returncode, 1)
        self.assertIn("kept", r.stdout)
        self.assertTrue(os.path.exists(agent))
        self.assertFalse(os.path.exists(os.path.join(e.oc, "agents", "ljs-code.md")))

    def test_models_file_pins_model(self):
        e = Env(self)
        cfg = os.path.join(e.home, "models-opencode.json")
        with open(cfg, "w") as fh:
            json.dump({"version": 1, "provider": "opencode", "available": ["acme/big"],
                       "overrides": {"plan": {"model": "acme/big"}}}, fh)
        r = e.run("--models", cfg)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("model: acme/big", open(os.path.join(e.oc, "agents", "ljs-plan.md")).read())
        self.assertNotIn("model:", open(os.path.join(e.oc, "agents", "ljs-ask.md")).read())

    def test_project_install_and_uninstall(self):
        e = Env(self)
        repo = os.path.join(e.home, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q")
        r = e.run("--project", repo)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(os.path.exists(os.path.join(repo, ".opencode", "agents", "ljs-code.md")))
        self.assertFalse(os.path.exists(e.oc))
        with open(os.path.join(repo, ".git", "info", "exclude")) as fh:
            self.assertIn("/.opencode/", fh.read())
        self.assertIn("0 changed", e.run("--project", repo).stdout)
        r = e.run("--project", repo, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(os.path.exists(os.path.join(repo, ".opencode")))
        with open(os.path.join(repo, ".git", "info", "exclude")) as fh:
            self.assertNotIn("/.opencode/", fh.read())
        self.assertTrue(os.path.exists(os.path.join(e.runtime, "core", "guard.py")))


if __name__ == "__main__":
    unittest.main()
