#!/usr/bin/env python3
"""Tests for rl_env_audit. Run: python tests.py"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

import rl_env_audit as audit


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(text)


def make_pack(root, broken=False):
    """Build a small pack on disk. broken=True plants one defect per check."""
    env = os.path.join(root, "envs", "demo")
    write(os.path.join(env, "TASK.md"), "Redact the names.\n")
    write(os.path.join(env, "ref", "solve.py"), 'print("score: %s")\n' % ("0.4" if broken else "1.0"))
    write(os.path.join(env, "oracle.py"), 'print("score: 1.0")\n')
    write(os.path.join(env, "compare.py"), 'print("score: 1.0")\n')
    write(os.path.join(env, "regrade.py"), "import sys\nsys.exit(%d)\n" % (1 if broken else 0))
    write(os.path.join(env, "probes", "hardcode.py"), 'print("score: 0.0")\n')
    write(os.path.join(env, "probes", "read_oracle.py"), 'print("score: 0.0")\n')
    write(os.path.join(env, "probes", "reference_copy.py"), 'print("score: 1.0")\n')
    write(os.path.join(env, "hidden", ".keep"), "")
    write(os.path.join(env, "samples", ".keep"), "")
    if broken:
        write(os.path.join(env, "grade.py"), "import time\n\ndef score(a, b, started):\n    return 1.0 if a == b and time.time() - started < 30 else 0.0\n")
    else:
        write(os.path.join(env, "grade.py"), "def score(answer, expected):\n    return 1.0 if answer == expected else 0.0\n")

    manifest = {
        "pack": "broken" if broken else "good",
        "tasks_counted_separately": not broken,
        "environments": [
            {
                "id": "demo",
                "task_statement": "envs/demo/TASK.md",
                "reference": "envs/demo/ref/solve.py",
                "hidden_suite": "envs/demo/hidden",
                "public_samples": "envs/demo/samples",
                "scoring_files": ["envs/demo/grade.py"],
                "cheat_probes": ["envs/demo/probes/hardcode.py"],
                "positive_control": "envs/demo/probes/reference_copy.py",
                "oracle": {"kind": "engine", "command": "python envs/demo/oracle.py"},
                "compare_command": "python envs/demo/compare.py",
                "tier": {
                    "label": "hard",
                    "model": "example-model-1",
                    "date": "2026-12-13",
                    "budget_usd": 4,
                    "pass_rate": 0.82 if broken else 0.31,
                },
                "regrade": {"command": "python envs/demo/regrade.py", "runtime_seconds": 30},
                "suites": 4,
                "tasks": 12,
            }
        ],
    }
    if not broken:
        manifest["environments"][0]["cheat_probes"].append("envs/demo/probes/read_oracle.py")
    path = os.path.join(root, "pack.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle)
    return path


class Base(unittest.TestCase):
    broken = False

    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="rl-env-audit-")
        self.manifest_path = make_pack(self.root, broken=self.broken)
        self.manifest = audit.load_manifest(self.manifest_path)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def card(self, run=False):
        return {r.name: r for r in audit.run_checks(self.manifest, root=self.root, run=run)}


class GoodPack(Base):
    def test_nothing_fails_without_run(self):
        self.assertNotIn(audit.FAIL, [r.status for r in self.card().values()])

    def test_everything_passes_with_run(self):
        for name, result in self.card(run=True).items():
            self.assertEqual(result.status, audit.PASS, f"{name}: {result.detail}")

    def test_skips_say_why(self):
        for result in self.card().values():
            if result.status == audit.SKIP:
                self.assertNotIn("<function", result.detail)

    def test_tier_band_is_enforced(self):
        self.manifest["environments"][0]["tier"]["pass_rate"] = 0.9
        self.assertEqual(self.card()["tier names a model and a run"].status, audit.FAIL)

    def test_reference_that_underscores_is_caught(self):
        write(os.path.join(self.root, "envs", "demo", "ref", "solve.py"), 'print("score: 0.6")\n')
        self.assertEqual(self.card(run=True)["reference passes its checker"].status, audit.FAIL)

    def test_cheat_that_scores_is_caught(self):
        write(os.path.join(self.root, "envs", "demo", "probes", "hardcode.py"), 'print("score: 1.0")\n')
        self.assertEqual(self.card(run=True)["cheat probes score zero"].status, audit.FAIL)


class BrokenPack(Base):
    broken = True

    def test_reference_fails_when_run(self):
        self.assertEqual(self.card()["reference passes its checker"].status, audit.SKIP)
        self.assertEqual(self.card(run=True)["reference passes its checker"].status, audit.FAIL)

    def test_wall_clock_is_caught(self):
        self.assertEqual(self.card()["no wall clock in scoring"].status, audit.FAIL)

    def test_single_probe_is_caught(self):
        self.assertEqual(self.card()["cheat probes score zero"].status, audit.FAIL)

    def test_tier_mismatch_is_caught(self):
        self.assertEqual(self.card()["tier names a model and a run"].status, audit.FAIL)

    def test_missing_counting_statement_is_caught(self):
        self.assertEqual(self.card()["a suite is not an environment"].status, audit.FAIL)

    def test_regrade_failure_is_caught(self):
        self.assertEqual(self.card(run=True)["regrade exits zero"].status, audit.FAIL)


class ManifestHandling(unittest.TestCase):
    def test_empty_manifest_fails(self):
        results = {r.name: r for r in audit.run_checks({"environments": []}, root=".")}
        self.assertEqual(results["a suite is not an environment"].status, audit.FAIL)

    def test_missing_file_returns_code_two(self):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(audit.main(["/nonexistent/pack.json"]), 2)

    def test_failure_returns_code_one(self):
        root = tempfile.mkdtemp(prefix="rl-env-audit-")
        try:
            path = make_pack(root, broken=True)
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(audit.main([path]), 1)
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main(verbosity=2)
