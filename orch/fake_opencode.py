#!/usr/bin/env python3
"""A tiny stand-in for `opencode api`, used by orch/test_ocao.py.

State lives in $FAKE_OC_STATE (JSON). Only the endpoints ocao.py needs exist.
"""
import json
import os
import sys

STATE_PATH = os.environ.get("FAKE_OC_STATE")


def load():
    try:
        with open(STATE_PATH, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError):
        return {"projects": [], "sessions": {}, "active": [], "perms": {}, "synthetic": {},
                "deleted": [], "counter": 0, "prompts": []}


def save(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(state, handle, indent=1)
    os.replace(tmp, STATE_PATH)


def flag(argv, name, default=None):
    try:
        return argv[argv.index(name) + 1]
    except (ValueError, IndexError):
        return default


def emit(value):
    if value is not None:
        print(json.dumps(value))
    return 0


def fail(message):
    sys.stderr.write(message + "\n")
    return 1


def main(argv):
    state = load()
    if argv and argv[0] == "api":
        argv = argv[1:]
    try:
        method, path = argv[0].lower(), argv[1]
    except IndexError:
        return fail("usage: fake_opencode.py <method> <path> [--data json]")
    body = flag(argv, "--data")
    payload = json.loads(body) if body else None
    parts = path.split("?")[0].strip("/").split("/")

    if path.startswith("/api/project") and method == "get":
        return emit([{"id": p.get("id"), "canonical": p.get("path")}
                     for p in state.get("projects", [])])

    if path.startswith("/api/session/active") and method == "get":
        return emit({"data": {sid: {"type": "running"} for sid in state.get("active", [])}})

    if path.startswith("/api/session/") and len(parts) >= 4:
        sid = parts[2]
        action = parts[3]
        session = state["sessions"].get(sid)
        if action in ("permission", "form") and method == "get":
            if session is None:
                return fail("SessionNotFoundError")
            data = state.get("perms", {}).get(sid, []) if action == "permission" else []
            return emit({"data": data})
        if action == "message" and method == "get":
            if session is None:
                return fail("SessionNotFoundError")
            return emit({"data": session["messages"], "cursor": {"previous": None, "next": None}})
        if action == "prompt" and method == "post":
            if session is None:
                return fail("SessionNotFoundError")
            text = payload.get("text", "")
            state.setdefault("prompts", []).append({"sid": sid, "text": text})
            session["messages"].append({"type": "user", "text": text})
            reply = (state.get("replies") or {}).get(text) or ("ack: " + text)
            session["messages"].append({"type": "assistant", "content": [{"type": "text", "text": reply}]})
            save(state)
            return emit({"data": {"id": "msg"}})
        if action == "synthetic" and method == "post":
            if session is None:
                return fail("SessionNotFoundError")
            text = payload.get("text", "")
            state.setdefault("synthetic", {}).setdefault(sid, []).append(text)
            session["messages"].append({"type": "synthetic", "text": text})
            save(state)
            return emit({"data": {"id": "msg"}})
        if action == "interrupt" and method == "post":
            if session is None:
                return fail("SessionNotFoundError")
            state.setdefault("interrupted", []).append(sid)
            save(state)
            return emit({"data": {}})
        if action == "wait" and method == "post":
            return emit(None)
        if action == "delete" or (action == "session" and method == "delete"):
            state.setdefault("deleted", []).append(sid)
            save(state)
            return emit(None)

    if path.startswith("/api/experimental/session/") and path.endswith("/wait") and method == "post":
        return emit(None)

    if path == "/api/session" and method == "post":
        state["counter"] = int(state.get("counter", 0)) + 1
        sid = payload.get("id") or "ses_fake%04d" % state["counter"]
        state["sessions"][sid] = {
            "messages": [],
            "title": payload.get("title"),
            "location": payload.get("location"),
            "model": payload.get("model"),
            "agent": payload.get("agent"),
        }
        save(state)
        return emit({"data": {"id": sid, "title": payload.get("title"),
                              "model": payload.get("model"),
                              "location": payload.get("location")}})

    if path.startswith("/api/session/") and len(parts) == 3 and method == "get":
        sid = parts[2]
        session = state["sessions"].get(sid)
        if session is None or sid in state.get("deleted", []):
            return fail("SessionNotFoundError")
        return emit({"data": {"id": sid, "title": session.get("title"),
                              "model": session.get("model"),
                              "location": session.get("location"),
                              "cost": session.get("cost", 0),
                              "tokens": session.get("tokens", {"input": 0, "output": 0,
                                                               "reasoning": 0,
                                                               "cache": {"read": 0, "write": 0}})}})

    if path.startswith("/api/session/") and method == "delete":
        sid = parts[2]
        state.setdefault("deleted", []).append(sid)
        save(state)
        return emit(None)

    return fail("unhandled fake endpoint: %s %s" % (method, path))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
