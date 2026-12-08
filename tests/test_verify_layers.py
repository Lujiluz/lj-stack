import json
import os
import sys
import unittest
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import isolate  # noqa: F401,E402

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "core"))
from test_ljs import Repo  # noqa: E402
import ljs  # noqa: E402
import guard  # noqa: E402
import contextlib  # noqa: E402
import io  # noqa: E402

SK = ".claude/skills/verify-x"
SKILL_MD = "---\nname: verify-x\ndescription: d\n---\nbody\n"


def ladder(extra=None, dv=("B3",)):
    layer = {"run": [SK + "/scripts/verify.sh all"], "skill": SK}
    layer.update(extra or {})
    lad = {"version": 1, "layers": {"S1": {"run": ["true"]}, "B3": layer}}
    if dv is not None:
        lad["default_verify"] = list(dv)
    return lad


def make_skill(r, script="#!/bin/sh\necho hi > \"$LJS_EVIDENCE/out.txt\"\n", mode=0o755, md=SKILL_MD, doctor=None):
    r.write(SK + "/SKILL.md", md)
    r.write(SK + "/scripts/verify.sh", script)
    os.chmod(os.path.join(r.root, SK, "scripts", "verify.sh"), mode)
    if doctor is not None:
        r.write(SK + "/scripts/doctor.sh", doctor)


def doctor(r):
    rc, out = r.ljs("doctor", "--json")
    data, _ = json.JSONDecoder().raw_decode(out[out.index("["):])
    return rc, {x["check"]: x for x in data}


class Mk(unittest.TestCase):
    def mk(self, lad):
        r = Repo(lad)
        self.addCleanup(r.close)
        return r


class Validate(Mk):
    def errs(self, extra):
        return ljs.validate_ladder(ladder(extra))

    def test_valid(self):
        self.assertEqual(self.errs({"requires": ["docker", "$ENV_FILE"]}), [])

    def test_skill_path_rules(self):
        self.assertTrue(self.errs({"skill": "../x"}))
        self.assertTrue(self.errs({"skill": "/abs"}))

    def test_requires_must_be_string_list(self):
        self.assertTrue(self.errs({"requires": "docker"}))
        self.assertTrue(self.errs({"requires": [1]}))

    def test_skill_dirs(self):
        self.assertEqual(ljs.skill_dirs(ladder()), [SK])


class Doctor(Mk):
    def test_healthy(self):
        r = self.mk(ladder())
        make_skill(r)
        rc, res = doctor(r)
        self.assertEqual(res["skill B3"]["status"], "ok", res)

    def test_missing_skill_md(self):
        r = self.mk(ladder())
        rc, res = doctor(r)
        self.assertEqual(rc, 1)
        self.assertEqual(res["skill B3"]["status"], "fail")

    def test_name_mismatch(self):
        r = self.mk(ladder())
        make_skill(r, md="---\nname: other\n---\n")
        rc, res = doctor(r)
        self.assertEqual(res["skill B3"]["status"], "fail")
        self.assertIn("other", res["skill B3"]["message"])

    def test_script_not_executable(self):
        r = self.mk(ladder())
        make_skill(r, mode=0o644)
        rc, res = doctor(r)
        self.assertEqual(res["skill B3"]["status"], "fail")

    def test_requires_fail_when_in_default_verify(self):
        r = self.mk(ladder({"requires": ["ljs-no-such-cmd-xyz"]}))
        make_skill(r)
        rc, res = doctor(r)
        self.assertEqual(res["requires B3"]["status"], "fail")

    def test_requires_warn_when_not_default(self):
        r = self.mk(ladder({"requires": ["ljs-no-such-cmd-xyz"]}, dv=("S1",)))
        make_skill(r)
        rc, res = doctor(r)
        self.assertEqual(res["requires B3"]["status"], "warn")

    def test_requires_env_pointer(self):
        r = self.mk(ladder({"requires": ["$LJS_TEST_NOPE_FILE"]}, dv=("S1",)))
        make_skill(r)
        os.environ.pop("LJS_TEST_NOPE_FILE", None)
        rc, res = doctor(r)
        self.assertEqual(res["requires B3"]["status"], "warn")

    def test_skill_doctor_failure_warns(self):
        r = self.mk(ladder())
        make_skill(r, doctor="#!/bin/sh\necho docker daemon down\nexit 1\n")
        rc, res = doctor(r)
        self.assertEqual(res["verify doctor B3"]["status"], "warn")
        self.assertIn("docker daemon down", res["verify doctor B3"]["message"])

    def test_skill_doctor_ok(self):
        r = self.mk(ladder())
        make_skill(r, doctor="#!/bin/sh\necho ready\n")
        rc, res = doctor(r)
        self.assertEqual(res["verify doctor B3"]["status"], "ok")

    def test_skill_doctor_must_not_change_tree(self):
        r = self.mk(ladder())
        make_skill(r, doctor="#!/bin/sh\necho x > touched.txt\n")
        rc, res = doctor(r)
        self.assertEqual(res["verify doctor B3"]["status"], "warn")


