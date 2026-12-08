import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
from test_ljs import LADDER, Repo  # noqa: E402
import ljs  # noqa: E402
import ljs_migrate  # noqa: E402


class Migrate(unittest.TestCase):
    def setUp(self):
        self.r = Repo(LADDER)
        self.addCleanup(self.r.close)
        self.addCleanup(ljs_migrate.MIGRATIONS.clear)
        self.path = os.path.join(self.r.root, ".ljs", "ladder.json")
        self.set_version(0)

    def set_version(self, ver):
        with open(self.path) as f:
            d = json.load(f)
        if ver is None:
            d.pop("version")
        else:
            d["version"] = ver
        with open(self.path, "w") as f:
            json.dump(d, f)

    def raw(self):
        with open(self.path, "rb") as f:
            return f.read()

    def fixture(self, fn=None):
        def up(d):
            d["default_verify"] = d.get("default_verify", "unit")
            return d
        ljs_migrate.MIGRATIONS[("ladder", 0)] = fn or up

    def test_check_then_migrate_then_check(self):
        self.fixture()
        self.assertEqual(self.r.ljs("migrate", "--check")[0], 1)
        rc, out = self.r.ljs("migrate")
        self.assertEqual(rc, 0, out)
        self.assertIn("ladder.json v0 -> v1", out)
        self.assertEqual(json.loads(self.raw())["version"], 1)
        self.assertEqual(self.r.ljs("migrate", "--check")[0], 0)

    def test_dry_run_changes_nothing(self):
        self.fixture()
        before = self.raw()
        rc, out = self.r.ljs("migrate", "--dry-run")
        self.assertEqual(rc, 0)
        self.assertIn("v0 -> v1", out)
        self.assertEqual(self.raw(), before)

    def test_second_run_is_noop(self):
        self.fixture()
        self.r.ok("migrate")
        rc, out = self.r.ljs("migrate")
        self.assertEqual(rc, 0)
        self.assertIn("nothing to migrate", out)

    def test_backup_in_cache_dir(self):
        self.fixture()
        before = self.raw()
        self.r.ok("migrate")
        d = os.path.join(ljs.cache_dir(self.r.root), "migrate-backup")
        files = os.listdir(d)
        self.assertEqual(len(files), 1)
        with open(os.path.join(d, files[0]), "rb") as f:
            self.assertEqual(f.read(), before)

    def test_invalid_result_not_written(self):
        def bad(d):
            d["layers"] = "nope"
            return d
        self.fixture(bad)
        before = self.raw()
        rc, out = self.r.ljs("migrate")
        self.assertEqual(rc, 1)
        self.assertIn("nothing written", out)
        self.assertEqual(self.raw(), before)

    def test_missing_migration_step(self):
        rc, out = self.r.ljs("migrate")
        self.assertEqual(rc, 1)
        self.assertIn("no migration from schema v0 to v1", out)

    def test_newer_and_missing_version_refused(self):
        for ver, msg in ((2, "newer than this lj-stack"), (None, "missing schema version")):
            self.set_version(ver)
            rc, out = self.r.ljs("migrate")
            self.assertEqual(rc, 1)
            self.assertIn(msg, out)

    def test_write_runs_under_state_lock(self):
        self.fixture()
        seen = []
        real = ljs.state_lock

        class Spy:
            def __init__(self, root):
                self.cm = real(root)

            def __enter__(self):
                seen.append("enter")
                return self.cm.__enter__()

            def __exit__(self, *a):
                seen.append("exit")
                return self.cm.__exit__(*a)

        orig = ljs_migrate.write
        ljs_migrate.write = lambda p: (seen.append("write"), orig(p))[1]
        ljs.state_lock = Spy
        try:
            self.r.ok("migrate")
        finally:
            ljs.state_lock = real
            ljs_migrate.write = orig
        self.assertEqual(seen, ["enter", "write", "exit"])


if __name__ == "__main__":
    unittest.main()
