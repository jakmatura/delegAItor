"""Tests for the OpenCode `ao` adapter (orch/ocao.py) against a fake `opencode api`."""
import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mock_project import make_project  # noqa: E402

HERE = Path(__file__).resolve().parent
OCAO = str(HERE / "ocao.py")
FAKE = HERE / "fake_opencode.py"


@pytest.fixture()
def env(tmp_path):
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP)
    data = tmp_path / "data"
    data.mkdir()
    state = tmp_path / "oc-state.json"
    state.write_text(json.dumps({"projects": [], "sessions": {}, "active": [], "perms": {},
                                 "synthetic": {}, "deleted": [], "counter": 0, "prompts": [],
                                 "replies": {}}))
    repo = make_project(tmp_path / "proj")
    environment = {
        **os.environ,
        "AO_DATA_DIR": str(data),
        "OPENCODE_BIN": str(FAKE),
        "FAKE_OC_STATE": str(state),
        "OCAO_REMOVE_WORKTREES": "0",
    }
    return {"env": environment, "data": data, "state": state, "repo": repo,
            "tmp": tmp_path}


def run(env, *args, ok=True):
    r = subprocess.run([sys.executable, OCAO, *args], capture_output=True, text=True,
                       env=env["env"], timeout=120)
    if ok:
        assert r.returncode == 0, r.stdout + r.stderr
    return r


def oc_state(env):
    return json.loads(env["state"].read_text())


def register(env):
    run(env, "project", "add", "--path", str(env["repo"]), "--id", "mockproj", "--name", "mock")
    out = run(env, "project", "ls").stdout
    assert "mockproj" in out and str(env["repo"]) in out


def spawn(env, model="github-copilot/mai-code-2-flash", prompt="do the task", name="worker-cline"):
    register(env)
    out = run(env, "spawn", "--project", "mockproj", "--harness", "opencode",
              "--model", model, "--mode", "chat", "--name", name, "--prompt", prompt).stdout
    assert out.startswith("spawned session "), out
    return out.split()[-1]


def test_spawn_creates_a_worktree_and_an_opencode_session(env):
    local = spawn(env)
    assert local == "oc0001"
    session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
    worktree = env["data"] / "worktrees" / "mockproj" / local
    assert session["worktree"] == str(worktree)
    assert (worktree / "README.md").exists()
    assert session["branch"] == "ao/" + local
    assert session["model"] == "github-copilot/mai-code-2-flash"

    api_session = oc_state(env)["sessions"][session["api_id"]]
    assert api_session["title"] == "worker-cline"
    assert api_session["model"] == {"providerID": "github-copilot", "id": "mai-code-2-flash"}
    assert api_session["location"] == {"directory": str(worktree)}
    assert oc_state(env)["prompts"][0]["text"] == "do the task"


def test_bare_model_names_use_the_default_provider(env):
    local = spawn(env, model="mai-code-2-flash")
    session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
    assert session["model"] == "github-copilot/mai-code-2-flash"


def test_send_and_history_render_newest_turn_first(env):
    local = spawn(env, prompt="first")
    run(env, "send", "--session", local, "--message", "second")
    out = run(env, "session", "history", local).stdout
    assert "## Turn 2" in out and "## Turn 1" in out
    assert out.index("## Turn 2") < out.index("## Turn 1")
    assert "ack: second" in out and "ack: first" in out
    # orch2 counts turns with this exact marker and takes the newest Assistant block
    assert out.count("## Turn ") == 2
    newest = out.split("Assistant:")[1].split("\n## Turn ")[0].strip()
    assert newest == "ack: second"


def test_get_maps_active_permissions_and_killed(env):
    local = spawn(env)
    session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
    assert "activity: idle" in run(env, "session", "get", local).stdout

    state = oc_state(env)
    state["active"] = [session["api_id"]]
    env["state"].write_text(json.dumps(state))
    assert "activity: working" in run(env, "session", "get", local).stdout

    state["perms"] = {session["api_id"]: [{"id": "req1"}]}
    env["state"].write_text(json.dumps(state))
    assert "activity: waiting_input" in run(env, "session", "get", local).stdout

    run(env, "session", "interrupt", local)
    assert session["api_id"] in oc_state(env)["interrupted"]
    run(env, "session", "kill", local)
    assert session["api_id"] in oc_state(env)["deleted"]
    assert "activity: exited" in run(env, "session", "get", local).stdout


def test_unknown_session_is_an_error(env):
    register(env)
    r = run(env, "session", "history", "oc9999", ok=False)
    assert r.returncode == 1 and "unknown session" in r.stderr


def test_usage_reports_cost_and_tokens(env):
    local = spawn(env)
    session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
    state = oc_state(env)
    state["sessions"][session["api_id"]]["cost"] = 0.25
    state["sessions"][session["api_id"]]["tokens"] = {"input": 100, "output": 40,
                                                      "reasoning": 0,
                                                      "cache": {"read": 60, "write": 0}}
    env["state"].write_text(json.dumps(state))
    out = json.loads(run(env, "usage", "--json").stdout)
    entry = out["sessions"][local]
    assert entry["calls"] == 1
    assert entry["input"] == 100 and entry["cached"] == 60 and entry["uncached"] == 40
    assert entry["output"] == 40
    assert entry["est_cost_usd"] == 0.25
    assert out["big_model_cost_usd"] == 0.25


def test_usage_survives_kill(env):
    """orch2 settles usage after killing sessions, so cost must be cached before DELETE."""
    local = spawn(env)
    session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
    state = oc_state(env)
    state["sessions"][session["api_id"]]["cost"] = 0.75
    state["sessions"][session["api_id"]]["tokens"] = {"input": 20, "output": 5, "reasoning": 0,
                                                      "cache": {"read": 10, "write": 0}}
    env["state"].write_text(json.dumps(state))
    run(env, "session", "kill", local)
    out = json.loads(run(env, "usage", "--json").stdout)
    assert out["sessions"][local]["est_cost_usd"] == 0.75
    assert out["sessions"][local]["output"] == 5
    assert out["sessions"][local]["calls"] == 1


def test_forum_mirrors_posts_once_and_skips_bots(env):
    a = spawn(env, prompt="a", name="Ada")
    b = spawn(env, prompt="b", name="Bram")
    run_dir = env["tmp"] / "run"
    run_dir.mkdir()
    posts = [
        {"id": 1, "alias": "Bot", "kind": "bot", "text": "measured facts"},
        {"id": 2, "alias": "Ada", "kind": "post", "text": "I will use a lookup table"},
        {"id": 3, "alias": "Prof", "kind": "ruling", "text": "keep the spec"},
    ]
    (run_dir / "thread.jsonl").write_text("\n".join(json.dumps(p) for p in posts) + "\n")
    out = run(env, "forum", "--run-dir", str(run_dir), "--project", "mockproj").stdout
    assert "pushed 4 messages" in out, out  # 2 posts x 2 sessions
    state = oc_state(env)
    for local in (a, b):
        session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
        pushed = state["synthetic"][session["api_id"]]
        assert len(pushed) == 2
        assert all("[#2]" in text or "[#3]" in text for text in pushed)
        assert not any("measured facts" in text for text in pushed)

    run(env, "forum", "--run-dir", str(run_dir), "--project", "mockproj")
    state = oc_state(env)
    for local in (a, b):
        session = json.loads((env["data"] / "ocao" / "sessions" / f"{local}.json").read_text())
        assert len(state["synthetic"][session["api_id"]]) == 2
