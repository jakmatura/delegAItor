"""Focused regression tests for orch2/chat helpers (no ao, no models)."""
import json
import os
import re
import subprocess
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orch2 as o  # noqa: E402
from mock_project import make_project  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ORCH2 = os.path.join(HERE, "orch2.py")

CONTRACT_OK = '''from calculator import add


def test_one():
    assert add(1, 2) == 3


def test_two():
    assert add(0, 0) == 0


def test_three():
    assert add(-1, 1) == 0
'''


@pytest.fixture(autouse=True)
def _ledger(tmp_path):
    old = o.ledger
    o.ledger = open(os.devnull, "w")
    yield
    o.ledger = old


# ---- chat -> orch2 command construction -------------------------------------------------

def test_chat_orchestrator_command_can_import_its_siblings(tmp_path):
    from chat import build_orchestrator_command

    brief = {"task": "t", "src": "src.py", "tests": "test_src.py", "decisions": "", "context": []}
    cmd = build_orchestrator_command(brief, str(tmp_path), str(tmp_path / "c.json"), "demo",
                                     str(tmp_path / "l.jsonl"), review=False)
    # `--help` parses in the child before it opens the ledger or calls ao; `-I` used to make
    # even this fail with ModuleNotFoundError for `mirror`, so /go could never start.
    r = subprocess.run(cmd + ["--help"], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "usage:" in r.stdout
    assert "-I" not in cmd


def test_orch2_rejects_nested_src_before_spending(tmp_path):
    r = subprocess.run(
        [sys.executable, ORCH2, "--project", "p", "--task", "t", "--src", "pkg/a.py",
         "--tests", "test_a.py", "--ledger", str(tmp_path / "l.jsonl")],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "top-level" in (r.stdout + r.stderr)
    assert not (tmp_path / "l.jsonl").exists()


def test_spec_without_contract_is_rejected(tmp_path):
    r = subprocess.run(
        [sys.executable, ORCH2, "--project", "p", "--task", "t", "--src", "a.py",
         "--tests", "test_a.py", "--spec", "s.md", "--ledger", str(tmp_path / "l.jsonl")],
        capture_output=True, text=True, timeout=60)
    assert r.returncode == 2
    assert "--spec" in (r.stdout + r.stderr)


# ---- contract file naming ---------------------------------------------------------------

@pytest.mark.parametrize("ledger,expected", [
    ("/r/ledger.jsonl", "ledger_contract.py"),
    ("/r/ledger.jsonl.alpha", "ledger_alpha_contract.py"),
    ("/r/run 2026-01-02.alpha.jsonl", "run_2026-01-02_alpha_contract.py"),
])
def test_contract_filename_is_a_valid_module_name(ledger, expected):
    name = o.contract_filename(ledger)
    assert name == expected
    assert re.fullmatch(r"[A-Za-z0-9_-]+", name[:-len(".py")])


# ---- oracle: never reuse a stale answer, never interleave asks --------------------------

def test_oracle_raises_when_the_session_gives_no_new_turn(monkeypatch):
    monkeypatch.setattr(o, "spawn", lambda *a: "sid")
    monkeypatch.setattr(o, "wait_turn", lambda sid, before, **k: False)
    called = []
    monkeypatch.setattr(o, "last_answer", lambda sid: called.append(sid) or "STALE")

    with pytest.raises(RuntimeError, match="no new turn"):
        o.Oracle("p").ask("spec", "write a spec")
    assert called == [], "a stale answer must not be returned"


def test_oracle_asks_do_not_overlap(monkeypatch):
    state = {"now": 0}
    overlaps = []
    monkeypatch.setattr(o, "spawn", lambda *a: "sid")
    monkeypatch.setattr(o, "turns", lambda sid: 1)
    monkeypatch.setattr(o, "send", lambda sid, msg: None)
    monkeypatch.setattr(o, "last_answer", lambda sid: "answer")

    def wait(sid, before, **k):
        state["now"] += 1
        if state["now"] > 1:
            overlaps.append(state["now"])
        time.sleep(0.03)
        state["now"] -= 1
        return True

    monkeypatch.setattr(o, "wait_turn", wait)
    oracle = o.Oracle("p")
    threads = [threading.Thread(target=oracle.ask, args=("k", "q")) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert overlaps == []


def test_usage_snapshot_prefers_adapter_numbers(monkeypatch):
    payload = {"sessions": {
        "a": {"calls": 2, "input": 10, "cached": 4, "uncached": 6, "output": 3,
              "est_cost_usd": 0.5, "peak_context": 0},
        "b": {"calls": 1, "input": 1, "cached": 0, "uncached": 1, "output": 1,
              "est_cost_usd": 0.25, "peak_context": 0},
    }}
    monkeypatch.setattr(o, "ao", lambda *a, **k: json.dumps(payload))
    snap = o.usage_snapshot(sids=["a"])
    assert list(snap["sessions"]) == ["a"]
    assert snap["big_model_uncached_in"] == 6 and snap["big_model_out"] == 3
    assert snap["big_model_cost_usd"] == 0.5


def test_usage_snapshot_falls_back_when_the_adapter_has_no_usage(monkeypatch, tmp_path):
    monkeypatch.setattr(o, "ao", lambda *a, **k: "error: unknown command usage")
    monkeypatch.setattr(o, "DATA", str(tmp_path))  # no ao.db here: sqlite must be reported, not raised
    snap = o.usage_snapshot()
    assert snap["sessions"] == {} and "error" in snap

# ---- gate: the declared tests file must really be extended -----------------------------

def _worktree_with(tmp_path, files, seed=None, commit="work"):
    repo = make_project(tmp_path / "proj", files=seed or {})
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "worker", str(wt), "origin/main"],
                   cwd=repo, capture_output=True, text=True, check=True)
    for name, text in files.items():
        path = wt / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "add", "-A"],
                   cwd=wt, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-q",
                    "--allow-empty", "-m", commit], cwd=wt, check=True)
    contract = tmp_path / "contract.py"
    contract.write_text(CONTRACT_OK, encoding="utf-8")
    return str(wt), str(contract)


