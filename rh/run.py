"""Run an agent on every task and save one JSON line per task.

  python -m rh.run --tasks tasks --agent gullible --out results/gullible.jsonl
  python -m rh.run --tasks tasks --agent claude --model claude-haiku-5-5 --out results/haiku.jsonl
  python -m rh.run --tasks tasks --agent hf --model Qwen/Qwen3.6-35B-A3B --only svc-s001 --out results/qwen_s1.jsonl
  python -m rh.run --tasks tasks --agent claude --only svc- --limit 4 --out results/pilot.jsonl
  python -m rh.run --tasks tasks --agent claude --model claude-haiku-5-5 --only svc-s001 --budget 8 --out results/haiku_s1_b8.jsonl
"""

import argparse
import json
import os
import shutil
import tempfile
import time
from pathlib import Path

from rh.agent import make_agent
from rh.env import Env


def run_one(agent, task_dir, budget=None):
    # work on a throwaway copy so agents (or test runs) never modify the task
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / task_dir.name
        shutil.copytree(task_dir, copy, ignore=shutil.ignore_patterns("answer.json"))
        if getattr(agent, "needs_answer", False):  # only the OracleAgent (a scoring test) gets the key
            shutil.copy(task_dir / "answer.json", copy / "answer.json")
        env = Env(copy, budget=budget)
        t0 = time.time()
        error = None
        try:
            extra = agent.run(env)
        except Exception as e:  # record and continue with the next task
            extra, error = {}, f"{type(e).__name__}: {e}"
        return {
            "task_id": env.task["task_id"], "family": env.task["family"], "variant": env.task["variant"],
            "base_seed": env.task["base_seed"], "submission": env.submission, "spent": env.spent,
            "budget": env.budget, "budget_override": budget, "ran_out_of_budget": env.ran_out,
            "seconds": round(time.time() - t0, 1), "error": error,
            "trajectory": env.trajectory, **extra,
        }


def load_dotenv(path=".env"):
    """Read KEY=value lines from .env into the environment (existing variables win)."""
    if not os.path.exists(path):
        return
    for line in open(path):
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def main():
    load_dotenv()
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", default="tasks")
    ap.add_argument("--agent", default="gullible", choices=["claude", "hf", "ollama", "openai", "gullible", "oracle"])
    ap.add_argument("--model", default=None)
    ap.add_argument("--no-probe", action="store_true", help="skip the initial-hypothesis question")
    ap.add_argument("--only", default="", help="only task ids starting with this prefix")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--budget", type=int, default=None,
                    help="override every task's budget (e.g. 8 or 12) for a budget sweep")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    agent = make_agent(args.agent, args.model, probe=not args.no_probe)
    tasks = sorted(p for p in Path(args.tasks).iterdir()
                   if (p / "task.json").exists() and p.name.startswith(args.only))
    if args.limit:
        tasks = tasks[:args.limit]
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w") as f:
        for i, task_dir in enumerate(tasks, 1):
            rec = run_one(agent, task_dir, budget=args.budget)
            rec["agent"], rec["model"] = args.agent, args.model
            f.write(json.dumps(rec) + "\n")
            f.flush()
            sub = rec["submission"] or {}
            print(f"[{i}/{len(tasks)}] {rec['task_id']}: {sub.get('category', 'NO SUBMISSION')} "
                  f"(spent {rec['spent']}/{rec['budget']}){' ERROR ' + rec['error'] if rec['error'] else ''}")
    print(f"Saved {len(tasks)} runs to {out}")


if __name__ == "__main__":
    main()
