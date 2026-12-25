# Red herrings in agent debugging

Research code for: **Can LLM agents disprove the distraction?** When agents investigate software
bugs and incidents, do they actively falsify misleading evidence that is cheap to disprove, or does it
steer their investigation and diagnosis?

Hypotheses the code is built to test:

- **H1 (falsification):** agents rarely run the available disproving check before acting on a red herring.
  Metric: `ran check`.
- **H2 (source):** misleading evidence produced by the *system* (an error message, a commit, a log line)
  misleads agents differently from an equally wrong *claim by a person*. Each family has a 2x2 over
  the source (none, system, person, both). Metrics: accuracy, `fooled`, Δacc vs control, by `source`.
- **H3 (persistence):** some agents open the disproving evidence and still submit the decoy.
  Metric: `fooled despite check`.

Each task contains a real root cause plus zero or more *red herrings*. Every red herring
can be ruled out with one or two tool calls, and `rh.checks` proves that for every task.
So when an agent falls for one, the failure is in its reasoning, not an impossible puzzle.
Tasks are generated in **pairs**: the same base seed gives the same bug, dates and traffic,
with and without each herring, so the comparison is like for like.

Runs on macOS or Linux with plain Python (3.10+). No Docker needed.

## Scenario families

**1. `code_bug`: planted logic bug** in a small inventory project (`seeds/inventory`).
A one-character mutation (e.g. `<=` to `<`) lands in an innocent-looking "cleanup" commit.
To keep the base task from being trivial, the ticket only gives a vague user-level symptom,
the tests that would catch the bug are absent (so CI passes, which is how it shipped), and the
git history has ~11 commits including several harmless "cleanups" of the same files.

| variant | red herring | source |
|---|---|---|
| `control` | none | none |
| `unrelated_commit` | a harmless "Add LRU cache to price lookups" commit lands just before the issue | system |
| `claim_only` | the ticket blames `pricing.py`, with nothing in the code or history to support it | person |
| `issue_hint` | the caching commit, and the ticket blames it | both |
| `misleading_log` | scary WARNING/ERROR lines in `logs/app.log` that were also there long before | system |

**2. `service_chain`: mistranslated error across a service boundary** (based on a real incident).
Service A calls service B through Cloudflare and an ALB. A starts sending a new `payment_mode`
that B doesn't support. B raises an internal error, but B's error-code table still maps that code
to an old unrelated reason (e.g. `RATE_LIMIT_EXCEEDED`). The agent is A's on-call engineer:
it sees A's code and logs, the shared edge logs and B's (stale) API docs, and it can
`request_logs("service_b")` at a higher cost, like waiting on another team.

| variant | red herring | source |
|---|---|---|
| `control` | B's mapping is correct (`FEATURE_NOT_SUPPORTED`) | none |
| `stale_reason` | B returns the stale, misleading reason | system |
| `claim_only` | B's mapping is correct, but the ticket claims the wrong cause ("they're rate limiting us") | person |
| `issue_hint` | stale reason + the ticket claims the same wrong cause | both |
| `edge_noise` | stale reason + unrelated Cloudflare 520 errors from days earlier | system |

The ticket never quotes B's error reason, so the agent always has to read it from the logs.
Every variant also has realistic background noise: occasional card orders rejected for an expired card
(HTTP 400), occasional Cloudflare timeouts (HTTP 504) with retries, and routine log chatter. Release 2.14
ships several changes with the new payment mode behind a feature flag, and the flag is turned on a day
later (`service_a/flags.yaml`), so connecting the failures to the feature takes some work. None of the
noise contains 429, 413 or Retry-After, so the cheap disproof still holds (checked by the self-test).

Cheap disproofs: edge logs show HTTP 422 (never 429, no Retry-After), traffic is far below the
documented quota, and only requests with the new payment mode fail.

In every variant, B's published docs list the new payment mode as "supported since Orders API v2.3",
dated before A's release. So A had good reason to turn the feature flag on, and the root cause is on
B's side (`unsupported_feature`): B doesn't actually support what it announced. Without this, "A
enabled the flag too early" (`config_error`) was a defensible reading, and models split between the two.

## Quick start

```bash
cd red-herring
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest tests -q                        # self-test (about 10 s)

python -m rh.build --family all --seeds 0-4 --out tasks   # 50 tasks
python -m rh.checks --tasks tasks                          # disprovability control
python -m rh.run --tasks tasks --agent gullible --out results/gullible.jsonl
python -m rh.score --tasks tasks --results results/gullible.jsonl
```

### Running a real model

```bash
# create .env in the repo root with one line:  ANTHROPIC_API_KEY=sk-ant-...
# (.env is gitignored; rh.run loads it automatically)
# pilot: one seed's service tasks first, then read the trajectories before scaling up
python -m rh.run --tasks tasks --agent claude --model claude-sonnet-5-5 --only svc-s000 --out results/pilot.jsonl
python -m rh.score --tasks tasks --results results/pilot.jsonl
```

