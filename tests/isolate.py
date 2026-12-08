import atexit
import os
import shutil
import tempfile

_HOME = tempfile.mkdtemp(prefix="ljs-test-home-")
os.environ["LJS_CACHE_DIR"] = os.path.join(_HOME, "cache")
os.environ["LJS_CONFIG_DIR"] = os.path.join(_HOME, "config")
atexit.register(shutil.rmtree, _HOME, ignore_errors=True)
