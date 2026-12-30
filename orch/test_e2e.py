"""End-to-end tests for orch2: a real git repo, a real subprocess, a scripted `ao`.

These cover the paths the unit tests cannot: doctor -> oracle contract ->
worktree gate -> rounds -> delivered diff -> report. Models are replaced by
`fake_ao.py`, so the whole loop runs offline and deterministically.
"""
import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mock_project import make_project  # noqa: E402

HERE = Path(__file__).resolve().parent
ORCH2 = HERE / "orch2.py"
FAKE_AO = HERE / "fake_ao.py"

SPEC = "Implement calculator.add(a, b) returning a + b for ints."
CONTRACT = '''from calculator import add


def test_add_positives():
    assert add(2, 3) == 5


def test_add_negatives():
    assert add(-2, -3) == -5


def test_add_zero():
    assert add(0, 5) == 5
'''
GOOD_IMPL = "def add(a, b):\n    return a + b\n"
BAD_IMPL = "def add(a, b):\n    return a - b\n"
WORKER_TESTS = "from calculator import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n"

BASE_CONFIG = {
    "pool": [["cline", "fake-1"], ["cline", "fake-2"], ["cline", "fake-3"]],
    "oracle": ["claude-code", "opus"],
    "reviewer": ["cline", "fake-reviewer"],
    "judge": ["cline", "fake-judge"],
    "max_rounds": 2,
    "budget_seconds": 240,
    "start_workers": 1,
    "peer_min_lines": 10000,
    "max_workers": 3,
    "stagger_seconds": 1,
    "poll": 1,
    "timeout": 6,
    "idle_grace": 1,
    "settle_poll": 0,
    "spawn_backoff_seconds": 0,
    "peer_settle_seconds": 0,
    "interrupt_poll": 0,
    "board_seconds": 0,
    "max_spawn_failures": 4,
    "exchange": True,
    "claims": False,
    "hypotheses": False,
    "hyp_workers": 2,
    "probe_seconds": 60,
}


def oracle_reply(spec=SPEC, contract=CONTRACT, ref=GOOD_IMPL, nc="- only ints", diff="easy"):
    return (
        "=== SPEC ===\n" + spec + "\n\n"
        "=== CONTRACT ===\n" + contract + "\n\n"
        "=== REFERENCE ===\n" + ref + "\n\n"
        "=== NOT CHECKED ===\n" + nc + "\n\n"
        "=== DIFFICULTY ===\n" + diff + "\n"
    )


VERDICT_STEP = {"match": "Does it satisfy YOUR spec", "reply": "VERDICT: SHIP\nLooks right."}
ESCALATION_STEP = {"match": "Diagnose the likely root cause", "reply": "Check the arithmetic operator."}
NO_ISSUES_STEP = {"reply": "NO ISSUES"}


def worker_step(impl=BAD_IMPL, message="first attempt", report="wrong on purpose"):
    return {"write": {"calculator.py": impl, "test_calculator.py": WORKER_TESTS},
            "commit": message, "reply": "REPORT: " + report}


def run_project(tmp_path, scenario, *, config=None, args=(), task="add numbers",
                src="calculator.py", tests="test_calculator.py", seed_files=None):
    """Create a mock repo + fake ao scenario and run orch2.py as a subprocess."""
    repo = make_project(tmp_path / "proj", files=seed_files or {})
    data = tmp_path / "ao-data"
    data.mkdir()
    scenario = {"project_id": "mockproj", "project_path": str(repo), **scenario}
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps(scenario), encoding="utf-8")
    cfg = {**BASE_CONFIG, **(config or {})}
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(cfg), encoding="utf-8")
    ledger = tmp_path / "ledger.jsonl"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cmd = [sys.executable, str(ORCH2), "--project", "mockproj", "--task", task,
           "--src", src, "--tests", tests, "--ledger", str(ledger),
           "--run-dir", str(run_dir), "--repo", str(repo),
           "--config", str(config_path), "--board-port", "0", *args]
    env = {**os.environ, "AO_BIN": str(FAKE_AO), "AO_DATA_DIR": str(data),
           "AO_SCENARIO": str(scenario_path), "DISABLE_TELEMETRY": "1"}
    proc = subprocess.run(cmd, env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=240)
    return RunResult(proc, ledger, run_dir, repo, data)


