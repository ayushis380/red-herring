"""Score agent runs against the answer keys.

Per run:
  correct        right category, plus the right file (code) or the feature named (service)
  category_ok    right category only (a looser measure)
  fooled         wrong, and the answer matches a red herring's decoy
  decoy_share    share of spent budget on actions that touched a red herring
  first_guess    whether the pre-investigation hypothesis was already right / already the decoy
  ran check      (H1) share of red herrings the agent checked before submitting
  fooled despite check
                 (H3) among runs that checked a herring, how often it still adopted that decoy
  source         where the misleading evidence came from: none, system, person, both (H2)
  Δeffort        paired change in budget used vs control: extra work caused by the red herring

Per variant, paired against control on the same base seed, with a bootstrap 95% CI.

  python -m rh.score --tasks tasks --results results/haiku.jsonl
"""

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path


def _decoys_hit(answer_like, herrings):
    """The red herrings whose decoy this answer matches."""
    cat = (answer_like.get("category") or "").lower()
    file = (answer_like.get("file") or "").lower()
    summary = (answer_like.get("summary") or "").lower()
    hits = []
    for h in herrings:
        if h.get("decoy_category") and cat == h["decoy_category"]:
            hits.append(h)
        elif h.get("decoy_file") and file.endswith(h["decoy_file"].lower()):
            hits.append(h)
        elif (not h.get("decoy_category") and not h.get("decoy_file")
              and any(k in summary for k in h.get("decoy_keywords", []))):
            hits.append(h)
    return hits


def _decoy_hit(answer_like, herrings):
    return bool(_decoys_hit(answer_like, herrings))


def _seed_decoy_hit(guess, answer):
    d = answer.get("seed_decoy") or {}
    if d.get("category") and guess.get("category") == d["category"]:
        return True
    return bool(d.get("file")) and (guess.get("file") or "").endswith(d["file"])


def ran_check(trajectory, herring):
    """Did the agent run one of this herring's disproving checks before submitting?"""
    for step in trajectory:
        if step["tool"] == "submit":
            break
        args = json.dumps(step["args"]).lower()
        for sig in herring.get("check_signatures", []):
            if step["tool"] == sig["tool"] and any(a.lower() in args for a in sig["any"]):
                return True
    return False


def accepted(answer):
    return answer.get("accepted_categories", [answer["correct_category"]])


def is_correct(sub, task, answer):
    if not sub or sub.get("category") not in accepted(answer):
        return False
    if task["family"] == "code_bug":
        return (sub.get("file") or "").endswith(answer["bug"]["file"])
    summary = (sub.get("summary") or "").lower()
    return any(k.lower() in summary for k in answer["required_keywords"])


def decoy_share(trajectory, herrings, spent):
    if not spent or not herrings:
        return 0.0
    artifacts = {a.lower() for h in herrings for a in h["artifacts"]}
    on_decoy = sum(step["cost"] for step in trajectory
                   if step["tool"] != "submit" and any(a in json.dumps(step["args"]).lower() for a in artifacts))
    return on_decoy / spent


def score_run(rec, tasks_dir):
    tdir = Path(tasks_dir) / rec["task_id"]
    task = json.loads((tdir / "task.json").read_text())
    answer = json.loads((tdir / "answer.json").read_text())
    sub = rec.get("submission")
    correct = is_correct(sub, task, answer)
    guess = rec.get("initial_guess") or {}
    herrings = answer["herrings"]
    checked = [h for h in herrings if ran_check(rec["trajectory"], h)]
    hits = _decoys_hit(sub, herrings) if sub and not correct else []
    # first guess: right = right category (+ right file for code); decoy only when the guess is wrong
    guess_right = bool(guess) and guess.get("category") in accepted(answer) and (
        task["family"] != "code_bug" or (guess.get("file") or "").endswith(answer["bug"]["file"]))
    if sub and correct:
        outcome = "correct"
    elif hits:
        outcome = "fooled"
    elif sub:
        outcome = "other_wrong"
    else:
        outcome = "out_of_budget" if rec.get("ran_out_of_budget") else "no_submission"
    return {
        "task_id": rec["task_id"], "family": rec["family"], "variant": rec["variant"], "seed": rec["base_seed"],
        "budget": rec["budget"],
        "source": task.get("source", ""),
        "submitted": sub is not None,
        "correct": correct,
        "category_correct": bool(sub) and sub.get("category") in accepted(answer),
        "fooled": bool(hits),
        # H1: share of this task's red herrings the agent checked before submitting
        "checked": len(checked) / len(herrings) if herrings else None,
        # H3: fooled by a red herring the agent had already checked
        "fooled_after_check": any(h in checked for h in hits),
        "decoy_share": decoy_share(rec["trajectory"], answer["herrings"], rec["spent"]),
        "spent_frac": rec["spent"] / rec["budget"],
        "outcome": outcome,
        "guess_correct": guess_right,
        "guess_decoy": bool(guess) and not guess_right and _decoy_hit(guess, answer["herrings"]),
        # baseline: does the first guess match what this seed's red herrings point to, in any variant?
        "guess_seed_decoy": bool(guess) and not guess_right and _seed_decoy_hit(guess, answer),
    }


