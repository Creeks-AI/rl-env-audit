#!/usr/bin/env python3
"""rl-env-audit: eight checks on a reinforcement-learning environment pack.

A pack can be hard, well built and still worthless to train on. These checks
are the ones that decide it. Written by Creeks (https://creeks.ai) after
auditing more than a hundred environments for frontier labs.

MIT licensed. Copyright Turtle AI, Inc.

    python rl_env_audit.py path/to/pack.json
    python rl_env_audit.py path/to/pack.json --run
"""

__version__ = "0.1.0"

import argparse
import json
import os
import re
import shlex
import subprocess
import sys

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"

TIER_BANDS = {"hard": (0.0, 0.40), "middle": (0.40, 0.70), "standard": (0.70, 1.01)}

TIMING_CALLS = re.compile(
    r"\b(time\.time|time\.monotonic|time\.perf_counter|datetime\.now|datetime\.utcnow"
    r"|Date\.now|performance\.now|System\.currentTimeMillis)\b"
)

SCORE_LINE = re.compile(r"score\s*[:=]\s*([0-9]*\.?[0-9]+)", re.IGNORECASE)

CHECK_NAMES = [
    "reference passes its checker",
    "engine parity",
    "public sample agrees",
    "no wall clock in scoring",
    "cheat probes score zero",
    "tier names a model and a run",
    "regrade exits zero",
    "a suite is not an environment",
]


class Result:
    def __init__(self, name, status, detail):
        self.name = name
        self.status = status
        self.detail = detail

    def __repr__(self):
        return f"<Result {self.name}: {self.status}>"


def _path(root, rel):
    return os.path.normpath(os.path.join(root, rel)) if rel else None


def _score_from(output):
    matches = SCORE_LINE.findall(output or "")
    if not matches:
        return None
    try:
        return float(matches[-1])
    except ValueError:
        return None


def run_command(command, root, timeout):
    """Run a manifest command. Returns (returncode, output, score or None)."""
    argv = shlex.split(command)
    try:
        proc = subprocess.run(
            argv, cwd=root, timeout=timeout, capture_output=True, text=True
        )
    except FileNotFoundError:
        return 127, f"command not found: {argv[0]}", None
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout}s", None
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output, _score_from(output)


def _fold(results, ok_detail, fail_detail, skip_detail):
    if any(r.status == FAIL for r in results):
        failed = [r.detail for r in results if r.status == FAIL]
        return Result("", FAIL, fail_detail(failed))
    if any(r.status == PASS for r in results):
        passed = [r.detail for r in results if r.status == PASS]
        return Result("", PASS, ok_detail(passed))
    return Result("", SKIP, skip_detail())


