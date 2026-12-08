import json
import os
import subprocess
import sys
import tempfile
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "core"))
import ljs_doctor  # noqa: E402

INSTALL = os.path.join(ROOT, "dist", "opencode", "install.py")


class DoctorOpencode(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        t = self.tmp.name
        self.env = {"HOME": os.path.join(t, "home"), "XDG_CONFIG_HOME": os.path.join(t, "config"),
                    "XDG_DATA_HOME": os.path.join(t, "data")}
        os.makedirs(self.env["HOME"])
        self.repo = os.path.join(t, "repo")
        os.makedirs(self.repo)
        saved = {k: os.environ.get(k) for k in self.env}
        os.environ.update(self.env)
        self.addCleanup(self.restore, saved)
        self.manifest = os.path.join(self.env["XDG_DATA_HOME"], "lj-stack", "opencode", "install-manifest.json")

    def restore(self, saved):
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def install(self, *args):
        env = dict(os.environ)
        env.pop("LJS_CONFIG_DIR", None)
        subprocess.run([sys.executable, INSTALL, "--bin-dir", os.path.join(self.tmp.name, "bin"), *args],
                       check=True, capture_output=True, env=env, timeout=120)

    def oc(self):
        out = []
        ljs_doctor.opencode_checks(self.repo, lambda n, s, m: out.append((n, s, m)))
        return out

    def test_not_installed_is_info_only(self):
        (name, status, msg), = self.oc()
        self.assertEqual((name, status), ("opencode", ljs_doctor.INFO))
        self.assertIn("not installed", msg)

    def test_installed_current_is_ok(self):
        self.install()
        rows = self.oc()
        self.assertEqual([(n, s) for n, s, _ in rows], [("opencode global", ljs_doctor.OK)])

    def test_stale_version_warns_with_reinstall_command(self):
        self.install()
        with open(self.manifest) as f:
            m = json.load(f)
        m["version"] = "0.0.1"
        with open(self.manifest, "w") as f:
            json.dump(m, f)
        orig = ljs_doctor.plugin_version
        ljs_doctor.plugin_version = lambda: "9.9.9"
        self.addCleanup(setattr, ljs_doctor, "plugin_version", orig)
        (name, status, msg), = self.oc()
        self.assertEqual(status, ljs_doctor.WARN)
        self.assertIn("installed 0.0.1, plugin is 9.9.9", msg)
        self.assertIn("install.py", msg)

    def test_missing_and_edited_files_warn(self):
        self.install()
        with open(self.manifest) as f:
            files = sorted(json.load(f)["files"])
        agents = [p for p in files if p.endswith(".md") and "/agents/" in p]
        os.remove(agents[0])
        with open(agents[1], "a") as f:
            f.write("\nedited\n")
        (name, status, msg), = self.oc()
        self.assertEqual(status, ljs_doctor.WARN)
        self.assertIn("1 missing", msg)
        self.assertIn("1 edited", msg)

    def test_project_install_reported_separately(self):
        subprocess.run(["git", "init", "-q", self.repo], check=True)
        self.install("--project", self.repo)
        names = [(n, s) for n, s, _ in self.oc()]
        self.assertEqual(names, [("opencode global", ljs_doctor.OK), ("opencode project", ljs_doctor.OK)])


if __name__ == "__main__":
    unittest.main()
