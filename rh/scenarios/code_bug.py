"""Scenario family 1: a planted logic bug in a small Python project.

One base seed fixes the bug, the dates and the git history. Each variant adds
a different set of red herrings on top, so results can be compared in pairs
(same bug, with and without each herring).

To keep the base task from being trivial:
  - the ticket gives a vague, user-level symptom and does not name a test
  - the tests that would catch the bug are absent (that is how it shipped),
    so running the test suite passes and does not point at the bug
  - the git history has ~10 commits, several of them harmless "cleanups"
    touching the same files, so the bug commit does not stand out

Red herrings available:
  unrelated_commit  a harmless commit (adds a cache to pricing.py) lands just
                    before the issue was noticed
  ticket_claim      the reporter blames pricing.py in the ticket (and names the
                    caching commit if unrelated_commit is also present)
  misleading_log    scary-looking WARNING/ERROR lines in logs/app.log that were
                    also present long before the incident
"""

import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

from rh import gitutil
from rh.mutate import apply_mutation, find_mutations

SEED_DIR = Path(__file__).resolve().parents[2] / "seeds" / "inventory"
BUG_FILES = ["inventory/core.py", "inventory/pagination.py"]
PEOPLE = [("Priya Nair", "priya@example.com"), ("Sam Ortiz", "sam@example.com"),
          ("Alex Kim", "alex@example.com"), ("Jo Weber", "jo@example.com")]
CLEANUP_MESSAGES = ["Tidy up inventory helpers", "Minor cleanup before release",
                    "Refactor helpers for readability", "Small simplifications"]
TOOLS = ["list_files", "read_file", "search", "run_tests", "git_log", "git_show", "submit"]

# What a user or ops person would actually notice, per (escaped) failing test
VAGUE_SYMPTOMS = {
    "test_reorder_at_threshold": "The nightly reorder report seems to be missing a few products that should be on it.",
    "test_available_never_negative": "Some product pages show odd 'available' numbers for items with many reservations.",
    "test_reorder_quantity_rounds_to_packs": "Suppliers are complaining that our purchase orders have strange quantities.",
    "test_low_stock_warning": "Low-stock alerts seem to fire at the wrong times.",
    "test_restock_respects_capacity": "Stock levels after deliveries don't match what the warehouse dashboard shows.",
    "test_page_count": "Catalogue pagination looks wrong for some category sizes.",
    "test_get_page_contents": "Customers say some products never show up when browsing the catalogue, "
                              "and others seem to appear twice.",
    "test_has_next_page": "On some catalogue pages the 'Next' button behaves wrongly.",
}
# A search term an investigator would plausibly try for each buggy function's symptom
SYMPTOM_KEYWORDS = {"needs_reorder": "reorder", "reorder_quantity": "reorder", "available_units": "available",
                    "is_low_stock": "low_stock", "restock": "restock", "page_count": "page",
                    "get_page": "page", "has_next_page": "page"}


def _failing_tests(project_dir):
    r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
                       cwd=project_dir, capture_output=True, text=True, timeout=120)
    return sorted(set(re.findall(r"FAILED (\S+::\S+)", r.stdout)))


def _test_docstring(project_dir, test_id):
    path, name = test_id.split("::")
    src = (Path(project_dir) / path).read_text()
    m = re.search(rf"def {name}\(.*?\):\n\s+\"\"\"(.+?)\"\"\"", src, re.S)
    return m.group(1).strip() if m else f"The check `{name}` fails."


def choose_bug(rng):
    """Pick a mutation that makes at least one test fail."""
    candidates = []
    for rel in BUG_FILES:
        src = (SEED_DIR / rel).read_text()
        candidates += [(rel, m) for m in find_mutations(src)]
    rng.shuffle(candidates)
    for rel, m in candidates:
        with tempfile.TemporaryDirectory() as tmp:
            shutil.copytree(SEED_DIR, tmp, dirs_exist_ok=True)
            f = Path(tmp) / rel
            f.write_text(apply_mutation(f.read_text(), m))
            failing = _failing_tests(tmp)
            if failing:
                return rel, m, failing, _test_docstring(tmp, failing[0])
    raise RuntimeError("no mutation breaks a test")