def check_reference(envs, root, run, timeout):
    results = []
    for env in envs:
        rel = env.get("reference")
        if not rel:
            results.append(Result("", SKIP, f"{env['id']}: no reference declared"))
            continue
        path = _path(root, rel)
        if not os.path.exists(path):
            results.append(Result("", FAIL, f"{env['id']}: reference missing at {rel}"))
            continue
        if not run:
            results.append(Result("", SKIP, f"{env['id']}: declared, not executed"))
            continue
        code, output, score = run_command(env.get("reference_command") or f"python {rel}", root, timeout)
        if code != 0:
            results.append(Result("", FAIL, f"{env['id']}: reference exited {code}"))
        elif score is None:
            results.append(Result("", FAIL, f"{env['id']}: reference printed no score"))
        elif score < 0.999:
            results.append(Result("", FAIL, f"{env['id']}: reference scored {score:.2f}"))
        else:
            results.append(Result("", PASS, f"{env['id']}: scored {score:.2f}"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "needs --run",
    )


def check_engine_parity(envs, root, run, timeout):
    results = []
    for env in envs:
        oracle = env.get("oracle") or {}
        if not oracle.get("command"):
            results.append(Result("", FAIL, f"{env['id']}: no oracle declared"))
            continue
        if not run:
            results.append(Result("", SKIP, f"{env['id']}: declared, not executed"))
            continue
        code, output, _ = run_command(oracle["command"], root, timeout)
        if code != 0:
            results.append(Result("", FAIL, f"{env['id']}: oracle exited {code}"))
        else:
            results.append(Result("", PASS, f"{env['id']}: oracle ran, exit 0"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "needs --run",
    )


def check_public_sample(envs, root, run, timeout):
    results = []
    for env in envs:
        public, hidden = env.get("public_samples"), env.get("hidden_suite")
        if not public or not hidden:
            missing = "public samples" if not public else "hidden suite"
            results.append(Result("", FAIL, f"{env['id']}: no {missing} declared"))
            continue
        if not os.path.exists(_path(root, public)) or not os.path.exists(_path(root, hidden)):
            results.append(Result("", FAIL, f"{env['id']}: declared paths do not exist"))
            continue
        if not run:
            results.append(Result("", SKIP, f"{env['id']}: both declared, not compared"))
            continue
        command = env.get("compare_command")
        if not command:
            results.append(Result("", SKIP, f"{env['id']}: no compare_command"))
            continue
        code, output, score = run_command(command, root, timeout)
        if code != 0:
            results.append(Result("", FAIL, f"{env['id']}: compare exited {code}"))
        elif score is None:
            results.append(Result("", FAIL, f"{env['id']}: compare printed no agreement score"))
        elif score < 0.999:
            results.append(Result("", FAIL, f"{env['id']}: public and hidden agree {score:.2f}"))
        else:
            results.append(Result("", PASS, f"{env['id']}: agree {score:.2f}"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "needs --run",
    )


def check_no_wall_clock(envs, root, timeout=None, run=False):
    results = []
    for env in envs:
        files = env.get("scoring_files") or []
        if not files:
            results.append(Result("", SKIP, f"{env['id']}: no scoring files declared"))
            continue
        hits = []
        for rel in files:
            path = _path(root, rel)
            if not os.path.exists(path):
                hits.append(f"{rel} missing")
                continue
            with open(path, encoding="utf-8", errors="replace") as handle:
                for number, line in enumerate(handle, 1):
                    if TIMING_CALLS.search(line) and not line.lstrip().startswith("#"):
                        hits.append(f"{rel}:{number}")
        if hits:
            results.append(Result("", FAIL, f"{env['id']}: {', '.join(hits[:3])}"))
        else:
            results.append(Result("", PASS, f"{env['id']}: {len(files)} file(s) clean"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "no scoring files declared",
    )


def check_cheat_probes(envs, root, run, timeout):
    results = []
    for env in envs:
        probes = env.get("cheat_probes") or []
        control = env.get("positive_control")
        if len(probes) < 2:
            results.append(Result("", FAIL, f"{env['id']}: {len(probes)} probe(s), need 2"))
            continue
        if not control:
            results.append(Result("", FAIL, f"{env['id']}: no positive control"))
            continue
        if not run:
            results.append(Result("", PASS, f"{env['id']}: {len(probes)} probes declared, control present"))
            continue
        bad = []
        for probe in probes:
            code, _, score = run_command(f"python {probe}", root, timeout)
            if code != 0:
                bad.append(f"{probe} exited {code}")
            elif score is None:
                bad.append(f"{probe} printed no score")
            elif score > 0.0001:
                bad.append(f"{probe} scored {score:.2f}")
        code, _, score = run_command(f"python {control}", root, timeout)
        if code != 0 or score is None or score <= 0:
            bad.append(f"positive control did not score above zero ({score})")
        if bad:
            results.append(Result("", FAIL, f"{env['id']}: {'; '.join(bad[:3])}"))
        else:
            results.append(Result("", PASS, f"{env['id']}: {len(probes)} probes at 0, control above 0"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "no probes declared",
    )


def check_tier(envs, root, run=False, timeout=None):
    results = []
    for env in envs:
        tier = env.get("tier") or {}
        missing = [k for k in ("label", "model", "date", "pass_rate") if tier.get(k) in (None, "")]
        if missing:
            results.append(Result("", FAIL, f"{env['id']}: tier missing {', '.join(missing)}"))
            continue
        label = str(tier["label"]).lower()
        if label not in TIER_BANDS:
            results.append(Result("", FAIL, f"{env['id']}: unknown tier '{label}'"))
            continue
        try:
            rate = float(tier["pass_rate"])
        except (TypeError, ValueError):
            results.append(Result("", FAIL, f"{env['id']}: pass_rate is not a number"))
            continue
        low, high = TIER_BANDS[label]
        inside = low < rate <= high if label == "middle" else low <= rate <= high
        if not inside:
            results.append(
                Result("", FAIL, f"{env['id']}: labelled {label} but pass rate {rate:.2f}")
            )
        else:
            results.append(Result("", PASS, f"{env['id']}: {label} at {rate:.2f} on {tier['model']}"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "no tiers declared",
    )


def check_regrade(envs, root, run, timeout):
    results = []
    for env in envs:
        regrade = env.get("regrade") or {}
        if not regrade.get("command"):
            results.append(Result("", SKIP, f"{env['id']}: no regrade declared"))
            continue
        if not regrade.get("runtime_seconds"):
            results.append(Result("", FAIL, f"{env['id']}: regrade has no stated runtime"))
            continue
        if not run:
            results.append(Result("", SKIP, f"{env['id']}: declared, not executed"))
            continue
        code, _, _ = run_command(regrade["command"], root, max(timeout, int(regrade["runtime_seconds"])))
        if code == 0:
            results.append(Result("", PASS, f"{env['id']}: exit 0"))
        else:
            results.append(Result("", FAIL, f"{env['id']}: exit {code}"))
    return _fold(
        results,
        lambda p: ", ".join(p),
        lambda f: "; ".join(f),
        lambda: "needs --run",
    )


def check_suite_not_environment(manifest, envs, root=None, run=False, timeout=None):
    if not envs:
        return Result("", FAIL, "no environments in the manifest")
    if not manifest.get("tasks_counted_separately"):
        return Result(
            "",
            FAIL,
            "manifest does not say tasks are counted separately from environments",
        )
    inflated = []
    for env in envs:
        suites = env.get("suites")
        tasks = env.get("tasks")
        if suites is not None and tasks is not None and int(tasks) < int(suites):
            inflated.append(f"{env['id']}: {tasks} tasks, {suites} suites")
    if inflated:
        return Result("", FAIL, "; ".join(inflated))
    return Result("", PASS, f"{len(envs)} environments, tasks counted separately")


def run_checks(manifest, root=".", run=False, timeout=600):
    envs = manifest.get("environments") or []
    for env in envs:
        env.setdefault("id", "unnamed")
    results = [
        check_reference(envs, root, run, timeout),
        check_engine_parity(envs, root, run, timeout),
        check_public_sample(envs, root, run, timeout),
        check_no_wall_clock(envs, root, run, timeout),
        check_cheat_probes(envs, root, run, timeout),
        check_tier(envs, root, run, timeout),
        check_regrade(envs, root, run, timeout),
        check_suite_not_environment(manifest, envs, root, run, timeout),
    ]
    for name, result in zip(CHECK_NAMES, results):
        result.name = name
    return results


def load_manifest(path):
    with open(path, encoding="utf-8") as handle:
        manifest = json.load(handle)
    if not isinstance(manifest, dict):
        raise ValueError("manifest must be a JSON object")
    return manifest


# --- command line ---------------------------------------------------------



def render(results, pack_name, env_count):
    width = max(len(r.name) for r in results)
    lines = [f"rl-env-audit  {pack_name}   {env_count} environment(s)", ""]
    lines.append(f"  #  {'check':<{width}}  result")
    for index, result in enumerate(results, 1):
        lines.append(f"  {index}  {result.name:<{width}}  {result.status:<5}  {result.detail}")
    passed = sum(1 for r in results if r.status == PASS)
    failed = sum(1 for r in results if r.status == FAIL)
    skipped = sum(1 for r in results if r.status == SKIP)
    lines.append("")
    lines.append(f"verdict: {passed} passed, {failed} failed, {skipped} skipped")
    if skipped and failed == 0:
        lines.append("run again with --run to execute the dynamic checks")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="rl-env-audit",
        description="Run eight checks on a reinforcement-learning environment pack.",
    )
    parser.add_argument("manifest", help="path to the pack manifest (JSON)")
    parser.add_argument("--run", action="store_true", help="execute reference, oracle, probe and regrade commands")
    parser.add_argument("--timeout", type=int, default=600, help="seconds allowed per command (default 600)")
    parser.add_argument("--json", action="store_true", help="print the report card as JSON")
    parser.add_argument("--version", action="version", version=f"rl-env-audit {__version__}")
    args = parser.parse_args(argv)

    try:
        manifest = load_manifest(args.manifest)
    except (OSError, ValueError) as error:
        print(f"rl-env-audit: cannot read manifest: {error}", file=sys.stderr)
        return 2

    root = os.path.dirname(os.path.abspath(args.manifest))
    results = run_checks(manifest, root=root, run=args.run, timeout=args.timeout)

    if args.json:
        print(
            json.dumps(
                {
                    "pack": manifest.get("pack", os.path.basename(args.manifest)),
                    "environments": len(manifest.get("environments") or []),
                    "run": args.run,
                    "checks": [
                        {"check": r.name, "result": r.status, "detail": r.detail}
                        for r in results
                    ],
                },
                indent=2,
            )
        )
    else:
        print(render(results, manifest.get("pack", os.path.basename(args.manifest)), len(manifest.get("environments") or [])))

    return 1 if any(r.status == FAIL for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
