#!/usr/bin/env python3
"""Deterministic stand-in for the `ao` CLI, used by the end-to-end tests.

It implements just enough of the real interface for `orch2.py` to run without a
model: project registration, spawn (with a real git worktree and branch), send,
session history/get/interrupt/kill. The replies and file edits come from a JSON
scenario, so an entire run is reproducible and offline.

Environment:
  AO_DATA_DIR  required; ao's data dir (sqlite db and worktrees live here)
  AO_SCENARIO  required; path to the scenario json

Scenario shape:
{
  "project_path": "/abs/path/to/repo",
  "actors": {
    "<spawn name or model or 'harness/model' or '_default'>": [step, ...]
  }
}

A step is an object; every key is optional:
  "match":   regex; the step is used only for a prompt that matches (steps
             without "match" are used in order as a fallback)
  "reply":   the assistant answer for this turn
  "write":   {relpath: content}    files to create/overwrite in the worktree
  "append":  {relpath: content}    text to append
  "delete":  [relpath, ...]        files to remove
  "commit":  true or a message     commit the changes on the session branch
  "needs_input": true              report `waiting_input` until interrupted
  "stuck":   true                  report `working` forever (wait timeout)
"""
import fcntl
import json
import os
import re
import sqlite3
import subprocess
import sys

DATA = os.environ.get("AO_DATA_DIR") or ""
SCENARIO = os.environ.get("AO_SCENARIO") or ""
FAKE = os.path.join(DATA, "fake")
SESSIONS = os.path.join(FAKE, "sessions")