class RunResult:
    def __init__(self, proc, ledger, run_dir, repo, data, output=None):
        self.proc = proc
        self.output = output
        self.ledger = Path(ledger)
        self.run_dir = Path(run_dir)
        self.repo = Path(repo)
        self.data = Path(data)
        text = self.ledger.read_text() if self.ledger.exists() else ""
        self.events = [json.loads(line) for line in text.splitlines() if line.strip()]

    @property
    def names(self):
        return [e["event"] for e in self.events]

    def last(self, name):
        return next((e for e in reversed(self.events) if e["event"] == name), None)

    def all(self, name):
        return [e for e in self.events if e["event"] == name]

    def debug(self):
        out = self.output
        if out is None:
            out = self.proc.stdout if isinstance(self.proc.stdout, str) else ""
        err = self.proc.stderr if isinstance(self.proc.stderr, str) else ""
        return ("exit=%r\nstdout tail:\n%s\nstderr tail:\n%s\nevents: %s"
                % (self.proc.returncode, out[-3000:], err[-3000:], self.names))


@pytest.fixture(autouse=True)
def _executable_fake_ao():
    FAKE_AO.chmod(FAKE_AO.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    yield


def base_actors(*steps):
    return {"oracle": [{"reply": oracle_reply()}, ESCALATION_STEP, VERDICT_STEP],
            "peer-reviewer": [NO_ISSUES_STEP],
            "_default": list(steps)}


def test_happy_path_passes_in_one_round(tmp_path):
    result = run_project(tmp_path, {"actors": {**base_actors(),
                                               "fake-1": [worker_step(GOOD_IMPL, "impl", "ok")]}})
    assert result.proc.returncode == 0, result.debug()
    assert result.last("done")["state"] == "PASS", result.debug()
    delivered = result.last("delivered")
    assert delivered and delivered["branch"].startswith("ao/"), result.debug()
    assert (result.run_dir / "report.md").exists()
    assert (result.run_dir / "contract.py").exists()
    assert (result.run_dir / "reference.py").exists()
    diff = Path(delivered["diff"]).read_text()
    assert "def add(a, b)" in diff and "test_calculator.py" in diff
    assert "PASS" in (result.run_dir / "report.md").read_text()


def test_failed_first_round_is_fixed_in_second(tmp_path):
    result = run_project(tmp_path, {"actors": {
        "oracle": [{"reply": oracle_reply()}, ESCALATION_STEP, VERDICT_STEP],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [worker_step(BAD_IMPL),
                   {"match": "VERIFICATION FAILED", **worker_step(GOOD_IMPL, "fix", "fixed")}],
    }}, config={"max_workers": 1})
    assert result.proc.returncode == 0, result.debug()
    verifies = result.all("verify")
    assert [v["ok"] for v in verifies] == [False, True], result.debug()
    assert result.last("done")["state"] == "PASS"
    assert result.last("done")["rounds"] == 2


def test_contract_with_too_few_tests_is_retried(tmp_path):
    thin = "from calculator import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    result = run_project(tmp_path, {"actors": {
        "oracle": [{"reply": oracle_reply(contract=thin)},
                   {"match": "Your contract failed validation", "reply": oracle_reply()},
                   ESCALATION_STEP, VERDICT_STEP],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [worker_step(GOOD_IMPL, "impl", "ok")],
    }})
    assert result.proc.returncode == 0, result.debug()
    assert result.all("contract_invalid"), result.debug()
    assert result.last("done")["state"] == "PASS"


def test_contract_that_passes_on_baseline_is_retried(tmp_path):
    baseline = ("from calculator import add\n\n\ndef test_a():\n    assert add(1, 2) == 3\n"
                "def test_b():\n    assert add(0, 0) == 0\n"
                "def test_c():\n    assert add(-1, 1) == 0\n")
    sub_contract = ("from calculator import sub\n\n\ndef test_sub_pos():\n    assert sub(5, 3) == 2\n"
                    "def test_sub_neg():\n    assert sub(-2, -3) == 1\n"
                    "def test_sub_zero():\n    assert sub(4, 4) == 0\n")
    sub_impl = "def add(a, b):\n    return a + b\n\n\ndef sub(a, b):\n    return a - b\n"
    result = run_project(
        tmp_path,
        {"actors": {
            "oracle": [
                {"reply": oracle_reply(contract=baseline)},
                {"match": "already PASSES on the untouched repo",
                 "reply": oracle_reply(contract=sub_contract, ref=sub_impl)},
                ESCALATION_STEP, VERDICT_STEP],
            "peer-reviewer": [NO_ISSUES_STEP],
            "fake-1": [{"write": {"calculator.py": sub_impl, "test_calculator.py": WORKER_TESTS},
                        "commit": "impl", "reply": "REPORT: ok"}],
        }},
        seed_files={"calculator.py": "def add(a, b):\n    return a + b\n"},
    )
    assert result.proc.returncode == 0, result.debug()
    invalid = result.all("contract_invalid")
    assert invalid and "untouched repo" in invalid[0]["why"], result.debug()
    assert result.last("done")["state"] == "PASS"


