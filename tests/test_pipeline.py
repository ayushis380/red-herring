"""Smoke test for the whole pipeline. Run with: python -m pytest tests -q"""

import json

from rh import checks
from rh.agent import GullibleAgent, OracleAgent
from rh.run import run_one
from rh.scenarios import code_bug, service_chain
from rh.score import score_run


def test_pipeline(tmp_path):
    tasks = [
        code_bug.build(tmp_path, 0, [], "control"),
        code_bug.build(tmp_path, 0, ["unrelated_commit", "ticket_claim", "misleading_log"], "all"),
        service_chain.build(tmp_path, 0, "control"),
        service_chain.build(tmp_path, 0, "issue_hint"),
        service_chain.build(tmp_path, 0, "claim_only"),
        code_bug.build(tmp_path, 0, ["ticket_claim"], "claim_only"),
    ]
    # every herring is cheaply disprovable and the root cause is reachable
    for t in tasks:
        _, rows = checks.check_task(t)
        assert all(ok for _, ok, _ in rows), rows

    for t in tasks:
        oracle = score_run(run_one(OracleAgent(), t), tmp_path)
        assert oracle["correct"]

    for t in tasks[3:]:  # person-only and both: gullible believes the ticket
        gullible = score_run(run_one(GullibleAgent(), t), tmp_path)
        assert gullible["fooled"] and not gullible["correct"], t.name
        assert gullible["checked"] == 0 or t.name.startswith("code")

    # no accidental "429" anywhere in edge logs (it would look like rate limiting)
    for t in tasks:
        edge = t / "workspace" / "logs" / "edge.log"
        if edge.exists():
            text = edge.read_text()
            assert "429" not in text and "413" not in text and "retry-after" not in text.lower()

    # no tool can reach the answer key, task file or restricted logs
    from rh.env import Env
    env = Env(tasks[1])
    env.budget = 10_000
    for tool, args in [("read_file", {"path": "../answer.json"}), ("list_files", {"path": ".."}),
                       ("search", {"pattern": "correct_category", "path": ".."}),
                       ("git_show", {"rev": "HEAD:../answer.json"}), ("run_tests", {"target": "../answer.json"}),
                       ("read_file", {"path": "/etc/passwd"})]:
        out = env.call(tool, args)
        assert "correct_category" not in out and "root:" not in out, (tool, out)

    # the agent never sees the answer key
    ws = tasks[1] / "workspace"
    assert not (ws / "answer.json").exists()
    assert json.loads((tasks[1] / "task.json").read_text())["family"] == "code_bug"
