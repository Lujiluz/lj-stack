import glob
import os
import unittest

import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))


class Isolation(unittest.TestCase):
    def test_env_points_at_temp(self):
        home = os.path.expanduser("~")
        for var in ("LJS_CACHE_DIR", "LJS_CONFIG_DIR"):
            val = os.environ.get(var, "")
            self.assertTrue(val, var)
            self.assertFalse(val.startswith(os.path.join(home, ".cache")), val)
            self.assertFalse(val.startswith(os.path.join(home, ".config")), val)

    def test_every_test_module_imports_isolate(self):
        for p in sorted(glob.glob(os.path.join(HERE, "test_*.py"))):
            with open(p) as f:
                self.assertIn("import isolate", f.read(), os.path.basename(p))


if __name__ == "__main__":
    unittest.main()
