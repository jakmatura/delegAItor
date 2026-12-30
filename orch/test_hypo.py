"""Pure-logic tests for hypotheses mode (no ao, no models): python3 -m pytest orch/test_hypo.py"""
import os, sys, types
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import orch2 as o

o.ledger = open(os.devnull, "w")
A = types.SimpleNamespace(ledger="x.jsonl", task="t", contract="c")


def test_plan_fills_gaps_from_axes():
    o.cheap_ask = lambda *x, **k: "APPROACH 1: vec: numpy\nAPPROACH 3: cache: tables\n"
    r = o.plan_approaches("p", A, "spec", 3)
    assert r[0] == "vec: numpy" and r[2] == "cache: tables" and r[1] in o.AXES


def test_plan_survives_judge_failure():
    o.cheap_ask = lambda *x, **k: ""
    assert all(x in o.AXES for x in o.plan_approaches("p", A, "spec", 3))


def test_axes_are_deterministic_per_run():
    o.cheap_ask = lambda *x, **k: ""
    assert o.plan_approaches("p", A, "s", 3) == o.plan_approaches("p", A, "s", 3)


def test_judge_probes_parse_and_defaults():
    ws = [{"approach": "a", "probe": "p1"}, {"approach": "b", "probe": ""}]
    o.cheap_ask = lambda *x, **k: "W1: KEEP\nW2: DIVERGE: use a cache"
    assert o.judge_probes("p", "s", ws) == [("KEEP", ""), ("DIVERGE", "use a cache")]
    o.cheap_ask = lambda *x, **k: "W1: KILL: bad\nW2: kill - dup"
    assert o.judge_probes("p", "s", ws)[0][0] == "KEEP"  # at least one survivor
    o.cheap_ask = lambda *x, **k: ""
    assert o.judge_probes("p", "s", ws) == [("KEEP", "")] * 2


def test_checkpoint_kills_only_zero_progress_when_a_peer_has_some():
    ws = [{"sid": "a", "harness": "h", "model": "m1"}, {"sid": "b", "harness": "h", "model": "m2"}]
    o.progress = lambda wt, c: 0 if wt.endswith("/a") else 5
    assert [w["sid"] for w in o.checkpoint("p", A, ws)] == ["a"]
    o.progress = lambda wt, c: 0
    assert o.checkpoint("p", A, ws) == []  # nobody ahead: nobody is dull yet


def test_forum_board_init_and_loop(tmp_path, monkeypatch):
    import subprocess, threading, time
    wts = tmp_path / "worktrees" / "p"
    ws = []
    for i, sid in enumerate(("s1", "s2"), 1):
        d = wts / sid
        d.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=d)
        o.board_init(str(d))
        ws.append({"sid": sid, "wid": f"W{i}", "approach": f"ap{i}", "harness": "h", "model": "m"})
        assert (d / "THREAD.md").exists() and (d / "OUTBOX.md").exists()
        assert "THREAD.md" in subprocess.run(["git", "status", "--porcelain", "--ignored"], cwd=d, capture_output=True, text=True).stdout
    (wts / "s1" / "OUTBOX.md").write_text("use a cache\n---\nCHALLENGE Bram: same plan as mine\n")
    monkeypatch.setattr(o, "DATA", str(tmp_path))
    monkeypatch.setattr(o, "BOARD_SECONDS", 0.05)
    monkeypatch.setattr(o, "progress", lambda wt, c: 7 if wt.endswith("s1") else 2)
    monkeypatch.setattr(o, "cheap_ask", lambda *x, **k: "POST: W2 diverge, @Prof not needed")
    A.run_dir = str(tmp_path / "run")
    A.ledger = str(tmp_path / "led.jsonl")
    stop = threading.Event()
    t = threading.Thread(target=o.board_loop, args=("p", A, ws, stop, None, threading.Lock()))
    t.start()
    time.sleep(0.6); stop.set(); t.join()
    th = (wts / "s2" / "THREAD.md").read_text()
    assert "use a cache" in th and "7 hidden-contract tests pass" in th and "W2 diverge" in th
    assert "Peers advise" in th
    assert (tmp_path / "run" / "thread.html").exists() and (tmp_path / "run" / "thread.log").exists()


SPLIT_REPLY = """=== INTERFACES ===
a.double(x) -> int ; b.inc(x) -> int
=== PART alpha ===
src: a.py
tests: test_a.py
task: build double
=== PART beta ===
src: b.py
tests: test_b.py
task: build inc
=== INTEGRATION ===
```python
from a import double
from b import inc
def test_both():
    assert inc(double(2)) == 5
```"""


def test_parse_split_ok_and_errors():
    itf, parts, integ = o.parse_split(SPLIT_REPLY, 3)
    assert itf.startswith("a.double") and [p["name"] for p in parts] == ["alpha", "beta"]
    assert parts[1]["task"] == "build inc" and "```" not in integ and "def test_both" in integ
    import pytest
    with pytest.raises(ValueError, match="1 to 1"):
        o.parse_split(SPLIT_REPLY, 1)
    with pytest.raises(ValueError, match="top-level"):
        o.parse_split(SPLIT_REPLY.replace("src: b.py", "src: pkg/b.py"), 3)
    with pytest.raises(ValueError, match="INTEGRATION"):
        o.parse_split(SPLIT_REPLY.split("=== INTEGRATION")[0], 3)


def test_merge_winners_and_integration(tmp_path):
    import subprocess
    def g(*c, cwd): return subprocess.run(["git", *c], cwd=cwd, capture_output=True, text=True, check=True)
    up, repo = tmp_path / "up.git", tmp_path / "repo"
    g("init", "-q", "--bare", "-b", "main", str(up), cwd=tmp_path)
    g("clone", "-q", str(up), str(repo), cwd=tmp_path)
    for c in (("config", "user.email", "t@t"), ("config", "user.name", "t")):
        g(*c, cwd=repo)
    (repo / "README").write_text("x"); g("add", ".", cwd=repo); g("commit", "-qm", "init", cwd=repo)
    g("push", "-q", "origin", "main", cwd=repo)
    for br, fn, body in (("wa", "a.py", "def double(x): return 2*x\n"), ("wb", "b.py", "def inc(x): return x+1\n")):
        g("checkout", "-q", "-b", br, "origin/main", cwd=repo)
        (repo / fn).write_text(body); g("add", ".", cwd=repo); g("commit", "-qm", br, cwd=repo)
    g("checkout", "-q", "main", cwd=repo)
    _, _, integ = o.parse_split(SPLIT_REPLY, 3)
    ok, br, out = o.merge_winners(str(repo), ["wa", "wb"], integ, "t1")
    assert ok, out
    ok2, _, out2 = o.merge_winners(str(repo), ["wa", "wb"], integ.replace("== 5", "== 6"), "t2")
    assert not ok2 and "assert" in out2
