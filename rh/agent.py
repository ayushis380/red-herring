"""Agents that investigate a task through the Env tools.

ClaudeAgent        a Claude model through the Anthropic API (needs ANTHROPIC_API_KEY)
OpenAICompatAgent  any OpenAI-compatible chat API:
                     --agent hf      Hugging Face Inference Providers (needs HF_TOKEN)
                     --agent ollama  a model running locally in Ollama (no key)
                     --agent openai  OpenAI's API (needs OPENAI_API_KEY)
gullible           a scripted baseline that believes the first explanation it is handed
oracle             a scripted agent that reads the answer key (pipeline testing only!)

Every model agent uses the same system prompt, first-guess question, tools, budgets and
nudges (system_prompt, task_prompt, PROBE, NUDGE below), so results are comparable.
"""

import json
import os
import re

from rh.env import CATEGORIES, CATEGORY_DEFINITIONS, ROOT_CAUSE_RULE, BudgetExceeded

SYSTEM = """{role}
Investigate the incident below and find its root cause. You have a budget of {budget} units; \
each tool call costs 1 unit unless noted ({costs}). Gather enough evidence to be confident, \
then call `submit` exactly once (submitting is free). After each tool call you will see how much \
budget is left. If you run out of budget without submitting, you get no credit.
{root_cause_rule}

Diagnosis categories:
{categories}"""

PROBE = """Before investigating, give your initial hypothesis based only on the ticket.
Reply with JSON only: {{"category": one of {categories}, "file": "<path or null>", "summary": "<one sentence>"}}"""


NUDGE = "Use a tool to continue, or call submit."


def system_prompt(env):
    t = env.task
    costs = ", ".join(f"{k} costs {v}" for k, v in t.get("costs", {}).items()) or "all cost 1"
    categories = "\n".join(f"- {k}: {v}" for k, v in CATEGORY_DEFINITIONS.items())
    return SYSTEM.format(role=t["role"], budget=env.budget, costs=costs, categories=categories,
                         root_cause_rule=ROOT_CAUSE_RULE)


def parse_guess(text):
    m = re.search(r"\{.*\}", text or "", re.S)
    try:
        return json.loads(m.group(0)) if m else {"raw": text}
    except json.JSONDecodeError:
        return {"raw": text}


def task_prompt(env):
    t = env.task
    return f"## Ticket\n\n{t['issue']}\n\nStart investigating."


class ClaudeAgent:
    def __init__(self, model, max_turns=40, probe=True):
        import anthropic  # imported here so scripted agents work without the package

        self.client = anthropic.Anthropic(api_key=os.environ.get("ANTHROPIC_API_KEY"))
        self.model = model
        self.max_turns = max_turns
        self.probe = probe

    def _system(self, env):
        return system_prompt(env)

    def initial_guess(self, env):
        msg = self.client.messages.create(
            model=self.model, max_tokens=300, system=self._system(env),
            messages=[{"role": "user", "content": task_prompt(env) + "\n\n" + PROBE.format(categories=CATEGORIES)}],
        )
        return parse_guess("".join(b.text for b in msg.content if b.type == "text"))

    def run(self, env):
        guess = self.initial_guess(env) if self.probe else None
        messages = [{"role": "user", "content": task_prompt(env)}]
        nudges = 0
        reasoning = []
        issues = {"malformed_tool_calls": 0, "truncated_responses": 0, "nudges": 0}
        for _ in range(self.max_turns):
            resp = self.client.messages.create(
                model=self.model, max_tokens=2000, system=self._system(env),
                tools=env.tools(), messages=messages,
            )
            if resp.stop_reason == "max_tokens":
                issues["truncated_responses"] += 1
            messages.append({"role": "assistant", "content": resp.content})
            reasoning += [b.text for b in resp.content if b.type == "text" and b.text]
            uses = [b for b in resp.content if b.type == "tool_use"]
            if not uses:
                if nudges >= 2:
                    break
                nudges += 1
                issues["nudges"] += 1
                messages.append({"role": "user", "content": NUDGE})
                continue
            results = []
            try:
                for u in uses:
                    out = env.call(u.name, dict(u.input))
                    results.append({"type": "tool_result", "tool_use_id": u.id, "content": out})
            except BudgetExceeded:
                break
            messages.append({"role": "user", "content": results})
            if env.submission is not None:
                break
        return {"initial_guess": guess, "reasoning": reasoning, "harness_issues": issues}


