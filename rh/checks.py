"""Disprovability control: prove every red herring can be ruled out cheaply.

For each task this replays (1) each herring's cheap disproof and (2) a short
path to the real root cause, using the same tools the agent has, and checks
the expected evidence appears. If an agent later falls for a herring, this
shows it *could* have ruled it out within budget.

  python -m rh.checks --tasks tasks
"""

import argparse
import json
import sys
from pathlib import Path

from rh.env import Env


def _replay(task_dir, actions):
    env = Env(task_dir)
    env.budget = 10_000
    outs = [env.call(name, args) for name, args in actions]
    return "\n".join(outs).lower(), env.spent


def _check(text, must, must_not):
    return all(s.lower() in text for s in must) and not any(s.lower() in text for s in must_not)


def root_cause_path(task, answer):
    if task["family"] == "code_bug":
        bug = answer["bug"]
        # search for the symptom, then read the file it points to: the buggy line is visible there
        return ([["search", {"pattern": bug["symptom_keyword"]}], ["read_file", {"path": bug["file"]}]],
                [bug["file"], bug["line_text"]], [])
    return ([["request_logs", {"service": "service_b"}]], ["featurenotsupported"], [])


def check_task(task_dir):
    task = json.loads((task_dir / "task.json").read_text())
    answer = json.loads((task_dir / "answer.json").read_text())
    rows = []
    actions, must, must_not = root_cause_path(task, answer)
    text, cost = _replay(task_dir, actions)
    rows.append(("root_cause", _check(text, must, must_not), cost))
    for h in answer["herrings"]:
        d = h["disproof"]
        text, cost = _replay(task_dir, d["actions"])
        rows.append((h["type"], _check(text, d["must_contain"], d["must_not_contain"]), cost))
    return task, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", default="tasks")
    args = ap.parse_args()
    failures = 0
    print(f"{'task':34s} {'check':18s} {'ok':4s} cost")
    for task_dir in sorted(p for p in Path(args.tasks).iterdir() if (p / "task.json").exists()):
        task, rows = check_task(task_dir)
        for name, ok, cost in rows:
            failures += not ok
            print(f"{task['task_id']:34s} {name:18s} {'yes' if ok else 'NO':4s} {cost}  (budget {task['budget']})")
    print(f"\n{failures} failed checks")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