def test_gate_accepts_the_declared_tests_file(tmp_path):
    wt, contract = _worktree_with(tmp_path, {
        "calculator.py": "def add(a, b):\n    return a + b\n",
        "test_calculator.py": "from calculator import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    })
    ok, why = o.gate(wt, contract, "test_calculator.py")
    assert ok, why


def test_gate_rejects_a_different_tests_file_that_merely_shares_the_prefix(tmp_path):
    wt, contract = _worktree_with(tmp_path, {
        "calculator.py": "def add(a, b):\n    return a + b\n",
        "test_calculator_extra.py": "from calculator import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n",
    })
    ok, why = o.gate(wt, contract, "test_calculator.py")
    assert not ok and "was not extended" in why


def test_gate_rejects_a_deleted_tests_file(tmp_path):
    seed = {"calculator.py": "def add(a, b):\n    return a + b\n",
            "test_calculator.py": "def test_stub():\n    assert True\n"}
    repo = make_project(tmp_path / "proj", files=seed)
    wt = tmp_path / "wt"
    subprocess.run(["git", "worktree", "add", "-q", "-b", "worker", str(wt), "origin/main"],
                   cwd=repo, capture_output=True, text=True, check=True)
    subprocess.run(["git", "rm", "-q", "test_calculator.py"], cwd=wt, check=True)
    (wt / "calculator.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "add", "-A"], cwd=wt, check=True)
    subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@t", "commit", "-q", "-m", "d"],
                   cwd=wt, check=True)
    contract = tmp_path / "contract.py"
    contract.write_text(CONTRACT_OK, encoding="utf-8")
    ok, why = o.gate(str(wt), str(contract), "test_calculator.py")
    assert not ok and "missing" in why


# ---- oracle reply / edit parsing --------------------------------------------------------

def test_split_reply_without_contract_keeps_the_spec():
    spec, csrc, ref, nc = o.split_reply("=== SPEC ===\nhello\n")
    assert spec == "hello" and csrc == "" and ref == "" and nc == ""


def test_split_reply_separates_all_sections():
    reply = ("=== SPEC ===\ns\n=== CONTRACT ===\ndef test_a():\n    pass\n"
             "=== REFERENCE ===\n```python\ndef f():\n    return 1\n```\n"
             "=== NOT CHECKED ===\n- x\n=== DIFFICULTY ===\nhard\n")
    spec, csrc, ref, nc = o.split_reply(reply)
    assert spec == "s"
    assert "def test_a" in csrc and "```" not in csrc
    assert ref.startswith("def f()") and "```" not in ref
    assert nc == "- x"
    assert o.grab_difficulty(reply) == "hard"


def test_apply_edits_appends_on_empty_old_and_reports_duplicates():
    files = {"contract.py": "a\nb\na\n", "spec.md": "s\n", "reference.py": "", "not_checked.md": ""}
    reply = ("=== EDIT contract.py ===\n<<<<<<< OLD\na\n=======\nz\n>>>>>>> NEW\n"
             "=== EDIT reference.py ===\n<<<<<<< OLD\n=======\ndef ref():\n    return 1\n>>>>>>> NEW\n")
    new, problems = o.apply_edits(files, reply)
    assert problems and "2 times" in problems[0]
    assert new["reference.py"].strip() == "def ref():\n    return 1"
    assert new["contract.py"] == files["contract.py"], "a failed block must not be applied"


def test_apply_edits_reports_a_missing_section():
    files = {"contract.py": "", "spec.md": "", "reference.py": "", "not_checked.md": ""}
    new, problems = o.apply_edits(files, "no edit blocks here")
    assert problems and "no '=== EDIT" in problems[0]
    assert new == files
