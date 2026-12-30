#!/usr/bin/env python3
"""`ao`-compatible adapter backed by the OpenCode server.

orch2.py only talks to `ao` through a tiny surface: project ls/add, spawn, send,
session history/get/interrupt/kill. This script implements that surface on top
of `opencode api`, so the same orchestrator can race OpenCode sessions (and any
model/provider OpenCode offers, including cheap subscription models) instead of
cline/copilot harnesses.

    AO_BIN=/abs/path/orch/ocao.py python3 orch/orch2.py --project myproj ...

Workers are real OpenCode sessions in real git worktrees, so every session can
be opened as a tab in the OpenCode app and watched live. `ocao forum` mirrors
the orchestrator's forum thread into the workers' sessions as synthetic
messages (context only: it never wakes them or starts a turn).

Config/env:
  OPENCODE_BIN   path/name of the opencode CLI (default: opencode)
  AO_DATA_DIR    ao-style data dir; worktrees and adapter state live here
  OCAO_PROVIDER  default provider for bare model names (default github-copilot)
  OCAO_AGENT     optional OpenCode agent id for worker sessions
  OCAO_REMOVE_WORKTREES=1  remove a worker's worktree on `session kill`
"""
import hashlib
import json
import os
import subprocess
import sys
import time

OC = os.environ.get("OPENCODE_BIN") or "opencode"
DATA = os.environ.get("AO_DATA_DIR") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
STATE = os.path.join(DATA, "ocao")
SESSIONS = os.path.join(STATE, "sessions")
PROJECTS = os.path.join(STATE, "projects.json")
DEFAULT_PROVIDER = os.environ.get("OCAO_PROVIDER", "github-copilot")
AGENT = os.environ.get("OCAO_AGENT", "")


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle, indent=1)
    os.replace(tmp, path)


def api(method, path, payload=None, cwd=None):
    """One `opencode api` call. Returns parsed JSON, or None for an empty body."""
    cmd = [OC, "api", method, path]
    if payload is not None:
        cmd += ["--data", json.dumps(payload)]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           cwd=cwd or STATE, timeout=120)
    except FileNotFoundError:
        raise RuntimeError(f"opencode CLI not found: {OC} (set OPENCODE_BIN)")
    out = (r.stdout or "").strip()
    if r.returncode != 0:
        raise RuntimeError(f"opencode api {method} {path} failed: {(out or r.stderr).strip()[:400]}")
    if not out:
        return None
    try:
        data = json.loads(out)
    except ValueError:
        raise RuntimeError(f"opencode api {method} {path} returned non-JSON: {out[:300]}")
    if isinstance(data, dict) and str(data.get("_tag", "")).endswith("Error"):
        raise RuntimeError(f"opencode api {method} {path}: {data.get('message') or data}")
    return data


def flag(argv, name, default=None):
    try:
        return argv[argv.index(name) + 1]
    except (ValueError, IndexError):
        return default


def projects():
    return read_json(PROJECTS, {})


def project_path(project):
    entry = projects().get(project)
    if isinstance(entry, str):
        return entry
    if isinstance(entry, dict):
        return entry.get("path")
    return None


def split_model(model):
    model = (model or "").strip()
    if "/" in model:
        provider, name = model.split("/", 1)
        return provider, name
    return DEFAULT_PROVIDER, model


def session_file(local):
    return os.path.join(SESSIONS, local + ".json")


def load_session(local):
    state = read_json(session_file(local), None)
    if not state:
        raise RuntimeError(f"unknown session: {local}")
    return state


def all_sessions(project=None):
    out = []
    if not os.path.isdir(SESSIONS):
        return out
    for name in sorted(os.listdir(SESSIONS)):
        if not name.endswith(".json"):
            continue
        state = read_json(os.path.join(SESSIONS, name), None)
        if state and (not project or state.get("project") == project):
            out.append(state)
    return out