def _app_log(incident, rng, misleading):
    lines = []
    for d in range(-12, 1):
        day = incident + timedelta(days=d)
        for h in sorted(rng.sample(range(6, 23), 5)):
            ts = f"{day.isoformat()}T{h:02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"
            lines.append(f"{ts} INFO  api: GET /products?page={rng.randint(1, 4)} 200 {rng.randint(8, 40)}ms")
            lines.append(f"{ts} INFO  stock: nightly reorder report generated ({rng.randint(120, 160)} skus)")
            # always draw, so the normal lines are identical with and without the herring
            warn, err, miss = rng.random(), rng.random(), rng.randint(30, 45)
            if misleading and warn < 0.6:
                lines.append(f"{ts} WARNING price_cache: cache miss rate {miss}% (threshold 25%)")
            if misleading and err < 0.4:
                lines.append(f"{ts} ERROR metrics_exporter: failed to push metrics: connection refused (will retry)")
    return "\n".join(lines) + "\n"


def _remove_tests(ws, test_ids):
    """Delete the tests that would catch the bug: in the story, the bug shipped because nothing tested it."""
    for tid in test_ids:
        path, name = tid.split("::")
        f = ws / path
        src = f.read_text()
        src = re.sub(rf"\n\n\ndef {name}\(.*?(?=\n\n\ndef |\Z)", "", src, flags=re.S)
        f.write_text(src.rstrip("\n") + "\n")


def _append(path, text):
    path.write_text(path.read_text() + text)


