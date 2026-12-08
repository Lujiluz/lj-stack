import json
import os
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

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
        for p in ("agents/ljs-code.md", "commands", "skills/ljs-loop/SKILL.md", "plugins/lj-stack-guard.js",
                  "skills/init-verification-ladder/references/feature-map-example/create-note.md",
                  "skills/maintain-verification-ladder/SKILL.md"):
            self.assertTrue(os.path.exists(os.path.join(e.oc, p)), p)
        for p in ("core/ljs.py", "core/guard.py", "packs", "VERSION", "LICENSE", "NOTICE", "install-manifest.json"):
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
            self.assertIn("/.opencode/agents/ljs-code.md", fh.read())
        self.assertIn("0 changed", e.run("--project", repo).stdout)
        r = e.run("--project", repo, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertFalse(os.path.exists(os.path.join(repo, ".opencode")))
        with open(os.path.join(repo, ".git", "info", "exclude")) as fh:
            self.assertNotIn(".opencode", fh.read())
        self.assertTrue(os.path.exists(os.path.join(e.runtime, "core", "guard.py")))

    def project(self, e):
        repo = os.path.join(e.home, "repo")
        os.makedirs(repo)
        git(repo, "init", "-q")
        return repo

    def untracked(self, repo):
        r = subprocess.run(["git", "-C", repo, "ls-files", "--others", "--exclude-standard"],
                           capture_output=True, text=True, check=True)
        return r.stdout.split()

    def test_project_exclude_is_narrow_user_skill_stays_visible(self):
        e = Env(self)
        repo = self.project(e)
        self.assertEqual(e.run("--project", repo).returncode, 0)
        mine = os.path.join(repo, ".opencode", "skills", "verify-app")
        os.makedirs(mine)
        with open(os.path.join(mine, "SKILL.md"), "w") as fh:
            fh.write("x\n")
        self.assertEqual(self.untracked(repo), [".opencode/skills/verify-app/SKILL.md"])
        with open(os.path.join(repo, ".git", "info", "exclude")) as fh:
            text = fh.read()
        self.assertIn("/.opencode/skills/ljs-loop/", text)
        self.assertIn("/.opencode/plugins/lj-stack-guard.js", text)
        self.assertNotIn("\n/.opencode/\n", text)

    def test_old_whole_dir_exclude_is_migrated(self):
        e = Env(self)
        repo = self.project(e)
        e.run("--project", repo)
        ex = os.path.join(repo, ".git", "info", "exclude")
        proj = os.path.join(e.runtime, "projects")
        self.assertTrue(os.listdir(proj))
        with open(ex, "w") as fh:
            fh.write("# mine\n/.opencode/\n")
        r = e.run("--project", repo)
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        text = open(ex).read()
        self.assertIn("# mine", text)
        self.assertNotIn("\n/.opencode/\n", "\n" + text)
        self.assertIn("/.opencode/agents/ljs-code.md", text)
        self.assertEqual(text.count("# lj-stack begin"), 1)
        r = e.run("--project", repo, "--uninstall")
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertEqual(open(ex).read(), "# mine\n")


if __name__ == "__main__":
    unittest.main()