def load_scenario():
    try:
        with open(SCENARIO, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {}


def flag(argv, name, default=None):
    try:
        return argv[argv.index(name) + 1]
    except (ValueError, IndexError):
        return default


def session_dir(sid):
    return os.path.join(SESSIONS, sid)


def read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return default


def write_json(path, value):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(value, handle)
    os.replace(tmp, path)


class FileLock:
    def __init__(self, path):
        self.path = path
        self.handle = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.handle = open(self.path, "w")
        fcntl.flock(self.handle, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.handle, fcntl.LOCK_UN)
        self.handle.close()


def ensure_db():
    """ao's db must exist and carry the tables orch2 reads (doctor + usage)."""
    path = os.path.join(DATA, "ao.db")
    os.makedirs(DATA, exist_ok=True)
    con = sqlite3.connect(path)
    try:
        con.executescript(
            "create table if not exists agent_model_catalog (id text);"
            "create table if not exists usage_bindings (id text, session_id text);"
            "create table if not exists model_usage_events (binding_id text, input_tokens integer,"
            " cached_input_tokens integer, uncached_input_tokens integer, output_tokens integer,"
            " estimated_cost_nanos integer);"
            "create table if not exists conversation_provider_events (session_id text, method text,"
            " payload_json text);"
        )
        con.commit()
    finally:
        con.close()


def git(args, cwd, check=True):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def allocate_session(meta):
    os.makedirs(SESSIONS, exist_ok=True)
    with FileLock(os.path.join(FAKE, "counter.lock")):
        path = os.path.join(FAKE, "counter")
        try:
            n = int(open(path).read().strip() or "0")
        except (OSError, ValueError):
            n = 0
        n += 1
        open(path, "w").write(str(n))
    sid = "s%04d" % n
    d = session_dir(sid)
    os.makedirs(d, exist_ok=True)
    meta.update({"sid": sid, "turns": [], "used": [], "activity": "idle", "killed": False,
                 "needs_input": False, "stuck": False})
    write_json(os.path.join(d, "meta.json"), meta)
    return sid


def actor_key(scenario, meta):
    actors = scenario.get("actors", {})
    for key in (meta.get("name"), meta.get("model"), f"{meta.get('harness')}/{meta.get('model')}", "_default"):
        if key and key in actors:
            return key
    return None


def pick_step(steps, used, prompt):
    for i, step in enumerate(steps):
        if i in used or not step.get("match"):
            continue
        try:
            if re.search(step["match"], prompt or "", re.S | re.I):
                return i, step
        except re.error:
            continue
    for i, step in enumerate(steps):
        if i in used or step.get("match"):
            continue
        return i, step
    return None, {}


def apply_files(worktree, step):
    changed = False
    for name, content in (step.get("write") or {}).items():
        path = os.path.join(worktree, name)
        os.makedirs(os.path.dirname(path) or worktree, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(content)
        changed = True
    for name, content in (step.get("append") or {}).items():
        path = os.path.join(worktree, name)
        os.makedirs(os.path.dirname(path) or worktree, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(content)
        changed = True
    for name in step.get("delete") or []:
        path = os.path.join(worktree, name)
        if os.path.exists(path):
            os.remove(path)
            changed = True
    return changed


def run_turn(sid, prompt):
    """Execute the next scenario step for this session and record the turn."""
    d = session_dir(sid)
    with FileLock(os.path.join(d, "lock")):
        meta = read_json(os.path.join(d, "meta.json"), None)
        if meta is None or meta.get("killed"):
            return
        scenario = load_scenario()
        key = actor_key(scenario, meta)
        steps = scenario.get("actors", {}).get(key, []) if key else []
        index, step = pick_step(steps, meta["used"], prompt)
        if index is not None:
            meta["used"].append(index)
        worktree = meta["worktree"]
        if step.get("needs_input"):
            meta["needs_input"] = True
            meta["activity"] = "waiting_input"
        else:
            meta["needs_input"] = False
            meta["activity"] = "working"
        write_json(os.path.join(d, "meta.json"), meta)

        if step.get("sleep"):
            import time
            time.sleep(float(step["sleep"]))

        changed = apply_files(worktree, step) if os.path.isdir(worktree) else False
        if changed and step.get("commit"):
            message = step["commit"] if isinstance(step["commit"], str) else "work"
            git(["add", "-A"], worktree)
            git(["-c", "user.name=Fake Worker", "-c", "user.email=fake@example.com",
                 "commit", "-q", "--allow-empty", "-m", message], worktree)

        meta = read_json(os.path.join(d, "meta.json"), meta)
        if step.get("stuck"):
            meta["stuck"] = True
            meta["activity"] = "working"
        elif not step.get("needs_input"):
            meta["stuck"] = False
            meta["activity"] = "idle"
        meta["turns"].append({"prompt": prompt or "", "reply": step.get("reply", "")})
        write_json(os.path.join(d, "meta.json"), meta)


def cmd_spawn(argv):
    scenario = load_scenario()
    project = flag(argv, "--project", "")
    name = flag(argv, "--name", "agent")
    harness = flag(argv, "--harness", "fake")
    model = flag(argv, "--model", "fake-model")
    prompt = flag(argv, "--prompt", "")

    if scenario.get("fail_spawn"):
        sys.stderr.write("spawn failed on purpose\n")
        return 1
    repo = scenario.get("project_path")
    if not repo:
        sys.stderr.write("scenario has no project_path\n")
        return 1
    meta = {"project": project, "name": name, "harness": harness, "model": model}
    sid = allocate_session(meta)
    worktree = os.path.join(DATA, "worktrees", project, sid)
    branch = "ao/" + sid
    os.makedirs(os.path.dirname(worktree), exist_ok=True)
    r = git(["worktree", "add", "-q", "-b", branch, worktree, "origin/main"], repo, check=False)
    if r.returncode:
        sys.stderr.write("worktree add failed: " + r.stdout + r.stderr)
        return 1
    meta = read_json(os.path.join(session_dir(sid), "meta.json"), meta)
    meta.update({"worktree": worktree, "branch": branch})
    write_json(os.path.join(session_dir(sid), "meta.json"), meta)
    run_turn(sid, prompt)
    print("spawned session " + sid)
    return 0


def cmd_send(argv):
    sid = flag(argv, "--session")
    message = flag(argv, "--message", "")
    if not sid or not os.path.isdir(session_dir(sid)):
        sys.stderr.write("unknown session\n")
        return 1
    run_turn(sid, message)
    print("ok")
    return 0


def cmd_session(argv):
    sub = argv[0] if argv else ""
    sid = argv[1] if len(argv) > 1 else ""
    path = os.path.join(session_dir(sid), "meta.json")
    meta = read_json(path, None)
    if meta is None:
        if sub == "history":
            return 0
        print("activity: ?")
        return 0
    if sub == "history":
        for n, turn in enumerate(reversed(meta.get("turns", [])), 1):
            number = len(meta["turns"]) - n + 1
            print("## Turn %d" % number)
            print("User: " + turn["prompt"].replace("\n", " ")[:400])
            print("Assistant: " + turn["reply"])
            print()
        return 0
    if sub == "get":
        if meta.get("stuck"):
            activity = "working"
        elif meta.get("needs_input"):
            activity = "waiting_input"
        elif meta.get("killed"):
            activity = "exited"
        else:
            activity = "idle"
        print("activity: " + activity)
        print("branch: " + str(meta.get("branch")))
        print("worktree: " + str(meta.get("worktree")))
        return 0
    if sub == "interrupt":
        with FileLock(os.path.join(session_dir(sid), "lock")):
            meta = read_json(path, meta)
            meta["needs_input"] = False
            meta["activity"] = "idle"
            write_json(path, meta)
        print("interrupted")
        return 0
    if sub == "kill":
        with FileLock(os.path.join(session_dir(sid), "lock")):
            meta = read_json(path, meta)
            meta["killed"] = True
            write_json(path, meta)
        print("killed")
        return 0
    sys.stderr.write("unknown session command: " + sub + "\n")
    return 1


def main(argv):
    if not DATA or not SCENARIO:
        sys.stderr.write("AO_DATA_DIR and AO_SCENARIO are required\n")
        return 2
    os.makedirs(FAKE, exist_ok=True)
    ensure_db()
    if not argv:
        sys.stderr.write("usage: fake_ao.py <command>\n")
        return 2
    cmd = argv[0]
    if cmd == "project":
        sub = argv[1] if len(argv) > 1 else "ls"
        if sub == "ls":
            scenario = load_scenario()
            print("%s\t%s" % (scenario.get("project_id", "mockproj"), scenario.get("project_path", "")))
            return 0
        print("ok")
        return 0
    if cmd == "spawn":
        return cmd_spawn(argv[1:])
    if cmd == "send":
        return cmd_send(argv[1:])
    if cmd == "session":
        return cmd_session(argv[1:])
    sys.stderr.write("unknown command: " + cmd + "\n")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