class Evidence(Mk):
    def start(self, lad, **kw):
        r = self.mk(lad)
        make_skill(r, **kw)
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        return r

    def test_skill_layer_with_output_passes_and_line_unchanged(self):
        r = self.start(ladder())
        r.ok("run", "f1", "B3")
        ev = r.feature()["evidence"][0]
        self.assertRegex(ev, r"^\d{4}-\d{2}-\d{2}: B3 .* — exit 0 @ \w+ tree:\w+$")
        fp = ljs.fingerprint(r.root)
        d = ljs.evidence_dir(r.root, "B3", fp)
        self.assertTrue(os.path.isfile(os.path.join(d, "out.txt")))

    def test_empty_evidence_fails(self):
        r = self.start(ladder(), script="#!/bin/sh\nexit 0\n")
        rc, out = r.ljs("run", "f1", "B3")
        self.assertEqual(rc, 1)
        self.assertIn("no evidence", out)
        self.assertEqual(r.feature()["evidence"], [])

    def test_layer_without_skill_not_required_to_write(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        r.ok("run", "f1", "S1")

    def test_evidence_env_exported_to_plain_layer(self):
        cmd = 'test -d "$LJS_EVIDENCE"'
        r = self.mk({"version": 1, "layers": {"S1": {"run": [cmd]}}})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        r.ok("run", "f1", "S1")

    def test_stale_evidence_is_wiped_per_run(self):
        r = self.start(ladder(), script="#!/bin/sh\ntest ! -e \"$LJS_EVIDENCE/old\" && echo n > \"$LJS_EVIDENCE/new\"\n")
        d = ljs.evidence_dir(r.root, "B3", ljs.fingerprint(r.root))
        os.makedirs(d)
        open(os.path.join(d, "old"), "w").close()
        r.ok("run", "f1", "B3")

    def test_prune_keeps_five_and_current(self):
        r = self.start(ladder())
        base = os.path.dirname(ljs.evidence_dir(r.root, "B3", "x" * 12))
        os.makedirs(base, exist_ok=True)
        for i in range(8):
            p = os.path.join(base, "fp%02d" % i)
            os.makedirs(p)
            os.utime(p, (1000 + i, 1000 + i))
        cur = os.path.join(base, "fp00")
        ljs.prune_evidence(r.root, "B3", "fp00")
        left = sorted(os.listdir(base))
        self.assertEqual(len(left), ljs.EVIDENCE_KEEP + 1)
        self.assertIn("fp00", left)
        self.assertTrue(os.path.isdir(cur))


class Reruns(Mk):
    def layer(self, cmds):
        r = self.mk({"version": 1, "layers": {"S1": {"run": cmds, "flaky_retries": 2}}})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        return r

    def read(self, r, name):
        d = ljs.evidence_dir(r.root, "S1", ljs.fingerprint(r.root))
        p = os.path.join(d, name)
        return open(p).read().split() if os.path.isfile(p) else None

    def test_each_attempt_starts_clean(self):
        r = self.layer(['echo x >> "$LJS_EVIDENCE/log.txt"; exit 1'])
        rc, _ = r.ljs("run", "f1", "S1")
        self.assertEqual(rc, 1)
        self.assertEqual(self.read(r, "log.txt"), ["x"])

    def test_rerun_keeps_earlier_commands_evidence(self):
        r = self.layer(['echo a >> "$LJS_EVIDENCE/a.txt"', 'echo b >> "$LJS_EVIDENCE/b.txt"; exit 1'])
        r.ljs("run", "f1", "S1")
        self.assertEqual(self.read(r, "a.txt"), ["a"])
        self.assertEqual(self.read(r, "b.txt"), ["b"])

    def test_flaky_pass_keeps_only_passing_attempt(self):
        cmd = ('n=$(cat "$LJS_EVIDENCE/../n" 2>/dev/null || echo 0); echo $((n+1)) > "$LJS_EVIDENCE/../n"; '
               'echo "run$((n+1))" >> "$LJS_EVIDENCE/log.txt"; test $n -ge 1')
        r = self.layer([cmd])
        rc, out = r.ljs("run", "f1", "S1")
        self.assertIn("FLAKY", out)
        self.assertEqual(self.read(r, "log.txt"), ["run2"])


class SmallFindings(Mk):
    def commit(self, r, msg):
        import subprocess
        subprocess.run(["git", "-C", r.git_root, "add", "-A"], check=True)
        subprocess.run(["git", "-C", r.git_root, "commit", "-qm", msg], check=True)

    def test_run_refuses_feature_not_in_progress(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        rc, out = r.ljs("run", "f1", "S1", "--cmd", "true")
        self.assertNotEqual(rc, 0)
        self.assertIn("in_progress", out)
        self.assertEqual(r.feature("f1").get("evidence", []), [])

    def test_skill_only_change_triggers_when(self):
        r = self.mk(ladder({"when": {"paths": ["src/**"]}}))
        make_skill(r)
        r.write("src/a.txt", "a\n")
        self.commit(r, "base")
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        rc, out = r.ljs("run", "f1", "B3")
        self.assertIn("skipped", out)
        r.write(SK + "/features/x.md", "new\n")
        rc, out = r.ljs("run", "f1", "B3")
        self.assertNotIn("skipped", out)
        self.assertEqual(rc, 0, out)

    def test_old_rerun_logs_removed_on_next_run(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        flag = os.path.join(r.root, "..", "flag-%d" % os.getpid())
        lad = {"version": 1, "layers": {"S1": {"run": ['test -f "%s"' % flag], "flaky_retries": 2}}}
        r.write(".ljs/ladder.json", json.dumps(lad))
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        rc, _ = r.ljs("run", "f1", "S1")
        self.assertEqual(rc, 1)
        cache = ljs.cache_dir(r.root)
        logs = lambda: sorted(x for x in os.listdir(cache) if "rerun" in x)
        self.assertEqual(logs(), ["f1-S1-0-rerun1.log", "f1-S1-0-rerun2.log"])
        open(flag, "w").close()
        self.addCleanup(os.remove, flag)
        rc, _ = r.ljs("run", "f1", "S1")
        self.assertEqual(rc, 0)
        self.assertEqual(logs(), [])


class LayerSince(Mk):
    OLD = "2020-01-01T00:00:00Z"

    def set_feature(self, r, fid, **kw):
        p = os.path.join(r.root, ".ljs", "features.json")
        data = json.load(open(p))
        f = next(x for x in data["features"] if x["id"] == fid)
        f.update(kw)
        json.dump(data, open(p, "w"))

    def passing(self, r, fid, layers, ts):
        sha = ljs.short_sha(r.root)
        ev = [f"2026-01-01: {l} ok — exit 0 @ {sha} tree:abcdef123456" for l in layers]
        self.set_feature(r, fid, status="passing", started_ts=ts, evidence=ev)

    def test_old_passing_feature_is_not_required_to_have_new_layer(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}, "default_verify": ["S1"]})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        self.passing(r, "f1", ["S1"], self.OLD)
        rc, out = r.ljs("setup", "apply", "--set", "B3=true")
        self.assertEqual(rc, 0, out)
        lad = ljs.load_ladder(r.root)
        self.assertIn("B3", lad["default_verify"])
        import subprocess
        subprocess.run(["git", "-C", r.git_root, "add", "-A"], check=True)
        subprocess.run(["git", "-C", r.git_root, "commit", "-qm", "ladder"], check=True)
        self.assertRegex(lad["layers"]["B3"]["since"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        rc, out = r.ljs("check")
        self.assertEqual(rc, 0, out)
        r.ok("add", "f2", "--title", "t", "--behavior", "b")
        r.ok("start", "f2")
        self.assertIn("B3", ljs.layers_for(lad, r.feature("f2")))
        self.passing(r, "f2", ["S1"], r.feature("f2")["started_ts"])
        rc, out = r.ljs("check")
        self.assertEqual(rc, 1)
        self.assertIn("f2: passing without evidence for B3", out)

    def test_legacy_ladder_without_since_requires_all(self):
        lad = {"version": 1, "layers": {"S1": {"run": ["true"]}, "B3": {"run": ["true"]}}}
        f = {"id": "f", "status": "passing", "started_ts": self.OLD}
        self.assertEqual(ljs.layers_for(lad, f), ["B3", "S1"])

    def test_since_skips_features_started_before_or_without_timestamp(self):
        lad = {"version": 1, "layers": {"S1": {"run": ["true"]}, "B3": {"run": ["true"], "since": "2026-06-01T00:00:00Z"}}}
        self.assertEqual(ljs.layers_for(lad, {"status": "in_progress", "started_ts": self.OLD}), ["S1"])
        self.assertEqual(ljs.layers_for(lad, {"status": "passing"}), ["S1"])
        self.assertEqual(ljs.layers_for(lad, {"status": "in_progress", "started_ts": "2026-06-01T00:00:00Z"}), ["B3", "S1"])
        self.assertEqual(ljs.layers_for(lad, {"status": "not_started"}), ["B3", "S1"])

    def test_explicit_verification_ignores_since(self):
        lad = {"version": 1, "layers": {"B3": {"run": ["true"], "since": "2999-01-01T00:00:00Z"}}}
        self.assertEqual(ljs.layers_for(lad, {"status": "passing", "verification": ["B3"]}), ["B3"])

    def test_start_records_started_ts(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        self.assertRegex(r.feature()["started_ts"], r"Z$")


class SkillCommitted(Mk):
    def test_doctor_warns_while_untracked_then_ok(self):
        import subprocess
        r = self.mk(ladder())
        make_skill(r)
        rc, res = doctor(r)
        self.assertEqual(res["skill commit B3"]["status"], "warn")
        self.assertIn("commit", res["skill commit B3"]["message"])
        subprocess.run(["git", "-C", r.git_root, "add", "-A"], check=True)
        subprocess.run(["git", "-C", r.git_root, "commit", "-qm", "skill"], check=True)
        rc, res = doctor(r)
        self.assertEqual(res["skill commit B3"]["status"], "ok")
        r.write(SK + "/SKILL.md", SKILL_MD + "more\n")
        rc, res = doctor(r)
        self.assertEqual(res["skill commit B3"]["status"], "warn")

    def test_start_warns_on_uncommitted_skill(self):
        r = self.mk(ladder())
        make_skill(r)
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        out = r.ok("start", "f1")
        self.assertIn("uncommitted", out)


class Gates(Mk):
    def blocked(self, r, rel):
        with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(io.StringIO()):
            return guard.main(["check", os.path.join(r.root, rel)]) == 2

    def test_skill_dir_is_gate_and_justification_unlocks(self):
        r = self.mk(ladder())
        make_skill(r)
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        self.assertTrue(self.blocked(r, SK + "/scripts/verify.sh"))
        r.ok("attempt", "f1", "B3", "--what-failed", "a", "--why", "b", "--what-changed", "c",
             "--justification", "verify.sh drifted from the API")
        self.assertFalse(self.blocked(r, SK + "/scripts/verify.sh"))

    def test_weakening_flags_skill_script_change(self):
        r = self.mk(ladder())
        make_skill(r)
        import subprocess
        subprocess.run(["git", "-C", r.git_root, "add", "-A"], check=True)
        subprocess.run(["git", "-C", r.git_root, "commit", "-qm", "skill"], check=True)
        r.ok("add", "f1", "--title", "t", "--behavior", "b")
        r.ok("start", "f1")
        r.write(SK + "/scripts/verify.sh", "#!/bin/sh\nexit 0\n")
        rc, out = r.ljs("check")
        self.assertEqual(rc, 1, out)
        self.assertIn("verify.sh", out)


class SetupFlags(Mk):
    def apply(self, r, *a):
        return r.ljs("setup", "apply", *a)

    def test_skill_when_requires_decline(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        rc, out = self.apply(r, "--set", "B3=" + SK + "/scripts/verify.sh all", "--skill", "B3=" + SK,
                             "--when", "B3=cmd/**,internal/**", "--requires", "B3=docker,curl",
                             "--decline", "formal")
        self.assertEqual(rc, 0, out)
        lad = ljs.load_ladder(r.root)
        b3 = lad["layers"]["B3"]
        self.assertEqual(b3["skill"], SK)
        self.assertEqual(b3["when"], {"paths": ["cmd/**", "internal/**"]})
        self.assertEqual(b3["requires"], ["docker", "curl"])
        self.assertEqual(lad["setup"]["declined"], ["formal"])

    def test_skill_flag_needs_existing_layer(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        rc, out = self.apply(r, "--skill", "NOPE=" + SK)
        self.assertNotEqual(rc, 0)

    def test_decline_rejects_unknown(self):
        r = self.mk({"version": 1, "layers": {"S1": {"run": ["true"]}}})
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.apply(r, "--decline", "bogus")


if __name__ == "__main__":
    unittest.main()
