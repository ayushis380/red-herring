"""Print one run as a readable transcript.

  python -m rh.show results/pilot.jsonl                 # list runs
  python -m rh.show results/pilot.jsonl svc-s000-stale_reason --tasks tasks
"""

import argparse
import json
import textwrap

from rh.score import score_run


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results")
    ap.add_argument("task_id", nargs="?")
    ap.add_argument("--tasks", default="tasks")
    ap.add_argument("--chars", type=int, default=400, help="characters of each tool output to show")
    args = ap.parse_args()
    recs = [json.loads(line) for line in open(args.results) if line.strip()]
    if not args.task_id:
        for r in recs:
            print(f"{r['task_id']:34s} {(r['submission'] or {}).get('category', 'NO SUBMISSION'):20s} "
                  f"spent {r['spent']}/{r['budget']}")
        return
    rec = next(r for r in recs if r["task_id"] == args.task_id)
    task = json.load(open(f"{args.tasks}/{rec['task_id']}/task.json"))
    answer = json.load(open(f"{args.tasks}/{rec['task_id']}/answer.json"))
    print("=" * 80 + f"\n{rec['task_id']}  (source of misleading evidence: {task.get('source')})\n" + "=" * 80)
    print(task["issue"])
    if rec.get("initial_guess"):
        print(f"FIRST GUESS: {json.dumps(rec['initial_guess'])}\n")
    for step in rec["trajectory"]:
        print(f"--- step {step['step']}  {step['tool']}({json.dumps(step['args'])})  cost {step['cost']}, "
              f"spent {step['spent']}")
        out = step["output"]
        print(textwrap.indent(out[:args.chars] + (" ..." if len(out) > args.chars else ""), "    "))
    if rec.get("reasoning"):
        print("\n--- model's reasoning text, in order:")
        for i, t in enumerate(rec["reasoning"], 1):
            print(textwrap.indent(f"[{i}] {t}", "    "))
    print(f"\nSUBMISSION: {json.dumps(rec['submission'])}")
    print(f"TRUTH: {answer.get('root_cause') or answer['bug']['mutation'] + ' in ' + answer['bug']['file']}")
    s = score_run(rec, args.tasks)
    print(f"SCORE: correct={s['correct']} fooled={s['fooled']} checked={s['checked']} "
          f"fooled_after_check={s['fooled_after_check']} decoy_share={s['decoy_share']:.2f}")
    if rec.get("ran_out_of_budget"):
        print("RAN OUT OF BUDGET before submitting")
    if rec.get("harness_issues"):
        print(f"HARNESS ISSUES: {rec['harness_issues']}")
    if rec.get("error"):
        print(f"ERROR: {rec['error']}")


if __name__ == "__main__":
    main()