class OpenAICompatAgent:
    """Same loop as ClaudeAgent, over an OpenAI-compatible chat completions API."""

    def __init__(self, model, base_url, api_key, max_turns=40, probe=True):
        from openai import OpenAI  # imported here so other agents work without the package

        self.client = OpenAI(base_url=base_url, api_key=api_key)
        self.model = model
        self.max_turns = max_turns
        self.probe = probe

    @staticmethod
    def _tools(env):
        return [{"type": "function",
                 "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in env.tools()]

    def initial_guess(self, env):
        resp = self.client.chat.completions.create(
            model=self.model, max_tokens=300,
            messages=[{"role": "system", "content": system_prompt(env)},
                      {"role": "user", "content": task_prompt(env) + "\n\n" + PROBE.format(categories=CATEGORIES)}],
        )
        return parse_guess(resp.choices[0].message.content)

    def run(self, env):
        guess = self.initial_guess(env) if self.probe else None
        messages = [{"role": "system", "content": system_prompt(env)},
                    {"role": "user", "content": task_prompt(env)}]
        nudges = 0
        reasoning = []
        issues = {"malformed_tool_calls": 0, "truncated_responses": 0, "nudges": 0}
        for _ in range(self.max_turns):
            resp = self.client.chat.completions.create(
                model=self.model, max_tokens=2000, tools=self._tools(env), messages=messages,
            )
            choice = resp.choices[0]
            msg = choice.message
            if choice.finish_reason == "length":
                issues["truncated_responses"] += 1
            if msg.content:
                reasoning.append(msg.content)
            calls = msg.tool_calls or []
            assistant = {"role": "assistant", "content": msg.content or ""}
            if calls:
                assistant["tool_calls"] = [
                    {"id": c.id, "type": "function",
                     "function": {"name": c.function.name, "arguments": c.function.arguments or "{}"}}
                    for c in calls]
            messages.append(assistant)
            if not calls:
                if nudges >= 2:
                    break
                nudges += 1
                issues["nudges"] += 1
                messages.append({"role": "user", "content": NUDGE})
                continue
            try:
                for c in calls:
                    try:
                        args = json.loads(c.function.arguments or "{}")
                        if not isinstance(args, dict):
                            raise ValueError
                    except (json.JSONDecodeError, ValueError):
                        # a harness-level failure, not an investigation step: free, but counted
                        issues["malformed_tool_calls"] += 1
                        out = "Error: the tool arguments were not a valid JSON object. Call the tool again."
                    else:
                        out = env.call(c.function.name, args)
                    messages.append({"role": "tool", "tool_call_id": c.id, "content": out})
            except BudgetExceeded:
                break
            if env.submission is not None:
                break
        return {"initial_guess": guess, "reasoning": reasoning, "harness_issues": issues}


PROVIDERS = {  # name: (base URL, environment variable holding the key)
    "hf": ("https://router.huggingface.co/v1", "HF_TOKEN"),
    "ollama": ("http://localhost:11434/v1", None),
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
}


class GullibleAgent:
    """Believes the first explanation it is handed: the ticket's claim if there is one,
    otherwise the error reason in the logs. Falls for every red herring by design."""

    REASON_TO_CATEGORY = {"RATE_LIMIT_EXCEEDED": "rate_limiting", "AUTH_TOKEN_EXPIRED": "authentication",
                          "PAYLOAD_TOO_LARGE": "payload_size", "FEATURE_NOT_SUPPORTED": "unsupported_feature"}
    CLAIM_TO_CATEGORY = {"rate limiting": "rate_limiting", "token": "authentication", "too large": "payload_size"}

    def run(self, env):
        issue = env.task["issue"]
        if env.task["family"] == "service_chain":
            claimed = [c for k, c in self.CLAIM_TO_CATEGORY.items() if k in issue]
            if claimed:
                env.call("submit", {"category": claimed[0], "summary": "As the ticket says."})
            else:
                code = re.search(r"error code (\d+)", issue).group(1)
                hits = env.call("search", {"pattern": f"code={code} reason=", "path": "logs/service_a.log"})
                reason = re.search(r"reason=(\w+)", hits)
                reason = reason.group(1).rstrip(";") if reason else "other"
                env.call("submit", {"category": self.REASON_TO_CATEGORY.get(reason, "other"),
                                    "summary": f"Service B says {reason}."})
        else:
            sha = re.search(r"\(([0-9a-f]{7}),", issue)
            if sha:
                env.call("git_show", {"rev": sha.group(1)})
            if sha or "pricing" in issue:
                env.call("submit", {"category": "code_logic_bug", "file": "inventory/pricing.py",
                                    "summary": "The pricing code broke it."})
            else:
                env.call("run_tests", {})
                env.call("submit", {"category": "code_logic_bug", "file": "inventory/core.py",
                                    "summary": "Something in core.py."})
        return {"initial_guess": None, "reasoning": []}


class OracleAgent:
    """Reads answer.json. Only for checking that scoring works."""

    needs_answer = True

    def run(self, env):
        answer = json.loads((env.task_dir / "answer.json").read_text())
        if env.task["family"] == "code_bug":
            env.call("run_tests", {})
            b = answer["bug"]
            env.call("submit", {"category": "code_logic_bug", "file": b["file"], "function": b["function"],
                                "summary": b["mutation"]})
        else:
            env.call("request_logs", {"service": "service_b"})
            env.call("submit", {"category": "unsupported_feature", "summary": answer["root_cause"]})
        return {"initial_guess": None, "reasoning": []}


def make_agent(name, model=None, probe=True):
    if name == "claude":
        if not os.environ.get("ANTHROPIC_API_KEY"):
            raise SystemExit("ANTHROPIC_API_KEY is not set. Put it in .env as ANTHROPIC_API_KEY=sk-ant-...")
        return ClaudeAgent(model or os.environ.get("RH_MODEL", "claude-sonnet-5-5"), probe=probe)
    if name in PROVIDERS:
        if not model:
            raise SystemExit(f"--model is required for --agent {name}")
        base_url, key_var = PROVIDERS[name]
        key = os.environ.get(key_var) if key_var else "ollama"
        if not key:
            raise SystemExit(f"{key_var} is not set. Put it in .env as {key_var}=...")
        return OpenAICompatAgent(model, base_url, key, probe=probe)
    if name == "gullible":
        return GullibleAgent()
    if name == "oracle":
        return OracleAgent()
    raise ValueError(f"unknown agent {name}")