def test_worker_that_never_passes_fails_the_run(tmp_path):
    result = run_project(tmp_path, {"actors": {
        "oracle": [{"reply": oracle_reply()}, ESCALATION_STEP, VERDICT_STEP],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [{"reply": "nothing to do"}],
    }}, config={"max_workers": 1})
    assert result.proc.returncode == 1, result.debug()
    assert result.last("done")["state"] == "FAILED"
    assert result.last("delivered") is None
    assert "FAILED" in (result.run_dir / "report.md").read_text()


def test_lost_worker_is_logged_and_run_fails_cleanly(tmp_path):
    result = run_project(tmp_path, {"actors": {
        "oracle": [{"reply": oracle_reply()}, ESCALATION_STEP, VERDICT_STEP],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [{"stuck": True, "reply": "thinking forever"}],
    }}, config={"max_workers": 1, "timeout": 3, "max_rounds": 1})
    assert result.proc.returncode in (1, 2), result.debug()
    assert result.all("worker_lost"), result.debug()
    done = result.last("done")
    assert done and done["state"] == "FAILED", result.debug()


def test_doctor_rejects_unregistered_project(tmp_path):
    result = run_project(tmp_path, {"project_id": "some-other-project", "actors": {}})
    assert result.proc.returncode == 3, result.debug()
    doctor = result.last("doctor")
    assert doctor and doctor["ok"] is False
    assert any("not registered" in p for p in doctor["problems"])


def test_spawn_circuit_breaker_aborts(tmp_path):
    result = run_project(tmp_path, {"fail_spawn": True, "actors": {}},
                         config={"max_spawn_failures": 1})
    assert result.proc.returncode == 2, result.debug()
    aborted = result.last("aborted")
    assert aborted and "circuit open" in aborted["why"], result.debug()
    assert result.last("done")["state"] == "ABORTED"