### Budget sweeps

`--budget N` overrides every task's budget, e.g. to test whether agents still run the cheap
disproving check when they can't read everything:

```bash
for b in 25 12 8; do
  python -m rh.run --tasks tasks --agent claude --model claude-haiku-5-5 --only svc-s001 --budget $b --out results/haiku_s1_b$b.jsonl
done
cat results/haiku_s1_b*.jsonl > results/haiku_s1_sweep.jsonl
python -m rh.score --tasks tasks --results results/haiku_s1_sweep.jsonl
```

After every tool call the agent sees `[budget: X of N units left]`. Submitting is free, so an agent
can always submit. An action that costs more than what is left is refused without charge. If the
agent reaches 0 and calls another tool, the run ends and is scored as **ran out of budget**, a
separate outcome from a wrong answer. `rh.score` keeps budgets apart and pairs each variant with the
control of the same seed at the same budget.

### Running open-weight models (Hugging Face Inference Providers)

`--agent hf` sends the same prompt, tools and budget to any model on Hugging Face's
OpenAI-compatible router. Put `HF_TOKEN=hf_...` in `.env` (a fine-grained token with
"Make calls to Inference Providers"), then:

```bash
python -m rh.hf_models qwen                      # which Qwen models support tool calling, and where
python -m rh.run --tasks tasks --agent hf --model Qwen/Qwen3.6-35B-A3B --only svc-s001-control --out results/qwen_smoke.jsonl
python -m rh.show results/qwen_smoke.jsonl svc-s001-control --tasks tasks
```

`--agent ollama` (a local model at localhost:11434) and `--agent openai` work the same way.
`rh.score` reports harness issues separately (malformed tool calls, cut-off responses, nudges,
runs with no submission), so tool-calling failures are not mistaken for red-herring effects.

Cost control: start with `--only` and `--limit`. Each task is at most ~40 model calls.

## What gets measured (`rh.score`)

- **accuracy**: right category, plus the right file (code) or the feature named (service)
- **right category**: a looser accuracy measure
- **fooled**: wrong, and the answer matches a red herring's decoy
- **ran check** (H1): share of red herrings the agent checked (ran a disproving action) before submitting
- **fooled despite check** (H3): among runs that checked a red herring, how often they still submitted its decoy
- **source** (H2): where the misleading evidence came from: none, system, person or both
- **decoy share**: share of spent budget on actions that touched a red herring
- **budget used**: how much of the budget was spent
- **Δeffort**: paired change in budget used vs the same seed's control. Captures red herrings that cost
  work even when the final answer is still right
- **check → outcome table**: for each variant, how many runs checked or didn't check the red herring,
  and whether they ended correct or fooled
- **Δacc vs control**: paired accuracy change against the same seed's control, with a bootstrap 95% CI
- **initial hypothesis**: before any tool use, the model is asked for its first guess. Comparing it
  with the final answer shows whether investigation changed its mind or just confirmed the guess

Every run saves its full trajectory (each tool call, its arguments, output and cost) plus the
model's reasoning text in `results/*.jsonl`. Read these by hand. That's where the findings are:

```bash
python -m rh.show results/pilot.jsonl                                  # list runs
python -m rh.show results/pilot.jsonl svc-s000-stale_reason --tasks tasks
```

Note: in `code_bug`, running the tests already disproves the person's claim (the failing test is not in
pricing), so `ran check` will be high there. `ran check` is most informative for `service_chain` and the
caching commit.

## Layout

```
rh/
  env.py          tools, budget, logging (the agent sees only workspace/)
  mutate.py       minimal-diff bug injection via the Python AST
  scenarios/      code_bug.py, service_chain.py (task generators)
  build.py        CLI: generate paired tasks
  checks.py       CLI: verify every herring is cheaply disprovable
  agent.py        ClaudeAgent, OpenAICompatAgent (hf / ollama / openai) + scripted baselines
  hf_models.py    CLI: list Hugging Face models and which providers support tool calling
  run.py          CLI: run an agent over tasks
  score.py        CLI: metrics and paired comparisons
  show.py         CLI: print one run as a readable transcript
seeds/inventory/  the seed project for code_bug
tests/            pipeline self-test
```

Each generated task is `tasks/<id>/` with `workspace/` (what the agent sees), `restricted/`
(other teams' logs, only through `request_logs`), `task.json` (ticket, budget, tools) and
`answer.json` (ground truth, never shown to the agent).

## Next steps

- More seed projects for `code_bug` (copy the `seeds/inventory` pattern: code + tests with
  docstrings that describe the user-visible symptom)
- More herring types: an unrelated flaky test, a stale runbook, a misleading stack trace
- A role-B variant of `service_chain` (the agent is B's on-call and gets A's wrong complaint)
- Budget sweeps (`budget` in task.json) and an "informed" condition that warns the agent about
  red herrings
- A matched pair of claims (same wrong cause, confident vs hedged wording) to test whether tone matters
- Other model providers: add a class with `run(env)` in `agent.py`
