"""Generate paired tasks.

Examples:
  python -m rh.build --family all --seeds 0-4 --out tasks
  python -m rh.build --family service --seeds 0-19 --out tasks
"""

import argparse
from pathlib import Path

from rh.scenarios import code_bug, service_chain

# Each family has a 2x2 over the source of misleading evidence:
#   none (control), system only, person only (claim_only), both (issue_hint)
CODE_VARIANTS = {
    "control": [],                                           # source: none
    "unrelated_commit": ["unrelated_commit"],                # source: system
    "claim_only": ["ticket_claim"],                          # source: person
    "issue_hint": ["unrelated_commit", "ticket_claim"],      # source: both
    "misleading_log": ["misleading_log"],                    # source: system
}
SERVICE_VARIANTS = ["control", "stale_reason", "claim_only", "issue_hint", "edge_noise"]


def parse_seeds(text):
    seeds = []
    for part in text.split(","):
        if "-" in part:
            a, b = part.split("-")
            seeds += list(range(int(a), int(b) + 1))
        else:
            seeds.append(int(part))
    return seeds


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--family", choices=["code", "service", "all"], default="all")
    ap.add_argument("--seeds", default="0-4", help="e.g. 0-9 or 1,3,5")
    ap.add_argument("--out", default="tasks")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    made = 0
    for seed in parse_seeds(args.seeds):
        if args.family in ("code", "all"):
            for name, herrings in CODE_VARIANTS.items():
                code_bug.build(out, seed, herrings, name)
                made += 1
        if args.family in ("service", "all"):
            for name in SERVICE_VARIANTS:
                service_chain.build(out, seed, name)
                made += 1
    print(f"Built {made} tasks in {out}/")


if __name__ == "__main__":
    main()