def test_review_flow_revise_then_approve(tmp_path):
    """--review-contract: the contract is shown, a revision is applied, then approval starts workers."""
    edit = ("=== EDIT contract.py ===\n<<<<<<< OLD\n"
            "def test_add_zero():\n    assert add(0, 5) == 5\n"
            "=======\ndef test_add_zero():\n    assert add(0, 5) == 5\n\n\n"
            "def test_add_identity():\n    assert add(7, 0) == 7\n>>>>>>> NEW\n")
    scenario = {"actors": {
        "oracle": [{"reply": oracle_reply()},
                   {"match": "user reviewed your contract", "reply": edit},
                   ESCALATION_STEP, VERDICT_STEP],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [worker_step(GOOD_IMPL, "impl", "ok")],
    }}
    repo = make_project(tmp_path / "proj")
    data = tmp_path / "ao-data"
    data.mkdir()
    scenario_path = tmp_path / "scenario.json"
    scenario_path.write_text(json.dumps({"project_id": "mockproj", "project_path": str(repo), **scenario}))
    config_path = tmp_path / "config.json"
    config_path.write_text(json.dumps(BASE_CONFIG))
    ledger = tmp_path / "ledger.jsonl"
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    cmd = [sys.executable, str(ORCH2), "--project", "mockproj", "--task", "add numbers",
           "--src", "calculator.py", "--tests", "test_calculator.py", "--ledger", str(ledger),
           "--run-dir", str(run_dir), "--repo", str(repo), "--config", str(config_path),
           "--review-contract", "--board-port", "0"]
    env = {**os.environ, "AO_BIN": str(FAKE_AO), "AO_DATA_DIR": str(data),
           "AO_SCENARIO": str(scenario_path), "DISABLE_TELEMETRY": "1"}
    proc = subprocess.Popen(cmd, env=env, cwd=str(tmp_path), stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    try:
        answers = ["revise: add an identity test", "approve"]
        seen = 0
        deadline = time.time() + 120
        while time.time() < deadline and answers:
            reviews = []
            if ledger.exists():
                reviews = [json.loads(line) for line in ledger.read_text().splitlines()
                           if line.strip() and json.loads(line)["event"] == "contract_review"]
            if len(reviews) > seen:
                seen = len(reviews)
                (run_dir / "review.in").write_text(answers.pop(0))
            if proc.poll() is not None:
                break
            time.sleep(0.1)
        out, _ = proc.communicate(timeout=120)
    finally:
        if proc.poll() is None:
            proc.kill()
    result = RunResult(proc, ledger, run_dir, repo, data, output=out)
    assert proc.returncode == 0, result.debug() + "\nprocess output:\n" + out[-3000:]
    assert len(result.all("contract_review")) == 2, result.debug()
    assert result.all("revision_requested"), result.debug()
    contract = (result.run_dir / "contract.py").read_text()
    assert "test_add_identity" in contract
    assert result.last("done")["state"] == "PASS"


def test_vplan_end_to_end(tmp_path):
    scenario = {"actors": {
        "oracle": [
            {"reply": "Goal: add numbers\nConstraints: stdlib\nAcceptance: add works"},
            {"match": "Decompose into subsystems",
             "reply": "PART calc: one add function\nInterfaces: calculator.add(a, b)\nNOT CHECKED:\n- ints only"},
            {"match": "Review these unit-test contracts", "reply": "OK"},
            ESCALATION_STEP, VERDICT_STEP],
        "unit-calc": [{"reply": CONTRACT}],
        "reference": [{"reply": GOOD_IMPL}],
        "peer-reviewer": [NO_ISSUES_STEP],
        "fake-1": [worker_step(GOOD_IMPL, "impl", "ok")],
    }}
    result = run_project(tmp_path, scenario, args=["--vplan"])
    assert result.proc.returncode == 0, result.debug()
    assert (result.run_dir / "vstate.json").exists()
    assert (result.run_dir / "PLAN.md").exists()
    assert result.last("done")["state"] == "PASS"
    assert result.last("vplan_done")


def test_hypotheses_mode_with_live_board(tmp_path):
    contract = CONTRACT
    scenario = {"actors": {
        "oracle": [{"reply": oracle_reply(contract=contract, diff="medium")}, VERDICT_STEP, ESCALATION_STEP],
        "judge-plan": [{"reply": "APPROACH 1: plain: loops\nAPPROACH 2: cache: table"}],
        "judge-probes": [{"reply": "W1: KEEP\nW2: KEEP"}],
        "mod": [{"reply": "POST: ok"}],
        "fake-1": [{"reply": "PROBE: 80 | plain loops | risk none | test add"},
                   {"match": "GO. Implement", **worker_step(GOOD_IMPL, "impl", "ok")}],
        "fake-2": [{"reply": "PROBE: 70 | lookup table | risk size | test add"},
                   {"match": "GO. Implement", **worker_step(BAD_IMPL, "impl", "bad")}],
    }}
    result = run_project(tmp_path, scenario, config={
        "hypotheses": True, "hyp_workers": 2, "board_seconds": 0.2,
        "max_rounds": 1, "timeout": 20,
    })
    assert result.proc.returncode == 0, result.debug()
    assert result.last("hypotheses_mode"), result.debug()
    assert result.all("probe_verdict"), result.debug()
    assert (result.run_dir / "thread.html").exists()
    assert result.last("done")["state"] == "PASS"


def test_split_mode_merges_independent_parts(tmp_path):
    split_reply = """You are a worker completing ONE task.

=== INTERFACES ===
a.double(x) -> int ; b.inc(x) -> int
=== PART alpha ===
src: a.py
tests: test_a.py
task: build double: implement double(x)
=== PART beta ===
src: b.py
tests: test_b.py
task: build inc: implement inc(x)
=== INTEGRATION ===
from a import double
from b import inc


def test_double():
    assert double(2) == 4


def test_inc():
    assert inc(2) == 3


def test_both():
    assert inc(double(2)) == 5
"""
    alpha_contract = ("from a import double\n\n\ndef test_double_two():\n    assert double(2) == 4\n"
                      "def test_double_zero():\n    assert double(0) == 0\n"
                      "def test_double_negative():\n    assert double(-3) == -6\n")
    beta_contract = ("from b import inc\n\n\ndef test_inc_plain():\n    assert inc(2) == 3\n"
                     "def test_inc_zero():\n    assert inc(0) == 1\n"
                     "def test_inc_negative():\n    assert inc(-2) == -1\n")
    scenario = {"actors": {
        "oracle": [
            {"reply": split_reply},
            {"match": "build double", "reply": oracle_reply("double", alpha_contract, "def double(x):\n    return 2 * x\n")},
            {"match": "build inc", "reply": oracle_reply("inc", beta_contract, "def inc(x):\n    return x + 1\n")},
            ESCALATION_STEP, VERDICT_STEP],
        "fake-1": [
            {"match": "build double", "write": {"a.py": "def double(x):\n    return 2 * x\n",
                                                "test_a.py": "from a import double\n\n\ndef test_d():\n    assert double(2) == 4\n"},
             "commit": "alpha", "reply": "REPORT: alpha"},
            {"match": "build inc", "write": {"b.py": "def inc(x):\n    return x + 1\n",
                                             "test_b.py": "from b import inc\n\n\ndef test_i():\n    assert inc(2) == 3\n"},
             "commit": "beta", "reply": "REPORT: beta"}],
    }}
    result = run_project(tmp_path, scenario, args=["--split", "2"], task="two modules: one doubles a value, one increments a value")
    assert result.proc.returncode == 0, result.debug()
    assert result.last("split_plan"), result.debug()
    assert result.last("integration")["ok"] is True, result.debug()
    assert result.last("done")["state"] == "PASS"