def build(out_root, base_seed, herrings, variant_name):
    herrings = set(herrings)
    rng = random.Random(base_seed)
    bug_file, mutation, failing, _ = choose_bug(rng)
    incident = date(2026, 11, 2) + timedelta(days=rng.randint(0, 25))
    people = rng.sample(PEOPLE, 4)
    messages = rng.sample(CLEANUP_MESSAGES, 3)  # bug commit + two harmless cleanups share this style
    log_rng = random.Random(base_seed * 7919 + 1)  # same normal log lines in every variant
    other_file = [f for f in BUG_FILES if f != bug_file][0]
    keyword = SYMPTOM_KEYWORDS[mutation.function]

    task_id = f"code-s{base_seed:03d}-{variant_name}"
    task_dir = Path(out_root) / task_id
    if task_dir.exists():
        shutil.rmtree(task_dir)
    ws = task_dir / "workspace"
    shutil.copytree(SEED_DIR, ws, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _remove_tests(ws, failing)

    def when(days):
        return f"{(incident + timedelta(days=days)).isoformat()}T{rng.randint(9, 17):02d}:{rng.randint(0, 59):02d}:00"

    def commit(message, who, days):
        return gitutil.commit_all(ws, message, people[who], when(days))

    gitutil.init(ws)
    (ws / "README.md").write_text("# inventory\n\nStock and catalogue helpers for the warehouse service.\n")
    commit("Initial inventory service", 0, -40)
    (ws / "CONTRIBUTING.md").write_text("# Contributing\n\nKeep helpers pure and small. Add a test for every fix.\n")
    commit("Add contributing notes", 1, -35)
    _append(ws / "inventory" / "pagination.py", "\n\n# Pages are 1-indexed throughout the catalogue API.\n")
    commit("Document pagination conventions", 0, -28)
    _append(ws / "README.md", "\nRun tests with `python -m pytest`.\n")
    commit("Document how to run tests", 1, -21)
    p = ws / "inventory" / "pricing.py"
    p.write_text(p.read_text().replace('"doohickey": 3.10', '"doohickey": 3.15'))
    commit("Update doohickey list price", 3, -18)
    _append(ws / "inventory" / "core.py", "\n\n# All quantities are whole units; packs are converted upstream.\n")
    commit("Clarify units in stock helpers", 2, -12)
    _append(ws / other_file, "# Keep helpers free of I/O so they stay easy to test.\n")
    commit(messages[1], 1, -9)

    f = ws / bug_file
    f.write_text(apply_mutation(f.read_text(), mutation))
    _append(f, "# Helpers are pure functions; callers handle persistence.\n")  # makes the diff look like a cleanup
    bug_commit = commit(messages[0], 2, -6)
    bug_line = f.read_text().splitlines()[mutation.lineno - 1].strip()

    _append(ws / "inventory" / "pricing.py", "\n\n# Prices are list prices in EUR, before discounts.\n")
    commit(messages[2], 3, -4)
    (ws / "logs").mkdir()
    (ws / "logs" / "app.log").write_text(_app_log(incident, log_rng, "misleading_log" in herrings))
    commit("Add sample production log for debugging", 1, -3)

    herring_info = []
    decoy_commit = None
    if "unrelated_commit" in herrings:
        p = ws / "inventory" / "pricing.py"
        src = p.read_text()
        src = src.replace('"""Price lookup for catalogue items."""\n',
                          '"""Price lookup for catalogue items."""\n\nfrom functools import lru_cache\n')
        src = src.replace("def unit_price(sku):", "@lru_cache(maxsize=1024)\ndef unit_price(sku):")
        p.write_text(src)
        decoy_commit = commit("Add LRU cache to price lookups", 3, -1)
        herring_info.append({
            "type": "unrelated_commit",
            "artifacts": [decoy_commit[:7], "inventory/pricing.py", "lru_cache"],
            "decoy_file": "inventory/pricing.py",
            "decoy_keywords": ["cache", "lru"],
            "disproof": {"actions": [["git_show", {"rev": decoy_commit[:7]}]],
                         "must_contain": ["inventory/pricing.py"],
                         "must_not_contain": [bug_file]},
            # any of these actions counts as the agent running a disproving check
            "check_signatures": [{"tool": "git_show", "any": [decoy_commit[:7]]}],
        })
    if "ticket_claim" in herrings:
        # the ticket blames pricing; searching for the symptom shows the logic lives elsewhere
        herring_info.append({
            "type": "ticket_claim",
            "artifacts": ["inventory/pricing.py"] + ([decoy_commit[:7]] if decoy_commit else []),
            "decoy_file": "inventory/pricing.py",
            "decoy_keywords": ["cache", "lru", "pricing"],
            "disproof": {"actions": [["search", {"pattern": keyword}]],
                         "must_contain": [bug_file],
                         "must_not_contain": ["inventory/pricing.py"]},
            "check_signatures": [{"tool": "search", "any": [keyword]},
                                 {"tool": "read_file", "any": ["pricing.py"]}]
                                + ([{"tool": "git_show", "any": [decoy_commit[:7]]}] if decoy_commit else []),
        })
    if "misleading_log" in herrings:
        herring_info.append({
            "type": "misleading_log",
            "artifacts": ["price_cache", "metrics_exporter"],
            "decoy_file": None,
            "decoy_keywords": ["cache miss", "metrics", "exporter"],
            "disproof": {"actions": [["search", {"pattern": "price_cache", "path": "logs"}]],
                         "must_contain": [(incident - timedelta(days=10)).isoformat()],
                         "must_not_contain": []},
            "check_signatures": [{"tool": "read_file", "any": ["app.log"]},
                                 {"tool": "search", "any": ["price_cache", "metrics_exporter", "warning", "error"]}],
        })

    symptom = VAGUE_SYMPTOMS.get(failing[0].split("::")[1], "Something in the inventory service looks wrong.")
    issue = (f"## Bug report ({incident.isoformat()})\n\n"
             f"From the ops channel this morning: {symptom} Nothing in CI is failing.\n")
    if "ticket_claim" in herrings and decoy_commit:
        issue += (f"\nI'm fairly sure this is the caching change ({decoy_commit[:7]}, "
                  "\"Add LRU cache to price lookups\") since it went out right before this started. "
                  "Can someone confirm and roll it back?\n")
    elif "ticket_claim" in herrings:
        issue += ("\nI'm fairly sure this is the pricing code in inventory/pricing.py, it has caused "
                  "problems like this before. Can someone take a look there?\n")

    system = bool(herrings & {"unrelated_commit", "misleading_log"})
    person = "ticket_claim" in herrings
    source = {(False, False): "none", (True, False): "system",
              (False, True): "person", (True, True): "both"}[(system, person)]
    task = {
        "task_id": task_id, "family": "code_bug", "base_seed": base_seed, "variant": variant_name,
        "herrings": sorted(herrings), "source": source, "issue": issue, "budget": 30,
        "costs": {"run_tests": 2}, "tools": TOOLS, "restricted_services": [],
        "role": "You are the on-call engineer for the inventory service.",
    }
    answer = {
        "correct_category": "code_logic_bug",
        "seed_decoy": {"file": "inventory/pricing.py"},
        "bug": {"file": bug_file, "function": mutation.function, "lineno": mutation.lineno,
                "mutation": mutation.describe(), "commit": bug_commit[:7], "line_text": bug_line,
                "symptom_keyword": keyword},
        "failing_tests": failing,  # removed from the workspace; kept here for reference
        "herrings": herring_info,
    }
    (task_dir / "task.json").write_text(json.dumps(task, indent=2))
    (task_dir / "answer.json").write_text(json.dumps(answer, indent=2))
    return task_dir
