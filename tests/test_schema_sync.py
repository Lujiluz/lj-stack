import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "core"))
import ljs  # noqa: E402
import ljs_models  # noqa: E402

SCHEMA_DIR = os.path.join(HERE, "..", "core", "schema")


def load(name):
    with open(os.path.join(SCHEMA_DIR, name + ".schema.json")) as f:
        return json.load(f)


class SchemaSync(unittest.TestCase):
    def test_ladder_top_level_keys(self):
        self.assertEqual(set(load("ladder")["properties"]), set(ljs.LADDER_KEYS))

    def test_layer_keys(self):
        self.assertEqual(set(load("ladder")["$defs"]["layer"]["properties"]), set(ljs.LAYER_KEYS))

    def test_version_const_matches_code(self):
        self.assertEqual(load("ladder")["properties"]["version"]["const"], ljs.SCHEMA["ladder"])
        self.assertEqual(load("features")["properties"]["version"]["const"], ljs.SCHEMA["features"])
        self.assertEqual(load("models")["properties"]["version"]["const"], ljs_models.SCHEMA_MODELS)

    def test_policy_keys_match_defaults(self):
        self.assertEqual(set(load("ladder")["properties"]["policy"]["properties"]), set(ljs.DEFAULT_POLICY))


if __name__ == "__main__":
    unittest.main()
