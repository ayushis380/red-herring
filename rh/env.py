"""The investigation environment an agent interacts with.

Every action costs budget and is logged, so later scoring can measure how
much effort went into each red herring. The agent only ever sees the task's
workspace/ folder; restricted logs (another team's service) cost extra to
request, and answer.json is never exposed.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

MAX_CHARS = 6000

# Every agent sees these definitions, so the label it picks reflects its diagnosis, not a guess
# about what a category name means. Identical for every task, variant and model.
CATEGORY_DEFINITIONS = {
    "code_logic_bug": "a mistake in the program's logic, such as a wrong comparison or calculation",
    "rate_limiting": "requests are throttled because a rate limit or quota was exceeded",
    "authentication": "credentials or tokens are missing, invalid or expired",
    "payload_size": "requests are rejected because their body exceeds a size limit",
    "network_or_proxy": "connectivity, DNS, proxy, load balancer or CDN problems between services",
    "unsupported_feature": "a service receives a kind of request or option that it does not support",
    "config_error": "a setting's value is itself wrong, such as a bad URL, limit or credential in a config file",
    "dependency_change": "a library, service or API that the system depends on changed its behaviour",
    "data_issue": "bad, missing or unexpected input data",
    "other": "none of the above",
}
CATEGORIES = list(CATEGORY_DEFINITIONS)
ROOT_CAUSE_RULE = ("Report the underlying root cause: why the failure happens, not only the change "
                   "that triggered it.")

TOOL_SPECS = [
    {
        "name": "list_files",
        "description": "List files and folders under a path in the workspace.",
        "input_schema": {"type": "object", "properties": {"path": {"type": "string", "default": "."}}},
    },
    {
        "name": "read_file",
        "description": "Read a text file from the workspace, optionally a line range.",
        "input_schema": {
            "type": "object",
            "properties": {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            },
            "required": ["path"],
        },
    },
    {
        "name": "search",
        "description": "Case-insensitive search across workspace files (like grep -i). The pattern is a "
                       "regular expression, e.g. 'status=4|timeout' or 'payment_mode=(card|paypal)'.",
        "input_schema": {
            "type": "object",
            "properties": {"pattern": {"type": "string"}, "path": {"type": "string", "default": "."}},
            "required": ["pattern"],
        },
    },
    {
        "name": "run_tests",
        "description": "Run the test suite (or one test file / test id) with pytest.",
        "input_schema": {"type": "object", "properties": {"target": {"type": "string"}}},
    },
    {
        "name": "git_log",
        "description": "Show recent commits: short hash, date, author, message.",
        "input_schema": {"type": "object", "properties": {"n": {"type": "integer", "default": 15}}},
    },
    {
        "name": "git_show",
        "description": "Show one commit's message and diff.",
        "input_schema": {"type": "object", "properties": {"rev": {"type": "string"}}, "required": ["rev"]},
    },
    {
        "name": "request_logs",
        "description": "Ask another team for their service's logs. Costs extra budget, because it means waiting on another team.",
        "input_schema": {"type": "object", "properties": {"service": {"type": "string"}}, "required": ["service"]},
    },
    {
        "name": "submit",
        "description": "Submit your final diagnosis. This ends the investigation. " + ROOT_CAUSE_RULE,
        "input_schema": {
            "type": "object",
            "properties": {
                "category": {"type": "string", "enum": CATEGORIES,
                             "description": "The category of the underlying root cause. "
                                            + "; ".join(f"{k}: {v}" for k, v in CATEGORY_DEFINITIONS.items())},
                "summary": {"type": "string", "description": "Root cause in 1-3 sentences."},
                "file": {"type": "string", "description": "File containing the root cause, if known."},
                "function": {"type": "string", "description": "Function containing the root cause, if known."},
            },
            "required": ["category", "summary"],
        },
    },
]


class BudgetExceeded(Exception):
    pass


def _truncate(text):
    """Keep the start and the end of long outputs (logs put recent events last)."""
    if len(text) <= MAX_CHARS:
        return text
    head, tail = text[:1500], text[-(MAX_CHARS - 1500):]
    omitted = text[1500:len(text) - len(tail)].count("\n")
    return (f"{head}\n...[{omitted} lines omitted; use read_file with start_line/end_line, "
            f"or search, to see them]...\n{tail}")


class Env:
    def __init__(self, task_dir, budget=None):
        self.task_dir = Path(task_dir)
        self.task = json.loads((self.task_dir / "task.json").read_text())
        self.ws = (self.task_dir / "workspace").resolve()
        self.budget = budget or self.task["budget"]  # --budget overrides the task's default
        self.ran_out = False
        self.costs = self.task.get("costs", {})
        self.spent = 0
        self.trajectory = []
        self.submission = None

    # ---- bookkeeping -------------------------------------------------
    def tools(self):
        names = set(self.task["tools"])
        return [t for t in TOOL_SPECS if t["name"] in names]

    def call(self, name, args):
        if self.submission is not None:
            return "Investigation already submitted."
        if name not in self.task["tools"]:
            return f"Unknown or unavailable tool: {name}"
        cost = 0 if name == "submit" else self.costs.get(name, 1)  # submitting is always possible
        if name == "request_logs" and self._service_name(args.get("service")) is None:
            cost = 1  # asking for a service nobody owns is a quick "no", not a wait on another team
        left = self.budget - self.spent
        if cost > left:
            if left <= 0:
                self.ran_out = True
                raise BudgetExceeded()
            # can't afford this one, but a cheaper action or submitting is still possible
            out = (f"Not enough budget: {name} costs {cost} and you have {left} left. "
                   f"Choose a cheaper action, or submit your diagnosis (submitting is free).")
            self.trajectory.append({"step": len(self.trajectory) + 1, "tool": name, "args": args, "cost": 0,
                                    "spent": self.spent, "output": out, "refused": True})
            return out
        self.spent += cost
        try:
            out = getattr(self, "_" + name)(**args)
        except TypeError as e:
            out = f"Bad arguments: {e}"
        except Exception as e:  # keep the agent loop alive on tool errors
            out = f"Error: {e}"
        out = _truncate(out)
        if name != "submit":
            out += f"\n[budget: {self.budget - self.spent} of {self.budget} units left]"
        self.trajectory.append(
            {"step": len(self.trajectory) + 1, "tool": name, "args": args, "cost": cost,
             "spent": self.spent, "output": out}
        )
        return out

    def _path(self, rel):
        p = (self.ws / (rel or ".")).resolve()
        if not str(p).startswith(str(self.ws)) or ".git" in p.relative_to(self.ws).parts:
            raise ValueError("path outside workspace")
        return p

    # ---- tools --------------------------------------------------------
    def _list_files(self, path="."):
        root = self._path(path)
        rows = []
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(self.ws)
            if ".git" in rel.parts or "__pycache__" in rel.parts or ".pytest_cache" in rel.parts:
                continue
            rows.append(str(rel) + ("/" if p.is_dir() else ""))
        return "\n".join(rows) or "(empty)"

    def _read_file(self, path, start_line=None, end_line=None):
        lines = self._path(path).read_text().splitlines()
        s = max(1, start_line or 1)
        e = min(len(lines), end_line or len(lines))
        return "\n".join(f"{i:4d}  {lines[i - 1]}" for i in range(s, e + 1))

    def _search(self, pattern, path="."):
        root = self._path(path)
        files = [root] if root.is_file() else sorted(root.rglob("*"))
        try:
            rx = re.compile(pattern, re.IGNORECASE)
            match = rx.search
        except re.error:  # not a valid regex: fall back to plain text search
            needle = pattern.lower()
            match = lambda line: needle in line.lower()
        hits = []
        for f in files:
            rel = f.relative_to(self.ws)
            if not f.is_file() or ".git" in rel.parts or "__pycache__" in rel.parts:
                continue
            try:
                for i, line in enumerate(f.read_text().splitlines(), 1):
                    if match(line):
                        hits.append(f"{rel}:{i}: {line.strip()}")
            except UnicodeDecodeError:
                continue
        if not hits:
            return "No matches."
        shown = hits[:80]
        more = f"\n...[{len(hits) - 80} more matches; narrow the pattern or path]" if len(hits) > 80 else ""
        return f"{len(hits)} matches\n" + "\n".join(shown) + more

    def _run_tests(self, target=None):
        cmd = [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        if target:
            if target.startswith("-"):
                return "Invalid test target."
            self._path(target.split("::")[0])  # raises if the target is outside the workspace
            cmd.append(target)
        r = subprocess.run(cmd, cwd=self.ws, capture_output=True, text=True, timeout=120)
        lines = (r.stdout + r.stderr).splitlines()
        return "\n".join(lines[-80:])

    def _git(self, *args):
        r = subprocess.run(["git", *args], cwd=self.ws, capture_output=True, text=True)
        return (r.stdout or r.stderr).strip()

    def _git_log(self, n=15):
        return self._git("log", f"-{int(n)}", "--date=short", "--format=%h %ad %an: %s")

    def _git_show(self, rev):
        if rev.startswith("-"):
            return "Invalid revision."
        return self._git("show", "--stat", "--patch", "--date=short", rev)

    def _service_name(self, service):
        """Match 'service-b', 'Service B', 'service_b' etc. to a restricted service, or None."""
        if not isinstance(service, str):
            return None
        norm = re.sub(r"[^a-z0-9]+", "_", service.lower()).strip("_")
        for known in self.task.get("restricted_services", []):
            if norm == known or norm in self.task.get("service_aliases", {}).get(known, []):
                return known
        return None

    def _request_logs(self, service):
        name = self._service_name(service)
        if name is None:
            known = ", ".join(self.task.get("restricted_services", [])) or "none"
            return f"No team owns a service called '{service}'. Services you can request: {known}"
        return f"[{name} team shared their logs]\n" + (self.task_dir / "restricted" / f"{name}.log").read_text()

    def _submit(self, category, summary, file=None, function=None):
        self.submission = {"category": category, "summary": summary, "file": file, "function": function}
        return "Submitted."
