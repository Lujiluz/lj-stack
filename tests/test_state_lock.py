import json
import os
import subprocess
import sys
import threading
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

from shellcmds import PY, read_text
from test_ljs import Base, HERE, ljs

LJS_PY = os.path.abspath(os.path.join(HERE, "..", "core", "ljs.py"))


def role_start_layer(root):
    """A layer whose command is another ljs process starting the reviewer, mid-run."""
    cmd = f'{PY} "{LJS_PY}" --repo "{root}" role start f1 reviewer'
    return {"version": 1, "layers": {"S1": {"run": [cmd]}}, "default_verify": ["S1"]}


class TestLostUpdate(Base):
    def setUp(self):
        super().setUp()
        self.r.write(".ljs/ladder.json", json.dumps(role_start_layer(self.r.root)))

    def test_run_keeps_role_started_while_it_ran(self):
        self.r.ok("run", "f1", "S1")
        f = self.r.feature()
        self.assertIn("reviewer", f["roles"])
        self.assertEqual(len(f["evidence"]), 1)

    def test_verify_keeps_role_started_while_it_ran(self):
        self.r.ok("verify", "f1")
        f = self.r.feature()
        self.assertIn("reviewer", f["roles"])
        self.assertEqual(len(f["evidence"]), 1)

    def test_reviewer_can_review_after_concurrent_run(self):
        self.r.ok("run", "f1", "S1")
        self.r.ok("review", "f1", "--by", "reviewer", "--verdict", "approve")


class TestLock(Base):
    def test_lock_and_tmp_stay_out_of_fingerprint(self):
        before = ljs.fingerprint(self.r.root)
        self.r.ok("role", "start", "f1", "qa")
        self.assertTrue(os.path.exists(os.path.join(self.r.root, ".ljs", "features.lock")))
        open(os.path.join(self.r.root, ".ljs", "features.json.x.tmp"), "w").close()
        self.assertEqual(ljs.fingerprint(self.r.root), before)
        out = subprocess.run(["git", "-C", self.r.git_root, "status", "--porcelain", ".ljs"],
                             capture_output=True, text=True).stdout
        self.assertNotIn("features.lock", out)

    def test_no_tmp_left_behind(self):
        self.r.ok("role", "start", "f1", "qa")
        left = [n for n in os.listdir(os.path.join(self.r.root, ".ljs")) if n.endswith(".tmp")]
        self.assertEqual(left, [])

    def test_failed_update_writes_nothing(self):
        p = os.path.join(self.r.root, ".ljs", "features.json")
        before = read_text(p)
        rc, _ = self.r.ljs("outcome", "f1", "failed")
        self.assertEqual(rc, 1)
        self.assertEqual(read_text(p), before)

    def test_writers_block_on_the_lock_and_none_is_lost(self):
        root, n = self.r.root, 20
        done = []

        def worker(k):
            ljs.update_feature(root, "f1", lambda f: f.setdefault("evidence", []).append(f"e{k}"))
            done.append(k)

        with ljs.state_lock(root):
            ts = [threading.Thread(target=worker, args=(k,)) for k in range(n)]
            for t in ts:
                t.start()
            for t in ts:
                t.join(0.05)
            self.assertEqual(done, [])
        for t in ts:
            t.join(10)
        self.assertEqual(sorted(self.r.feature()["evidence"]), sorted(f"e{k}" for k in range(n)))

    def test_waiting_for_a_held_lock_times_out_with_a_clear_error(self):
        root = self.r.root
        errors = []

        def waiter():
            try:
                ljs.update_feature(root, "f1", lambda f: None)
            except ljs.LjsError as e:
                errors.append(str(e))

        old, ljs.LOCK_TIMEOUT = ljs.LOCK_TIMEOUT, 0.3
        self.addCleanup(setattr, ljs, "LOCK_TIMEOUT", old)
        with ljs.state_lock(root):
            t = threading.Thread(target=waiter)
            t.start()
            t.join(10)
        self.assertEqual(len(errors), 1)
        self.assertIn("features.lock", errors[0])

    def test_save_retries_a_refused_replace(self):
        calls = []
        real = os.replace

        def flaky(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError("held open")
            return real(src, dst)

        os.replace = flaky
        try:
            self.r.ok("role", "start", "f1", "qa")
        finally:
            os.replace = real
        self.assertGreaterEqual(len(calls), 3)
        self.assertIn("qa", self.r.feature()["roles"])

    def test_parallel_processes_lose_no_write(self):
        code = ("import sys; sys.path.insert(0, %r); import ljs\n"
                "for i in range(15):\n"
                "    ljs.update_feature(%r, 'f1', lambda f: f.setdefault('evidence', []).append(sys.argv[1] + str(i)))\n"
                % (os.path.dirname(LJS_PY), self.r.root))
        ps = [subprocess.Popen([sys.executable, "-c", code, tag]) for tag in "abc"]
        for p in ps:
            self.assertEqual(p.wait(), 0)
        self.assertEqual(len(self.r.feature()["evidence"]), 45)


if __name__ == "__main__":
    unittest.main()
