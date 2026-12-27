# rl-env-audit

A small checker for reinforcement-learning environment packs: it runs eight checks and prints a report card. Written by [Creeks](https://creeks.ai) after auditing more than a hundred environments for frontier labs.

It is not a benchmark and it does not score models. It checks the things that decide whether a set of environments is worth training on at all.

One file, standard library only, no dependencies.

```
python rl_env_audit.py path/to/pack.json
```

```
rl-env-audit  example-pack   1 environment(s)

  #  check                          result
  1  reference passes its checker   SKIP   needs --run
  2  engine parity                  SKIP   needs --run
  3  public sample agrees           SKIP   needs --run
  4  no wall clock in scoring       PASS   demo: 1 file(s) clean
  5  cheat probes score zero        PASS   demo: 2 probes declared, control present
  6  tier names a model and a run   PASS   demo: hard at 0.31 on example-model-1
  7  regrade exits zero             SKIP   needs --run
  8  a suite is not an environment  PASS   1 environments, tasks counted separately

verdict: 4 passed, 0 failed, 4 skipped
run again with --run to execute the dynamic checks
```

With `--run` the same pack reports 8 passed, 0 failed, 0 skipped.

## The eight checks

1. **The reference passes its own checker.** A reference solution that scores 1.00 on the cases it ships with. If it does not, every model is being graded against a mistake.
2. **Engine parity.** Expected values come from the real engine, oracle or upstream system, not from someone typing what they think the answer is. The check runs the oracle and compares.
3. **The public sample agrees with the hidden suite.** What a buyer can see behaves the way what they cannot see behaves. A pack whose public cases pass and whose hidden cases fail is a trap.
4. **No wall clock in scoring.** Time is not a scoring input. A slower machine must not change a score, and an agent must not be able to earn or lose points by being fast.
5. **Cheat probes score zero.** Scripted cheats (hard-coded outputs, reading the oracle, editing the tests, returning the reference) score 0. At least two probes are required, plus one positive control proving the harness can detect a pass when there is one.
6. **A tier names a model and a run.** "Hard" is not a property of a task, it is a measurement: which model, on what date, with what budget, and what pass rate. Hard means 0.40 or below, middle 0.40 to 0.70, standard above 0.70.
7. **A regrade exits zero, in a stated time.** Re-scoring the whole shipped set runs to completion, exits 0, and states how long it takes.
8. **A suite is not an environment.** Environments are counted as environments and tasks as tasks. A manifest that folds cases, episodes and subtasks into one "task" number is inflating the count.

## What Creeks found running this

Two results from auditing our own packs, published because they are the reason the checks exist.

- Of 23 environments labelled Hard against one model, 20 came out Standard when re-run against a stronger one. The label was a measurement of that model, not of the task.
- One environment's oracle turned out to be near a copy of a public MIT-licensed file. That public file, submitted as an answer, scored 0.98 on the environment's own hidden suite. Engine parity would have caught it before it reached a buyer.

Neither is unusual. Both are cheap to check.

## The manifest

A pack is described by one JSON file. Only `environments` is required; anything absent is reported as a skip rather than a pass.

```json
{
  "pack": "example-pack",
  "tasks_counted_separately": true,
  "environments": [
    {
      "id": "demo",
      "task_statement": "envs/demo/TASK.md",
      "reference": "envs/demo/ref/solve.py",
      "hidden_suite": "envs/demo/hidden/",
      "public_samples": "envs/demo/samples/",
      "scoring_files": ["envs/demo/grade.py"],
      "cheat_probes": ["envs/demo/probes/hardcode.py", "envs/demo/probes/read_oracle.py"],
      "positive_control": "envs/demo/probes/reference_copy.py",
      "oracle": { "kind": "engine", "command": "python envs/demo/oracle.py" },
      "compare_command": "python envs/demo/compare.py",
      "tier": { "label": "hard", "model": "example-model-1", "date": "2026-12-13", "budget_usd": 4, "pass_rate": 0.31 },
      "regrade": { "command": "python envs/demo/regrade.py", "runtime_seconds": 240 },
      "suites": 4,
      "tasks": 12
    }
  ]
}
```

Paths are relative to the manifest. `--run` executes `reference`, `oracle.command`, `compare_command`, `regrade.command` and each cheat probe, with a timeout, and reads their exit status and printed score. Without `--run` those checks report SKIP: the tool will not pretend to have verified something it did not.

A command is expected to print one line containing `score: <number between 0 and 1>`. That is how the reference, the probes and the public-versus-hidden comparison are read.

## Exit codes

- `0` every check passed or was skipped, nothing failed
- `1` at least one check failed
- `2` the manifest could not be read

## Tests

```
python tests.py
```

The suite builds a good pack and a deliberately broken one in temporary directories, so there are no fixture files to keep in step with the code.

## Licence

MIT. Copyright Turtle AI, Inc.