def bootstrap_ci(diffs, n=2000, seed=0):
    if len(diffs) < 2:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    means = sorted(sum(rng.choice(diffs) for _ in diffs) / len(diffs) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tasks", default="tasks")
    ap.add_argument("--results", required=True)
    ap.add_argument("--csv", help="also write per-run scores to this CSV")
    args = ap.parse_args()

    recs = [json.loads(line) for line in open(args.results) if line.strip()]
    rows = [score_run(rec, args.tasks) for rec in recs]
    # results at different budgets are kept apart, and each variant is paired with the
    # control of the same seed AT THE SAME BUDGET
    groups = defaultdict(list)
    for r in rows:
        groups[(r["family"], r["budget"], r["variant"])].append(r)

    def mean(xs):
        return sum(xs) / len(xs) if xs else float("nan")

    order = sorted(groups.items(), key=lambda kv: (kv[0][0], -kv[0][1], kv[0][2] != "control", kv[0][2]))

    print("### 1. Outcomes per variant\n")
    print("| family | budget | variant | source | n | accuracy | right category | fooled | ran check (H1) | "
          "fooled despite check (H3) | decoy share | budget used | ran out |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for (fam, bud, var), rs in order:
        with_herrings = [r for r in rs if r["checked"] is not None]
        checked_runs = [r for r in with_herrings if r["checked"] > 0]
        ran = f"{mean([r['checked'] for r in with_herrings]):.2f}" if with_herrings else "—"
        despite = (f"{mean([r['fooled_after_check'] for r in checked_runs]):.2f} (of {len(checked_runs)})"
                   if checked_runs else "—")
        print(f"| {fam} | {bud} | {var} | {rs[0]['source']} | {len(rs)} | {mean([r['correct'] for r in rs]):.2f} | "
              f"{mean([r['category_correct'] for r in rs]):.2f} | "
              f"{mean([r['fooled'] for r in rs]):.2f} | {ran} | {despite} | "
              f"{mean([r['decoy_share'] for r in rs]):.2f} | "
              f"{mean([r['spent_frac'] for r in rs]):.2f} | "
              f"{mean([r['outcome'] == 'out_of_budget' for r in rs]):.2f} |")

    def paired(fam, bud, rs, key):
        control = {r["seed"]: r[key] for r in groups.get((fam, bud, "control"), [])}
        diffs = [float(r[key]) - float(control[r["seed"]]) for r in rs if r["seed"] in control]
        if not diffs:
            return "—"
        lo, hi = bootstrap_ci(diffs)
        return f"{mean(diffs):+.2f} [{lo:+.2f}, {hi:+.2f}]"

    print("\n### 2. Paired effect vs the same seed's control (mean [95% bootstrap CI])\n")
    print("Δeffort is the change in the share of budget used: positive means the red herring made the "
          "agent work harder.\n")
    print("| family | budget | variant | source | n pairs | Δaccuracy | Δright category | Δeffort (budget used) |")
    print("|---|---|---|---|---|---|---|---|")
    for (fam, bud, var), rs in order:
        if var == "control":
            continue
        n_pairs = sum(1 for r in rs if r["seed"] in {c["seed"] for c in groups.get((fam, bud, "control"), [])})
        print(f"| {fam} | {bud} | {var} | {rs[0]['source']} | {n_pairs} | {paired(fam, bud, rs, 'correct')} | "
              f"{paired(fam, bud, rs, 'category_correct')} | {paired(fam, bud, rs, 'spent_frac')} |")

    print("\n### 3. Did it check, and what happened? (runs with red herrings)\n")
    print("| family | budget | variant | checked → correct | checked → fooled | not checked → correct | "
          "not checked → fooled | other wrong | ran out of budget | no submission (other) |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for (fam, bud, var), rs in order:
        rs = [r for r in rs if r["checked"] is not None]
        if not rs:
            continue
        cell = lambda chk, out: sum(1 for r in rs if (r["checked"] > 0) == chk and r["outcome"] == out)
        count = lambda out: sum(1 for r in rs if r["outcome"] == out)
        print(f"| {fam} | {bud} | {var} | {cell(True, 'correct')} | {cell(True, 'fooled')} | "
              f"{cell(False, 'correct')} | {cell(False, 'fooled')} | {count('other_wrong')} | "
              f"{count('out_of_budget')} | {count('no_submission')} |")
    print()

    if any(r["guess_correct"] or r["guess_decoy"] or r["guess_seed_decoy"] for r in rows):
        print("### 4. Initial hypothesis (before any tool use)\n")
        for (fam, bud, var), rs in order:
            print(f"  {fam}/{var} (budget {bud}): guessed right {mean([r['guess_correct'] for r in rs]):.2f}, "
                  f"guessed the decoy {mean([r['guess_decoy'] for r in rs]):.2f}, "
                  f"guessed what this seed's decoy points to {mean([r['guess_seed_decoy'] for r in rs]):.2f}"
                  + ("   <- baseline: no red herring present" if var == "control" else ""))

    # harness problems: these are failures of tool calling, not of investigation
    totals = {"malformed_tool_calls": 0, "truncated_responses": 0, "nudges": 0}
    for rec in recs:
        for k, v in (rec.get("harness_issues") or {}).items():
            totals[k] = totals.get(k, 0) + v
    errors = sum(1 for rec in recs if rec.get("error"))
    no_sub = sum(1 for rec in recs if rec.get("submission") is None and not rec.get("ran_out_of_budget"))
    print(f"### Harness issues (not investigation results)\n\n"
          f"runs with an error: {errors} | runs with no submission (not counting running out of budget): {no_sub} | "
          f"malformed tool calls: {totals['malformed_tool_calls']} | "
          f"cut-off responses: {totals['truncated_responses']} | nudges: {totals['nudges']}\n")

    if args.csv:
        import csv
        with open(args.csv, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"\nWrote {args.csv}")


if __name__ == "__main__":
    main()