def git(args, cwd, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


# ---- commands ---------------------------------------------------------------------------

def cmd_project(argv):
    sub = argv[0] if argv else "ls"
    if sub == "add":
        pid = flag(argv, "--id") or flag(argv, "--name")
        path = os.path.abspath(os.path.expanduser(flag(argv, "--path", "")))
        if not pid or not os.path.isdir(path):
            raise RuntimeError("project add needs --id and an existing --path")
        known = projects()
        known[pid] = {"path": path, "name": flag(argv, "--name", pid)}
        write_json(PROJECTS, known)
        print(f"added project {pid} at {path}")
        return 0
    for pid, entry in sorted(projects().items()):
        path = entry if isinstance(entry, str) else entry.get("path", "")
        print(f"{pid}\t{path}")
    return 0


def cmd_spawn(argv):
    project = flag(argv, "--project", "")
    path = project_path(project)
    if not path:
        raise RuntimeError(f"project {project!r} is not registered; run: ocao project add --path ... --id {project}")
    name = flag(argv, "--name", "worker")
    model = flag(argv, "--model", "")
    prompt = flag(argv, "--prompt", "")
    provider, model_id = split_model(model)
    os.makedirs(SESSIONS, exist_ok=True)
    n = 0
    while os.path.exists(session_file("oc%04d" % (n + 1))):
        n += 1
    local = "oc%04d" % (n + 1)
    worktree = os.path.join(DATA, "worktrees", project, local)
    branch = "ao/" + local
    os.makedirs(os.path.dirname(worktree), exist_ok=True)
    r = git(["worktree", "add", "-q", "-b", branch, worktree, "origin/main"], path, check=False)
    if r.returncode:
        raise RuntimeError("worktree add failed: " + (r.stdout + r.stderr).strip()[:400])
    payload = {
        "title": name,
        "location": {"directory": worktree},
        "model": {"providerID": provider, "id": model_id},
    }
    if AGENT:
        payload["agent"] = AGENT
    created = api("post", "/api/session", payload, cwd=path) or {}
    info = created.get("data") or {}
    api_id = info.get("id")
    if not api_id:
        raise RuntimeError("opencode did not return a session id: " + json.dumps(created)[:300])
    state = {"id": local, "api_id": api_id, "project": project, "name": name,
             "model": f"{provider}/{model_id}", "worktree": worktree, "branch": branch,
             "created": time.time(), "calls": 1}
    write_json(session_file(local), state)
    api("post", f"/api/session/{api_id}/prompt", {"text": prompt}, cwd=worktree)
    print("spawned session " + local)
    return 0


def cmd_send(argv):
    local = flag(argv, "--session", "")
    message = flag(argv, "--message", "")
    state = load_session(local)
    api("post", f"/api/session/{state['api_id']}/prompt", {"text": message},
        cwd=state["worktree"])
    state["calls"] = int(state.get("calls", 0)) + 1
    write_json(session_file(local), state)
    print("ok")
    return 0


def _messages(api_id, cwd):
    data = api("get", f"/api/session/{api_id}/message?order=asc&limit=200", cwd=cwd) or {}
    return data.get("data") or []


def _turns(messages):
    """Group messages into (user, assistant text) turns, oldest first."""
    turns, current = [], None
    for message in messages:
        kind = message.get("type")
        if kind == "user":
            if current:
                turns.append(current)
            current = {"user": message.get("text", ""), "assistant": []}
        elif kind == "assistant":
            if current is None:
                current = {"user": "", "assistant": []}
            text = "\n".join(part.get("text", "") for part in message.get("content", [])
                             if part.get("type") == "text" and part.get("text"))
            if text:
                current["assistant"].append(text)
    if current:
        turns.append(current)
    return turns


def cmd_history(argv):
    local = argv[0] if argv else ""
    state = load_session(local)
    turns = _turns(_messages(state["api_id"], state["worktree"]))
    total = len(turns)
    for offset, turn in enumerate(reversed(turns)):
        print(f"## Turn {total - offset}")
        print("User: " + turn["user"].replace("\n", " ")[:400])
        print("Assistant: " + "\n".join(turn["assistant"]))
        print()
    return 0


def cmd_get(argv):
    local = argv[0] if argv else ""
    state = load_session(local)
    api_id = state["api_id"]
    if state.get("killed"):
        activity = "exited"
    else:
        active = (api("get", "/api/session/active", cwd=state["worktree"]) or {}).get("data") or {}
        perms = (api("get", f"/api/session/{api_id}/permission", cwd=state["worktree"]) or {}).get("data") or []
        forms = (api("get", f"/api/session/{api_id}/form", cwd=state["worktree"]) or {}).get("data") or []
        if perms or forms:
            activity = "waiting_input"
        elif api_id in active:
            activity = "working"
        else:
            activity = "idle"
    print("activity: " + activity)
    print("branch: " + state["branch"])
    print("worktree: " + state["worktree"])
    return 0


def cmd_interrupt(argv):
    local = argv[0] if argv else ""
    state = load_session(local)
    api("post", f"/api/session/{state['api_id']}/interrupt", {}, cwd=state["worktree"])
    print("interrupted")
    return 0


def cmd_kill(argv):
    local = argv[0] if argv else ""
    state = load_session(local)
    _snapshot_usage(state)  # the API session is about to disappear; keep its cost/tokens for the report
    try:
        api("delete", f"/api/session/{state['api_id']}", cwd=state["worktree"])
    except RuntimeError:
        pass  # already gone
    state["killed"] = True
    write_json(session_file(local), state)
    if os.environ.get("OCAO_REMOVE_WORKTREES") == "1":
        path = project_path(state["project"])
        if path:
            git(["worktree", "remove", "--force", state["worktree"]], path, check=False)
    print("killed")
    return 0


def _snapshot_usage(state):
    """Cache cost/tokens on the session state so usage survives `session kill` (the API session is deleted)."""
    try:
        info = (api("get", f"/api/session/{state['api_id']}", cwd=state["worktree"]) or {}).get("data") or {}
    except RuntimeError:
        info = {}
    if info:
        state["cost"] = info.get("cost", state.get("cost", 0))
        state["tokens"] = info.get("tokens", state.get("tokens"))
        write_json(session_file(state["id"]), state)
    return info


def cmd_usage(argv):
    """Usage snapshot in ao.db's usual shape; orch2 prefers it when an adapter provides one."""
    sessions = {}
    for state in all_sessions():
        info = _snapshot_usage(state)
        tokens = info.get("tokens") or state.get("tokens") or {}
        cache = tokens.get("cache") or {}
        sessions[state["id"]] = {
            "calls": int(state.get("calls", 0)),
            "input": tokens.get("input", 0),
            "cached": cache.get("read", 0),
            "uncached": max(0, tokens.get("input", 0) - cache.get("read", 0)),
            "output": tokens.get("output", 0),
            "est_cost_usd": round(float(info.get("cost") or state.get("cost") or 0), 4),
            "peak_context": 0,
        }
    big = [value for value in sessions.values() if value["calls"]]
    out = {
        "sessions": sessions,
        "big_model_uncached_in": sum(value["uncached"] for value in big),
        "big_model_out": sum(value["output"] for value in big),
        "big_model_cost_usd": round(sum(value["est_cost_usd"] for value in big), 4),
    }
    print(json.dumps(out))
    return 0


FORUM_STATE_DIR = STATE


def _forum_state_path(run_dir):
    """One cursor per run dir: post ids restart at 1 in every run."""
    digest = hashlib.sha1(os.path.abspath(run_dir).encode("utf-8")).hexdigest()[:12]
    return os.path.join(FORUM_STATE_DIR, f"forum-{digest}.json")


def _thread_posts(run_dir):
    path = os.path.join(run_dir, "thread.jsonl")
    posts = []
    try:
        with open(path, "r", encoding="utf-8") as handle:
            for line in handle:
                try:
                    post = json.loads(line)
                except ValueError:
                    continue
                if isinstance(post, dict):
                    posts.append(post)
    except OSError:
        return posts
    return posts


def cmd_forum(argv):
    """Mirror new forum posts into every worker session of the project as synthetic context."""
    run_dir = os.path.abspath(os.path.expanduser(flag(argv, "--run-dir", "")))
    project = flag(argv, "--project", "")
    follow = "--follow" in argv
    interval = float(flag(argv, "--interval", "5"))
    state_path = _forum_state_path(run_dir)
    state = read_json(state_path, {"last_id": 0})
    while True:
        sessions = all_sessions(project or None)
        posts = _thread_posts(run_dir)
        pushed = 0
        for post in sorted(posts, key=lambda p: p.get("id", 0)):
            if post.get("id", 0) <= state.get("last_id", 0):
                continue
            state["last_id"] = post.get("id", state.get("last_id", 0))
            if post.get("kind") == "bot" or not sessions:
                continue
            line = "[#%s] %s (%s): %s" % (post.get("id"), post.get("alias", "?"),
                                          post.get("kind", "post"), post.get("text", ""))
            for session in sessions:
                try:
                    api("post", f"/api/session/{session['api_id']}/synthetic",
                        {"text": "FORUM " + line}, cwd=session["worktree"])
                    pushed += 1
                except RuntimeError as e:
                    sys.stderr.write(f"forum push to {session['id']} failed: {str(e)[:160]}\n")
        if pushed:
            write_json(state_path, state)
            print(f"forum: pushed {pushed} messages")
        if not follow:
            return 0
        time.sleep(interval)


def main(argv):
    if not argv:
        sys.stderr.write(__doc__)
        return 2
    os.makedirs(STATE, exist_ok=True)
    cmd = argv[0]
    try:
        if cmd == "project":
            return cmd_project(argv[1:])
        if cmd == "spawn":
            return cmd_spawn(argv[1:])
        if cmd == "send":
            return cmd_send(argv[1:])
        if cmd == "forum":
            return cmd_forum(argv[1:])
        if cmd == "usage":
            return cmd_usage(argv[1:])
        if cmd == "session":
            sub = argv[1] if len(argv) > 1 else ""
            rest = argv[2:]
            if sub == "history":
                return cmd_history(rest)
            if sub == "get":
                return cmd_get(rest)
            if sub == "interrupt":
                return cmd_interrupt(rest)
            if sub == "kill":
                return cmd_kill(rest)
            raise RuntimeError("unknown session command: " + sub)
        raise RuntimeError("unknown command: " + cmd)
    except RuntimeError as e:
        sys.stderr.write(str(e)[:800] + "\n")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
