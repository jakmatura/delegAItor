#!/usr/bin/env python3
"""Planning chat in front of orch2.

You talk to a planner (Claude Sonnet by default, Opus on request) that reads the repo
and any documents you point at, asks about unclear points, and writes a BRIEF. `/go`
hands the brief to the deterministic loop in orch2.py (Opus oracle writes spec + hidden
contract, cheap workers implement, contract gate decides). The planner never controls
the loop and never writes code.

    python3 orch/chat.py --repo /abs/path/to/git/repo [--config /abs/path/config.json]

Point at context with @path (files or dirs, anywhere on disk): "see @docs/design.md".
Commands:
  /opus [msg]   switch the planner to Opus for harder planning (also: say "harder help")
  /sonnet       back to Sonnet            /model   show planner model and cost
  /brief        show the current brief    /go      run the loop on the brief; the validated contract
                is shown first: type corrections, /approve or /abort  (/go noreview skips the pause)
                use `/go vplan` for V-plan stages; `/go vplan plain` uses plain worker specs
  /say <text>   append a V-plan reply to the active run's inbox.md
  /pr           push the last winning branch and open a draft PR with the contract and results (asks first)
  /status       context files, brief, last run   /new  forget the conversation
  /repo PATH    switch repo               /pool, /last, /help, /quit
Ctrl-C during a run stops it.
"""
import argparse, json, os, re, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
ORCH = os.path.join(HERE, "orch2.py")
AO = os.environ.get("AO_BIN") or (os.path.join(ROOT, "bin", "ao") if os.path.exists(os.path.join(ROOT, "bin", "ao")) else "ao")
os.environ.setdefault("AO_DATA_DIR", os.path.join(ROOT, "data"))
BRIEF_OPEN, BRIEF_CLOSE = "=== BRIEF ===", "=== END BRIEF ==="
MAX_DECISIONS = 2200  # orch2 messages to the oracle are capped near 4000 chars

PLANNER_PROMPT = f"""You are the planning front end of a coding orchestrator. The user describes a goal; your job is to turn it into a precise BRIEF that a separate pipeline will execute (an advisor model writes the spec and a hidden test contract, cheap models implement, the contract decides pass/fail). You never write or edit code and never run commands that change anything; use Read, Grep and Glob only.

How to work:
- Read the repo (your working directory) and every document the user points at before asking anything. Paths in the user's message marked as context are authoritative.
- Play back your understanding briefly, then ask about what is unclear. At most two questions per turn, and only questions whose answer changes what gets built (behaviour, edge cases, interfaces, constraints, non-goals). Prefer a concrete guess the user can correct over an open question. If the user says "just decide", decide and say so.
- Correct the user when a document or the code contradicts what they said, and say which file.
- The pipeline limit: ONE python source file plus ONE pytest file per run. If the goal is bigger, propose a split into ordered runs and brief the first one.
- When nothing material is open (or the user asks to go ahead), end your message with the brief in exactly this form, valid JSON, and nothing after it:
{BRIEF_OPEN}
{{"task": "<precise self-contained implementation request>", "src": "<repo-relative path of the python file to change or create>", "tests": "<repo-relative path of the pytest file to extend or create>", "decisions": "<bullets: every convention, constraint, non-goal and edge-case behaviour agreed in this chat, under {MAX_DECISIONS} chars>", "context": ["<absolute paths of documents the spec writer must read>"]}}
{BRIEF_CLOSE}
- Revise and re-emit the whole brief whenever the user changes something. Be concise."""

HARDER = re.compile(r"harder help|need opus|switch to opus|use opus|this is hard", re.I)


def tr(s, n=200):
    return s if len(s) <= n else s[:n] + "..."


class Planner:
    def __init__(self, repo):
        self.repo, self.model, self.sid = repo, "sonnet", None
        self.cost = {"sonnet": 0.0, "opus": 0.0}
        self.dirs = set()

    def ask(self, msg):
        cmd = ["claude", "-p", "--output-format", "json", "--model", self.model,
               "--allowedTools", "Read", "Grep", "Glob",
               "--append-system-prompt", PLANNER_PROMPT]
        if self.sid:
            cmd += ["--resume", self.sid]
        for d in sorted(self.dirs):
            cmd += ["--add-dir", d]
        r = subprocess.run(cmd, input=msg, capture_output=True, text=True, cwd=self.repo,
                           env={**os.environ, "DISABLE_TELEMETRY": "1"})
        try:
            d = json.loads(r.stdout)
        except ValueError:
            raise RuntimeError("planner failed: " + tr(r.stdout + r.stderr, 400))
        self.sid = d.get("session_id", self.sid)
        c = d.get("total_cost_usd") or 0.0
        self.cost[self.model] += c
        if d.get("is_error"):
            raise RuntimeError("planner error: " + tr(str(d.get("result")), 400))
        return d.get("result", ""), c


def expand_refs(msg, repo, ctx, planner):
    """@path -> absolute path; remember it as context; allow its directory for the planner."""
    def sub(m):
        raw = m.group(1).rstrip(".,;:)")
        for base in (repo, os.getcwd()):
            p = os.path.abspath(os.path.join(base, os.path.expanduser(raw)))
            if os.path.exists(p):
                ctx.add(p)
                d = p if os.path.isdir(p) else os.path.dirname(p)
                if not p.startswith(repo + os.sep):
                    planner.dirs.add(d)
                return p
        return m.group(0)
    return re.sub(r"@(\S+)", sub, msg)


def split_brief(reply):
    """-> (text without brief block, brief dict or None, error or None)."""
    i = reply.rfind(BRIEF_OPEN)
    if i < 0:
        return reply.strip(), None, None
    j = reply.find(BRIEF_CLOSE, i)
    body = reply[i + len(BRIEF_OPEN): j if j > 0 else len(reply)].strip()
    body = re.sub(r"^```(?:json)?\s*|\s*```$", "", body)
    text = reply[:i].strip()
    try:
        b = json.loads(body)
    except ValueError as e:
        return text, None, f"planner emitted an unparseable brief ({e}); ask it to re-emit"
    miss = [k for k in ("task", "src", "tests") if not str(b.get(k, "")).strip()]
    if miss:
        return text, None, f"brief missing {miss}; ask the planner to complete it"
    b["decisions"] = str(b.get("decisions", ""))[:MAX_DECISIONS]
    b["context"] = [c for c in b.get("context", []) if isinstance(c, str)]
    return text, b, None


def show_brief(b):
    print(f"  task     : {b['task']}\n  src      : {b['src']}\n  tests    : {b['tests']}")
    print("  context  : " + (", ".join(b["context"]) or "-"))
    print("  decisions:\n" + "\n".join("    " + ln for ln in (b["decisions"] or "-").splitlines()))


SHOW = {  # event -> formatter; anything not listed is hidden
    "doctor": lambda d: "preflight " + ("ok" if d.get("ok") else "FAILED: " + "; ".join(d.get("problems", []))),
    "oracle_ask": lambda d: f"oracle: {d.get('kind')}",
    "contract_invalid": lambda d: "contract inconsistent with reference, retrying",
    "contract_verified": lambda d: "contract verified against reference",
    "contract_approved": lambda d: f"contract approved after {d.get('revision')} revision(s)",
    "revision_requested": lambda d: f"oracle revising contract (round {d.get('revision')})",
    "revision_rejected": lambda d: "revision failed validation, keeping the previous contract: " + tr(str(d.get("why")), 120),
    "revision_refused": lambda d: "revision cap reached, only /approve or /abort now",
    "report": lambda d: f"report saved: {d.get('file')}",
    "contract_summary": lambda d: f"contract: {d.get('tests')} hidden tests ({d.get('file')})",
    "worker_dispatch": lambda d: f"worker {d.get('harness')}/{d.get('model')} round {d.get('round')}",
    "race_plan": lambda d: f"race: difficulty={d.get('difficulty') or 'unrated'}, start {d.get('start')} worker(s), up to {d.get('max')}",
    "exchange": lambda d: f"federation: {d.get('to')} received peer reports",
    "worker_staggered": lambda d: f"no pass yet, adding {d.get('harness')}/{d.get('model')}",
    "race_result": lambda d: f"won by {d.get('winner')} in {d.get('seconds')}s",
    "worker_added": lambda d: f"added worker {d.get('harness')}",
    "worker_respawned": lambda d: f"respawned worker as {d.get('harness')}",
    "verify": lambda d: f"verify r{d.get('round')} {d.get('harness')}: " + ("pass" if d.get("ok") else "FAIL " + tr(str(d.get("why", "")).replace("\n", " "), 70)),
    "fix_dispatch": lambda d: f"fix round {d.get('round')} sent to {d.get('sid')}",
    "model_switch": lambda d: f"model switch to {d.get('to')}: " + ("ok" if d.get("ok") else "refused"),
    "peer_decision": lambda d: f"peer review {'on' if d.get('run') else 'skipped'} ({d.get('diff_lines')} lines)",
    "peer_review": lambda d: "peer review received",
    "delivered": lambda d: f"delivered: {d.get('summary')}  diff={d.get('diff')}  branch={d.get('branch')}",
    "aborted": lambda d: f"ABORTED: {d.get('why')}",
    "done": lambda d: f"{d.get('state')} in {d.get('seconds')}s, rounds={d.get('rounds', '-')}",
}


def register(repo):
    pid = "chat-" + re.sub(r"[^a-z0-9]+", "-", os.path.basename(repo.rstrip("/")).lower())
    r = subprocess.run([AO, "project", "ls"], capture_output=True, text=True)
    if pid not in r.stdout:
        a = subprocess.run([AO, "project", "add", "--path", repo, "--id", pid, "--name", pid],
                           capture_output=True, text=True)
        if a.returncode:
            raise RuntimeError("ao project add failed: " + tr(a.stdout + a.stderr))
    return pid


def review_prompt(d):
    """Show the validated contract and collect the user's decision. Returns the line for review.in."""
    print(f"\n  === CONTRACT REVIEW (revision {d['revision']}, {d['revisions_left']} left) ===")
    print(f"  oracle's difficulty rating: {d.get('difficulty') or 'none'} (decides how many workers start)")
    print("  validation: reference passes the contract" + ("; contract fails on the untouched repo" if d.get("fails_on_baseline") else "; baseline check skipped (no repo)"))
    for it in d["items"]:
        print(f"    {it['test']:<40} {it['check']}")
    print("  NOT CHECKED:\n" + "\n".join("    " + ln for ln in (d.get("not_checked") or "(oracle gave none)").splitlines()))
    print(f"  full spec, contract, reference: {d['run_dir']}")
    print("  type a correction in plain words, /approve to start the workers, /abort to stop")
    while True:
        line = input("  review> ").strip()
        if not line:
            continue
        if line in ("/approve", "/ok", "/go"):
            return "approve"
        if line == "/abort":
            return "abort"
        return "revise: " + line


def stream(ledger_path, proc):
    pos, buf = 0, ""
    while True:
        done = proc.poll() is not None
        if os.path.exists(ledger_path):
            with open(ledger_path) as f:
                f.seek(pos)
                buf += f.read()
                pos = f.tell()
        *lines, buf = buf.split("\n")
        for ln in lines:
            try:
                d = json.loads(ln)
            except ValueError:
                continue
            if d.get("event") == "contract_review":
                answer = review_prompt(d)
                tmp = os.path.join(d["run_dir"], "review.tmp")
                open(tmp, "w").write(answer)
                os.replace(tmp, os.path.join(d["run_dir"], "review.in"))
                continue
            fmt = SHOW.get(d.get("event"))
            if fmt:
                print(f"  [{d['t']}] {fmt(d)}", flush=True)
        if done:
            return
        time.sleep(1)


def read_events(ledger_path):
    if not os.path.exists(ledger_path):
        return []
    return [json.loads(l) for l in open(ledger_path) if l.strip()]


def rel(path, repo):
    return os.path.relpath(path, repo) if os.path.isabs(path) else path


def publish_pr(repo, info):
    """Offer to push the winning branch and open a draft PR whose body is the run report. Asks first."""
    r = subprocess.run(["git", "-C", repo, "remote", "get-url", "origin"], capture_output=True, text=True)
    if r.returncode:
        print("  no origin remote; report stays local: " + info["report"])
        return
    body = open(info["report"]).read()
    print("  --- PR body preview (first lines) ---")
    print("\n".join("  " + ln for ln in body.splitlines()[:18]))
    print(f"  ... full body: {info['report']}")
    print(f"  This publishes branch {info['branch']} and the contract to {r.stdout.strip()}.")
    if input("  push and open a DRAFT PR? [y/N] ").strip().lower() != "y":
        print("  skipped; /pr to do it later")
        return
    p = subprocess.run(["git", "-C", repo, "push", "origin", info["branch"]], capture_output=True, text=True)
    if p.returncode:
        print("  push failed: " + tr(p.stdout + p.stderr, 400))
        return
    g = subprocess.run(["gh", "pr", "create", "--draft", "--base", "main", "--head", info["branch"],
                        "--title", tr(info["task"], 70), "--body-file", info["report"]],
                       cwd=repo, capture_output=True, text=True)
    print("  " + (g.stdout.strip() or "gh failed: " + tr(g.stdout + g.stderr, 400)))
    if not g.returncode:
        state_pr_done.add(info["report"])


state_pr_done = set()


def build_orchestrator_command(b, repo, config, pid, ledger, review=True,
                               vplan=False, plain_spec=False):
    b = {**b, "src": rel(b["src"], repo), "tests": rel(b["tests"], repo)}
    # not -I: isolated mode also drops the script's own directory from sys.path, and
    # orch2.py imports its siblings (mirror, forum, vplan), so /go would never start.
    cmd = [sys.executable, "-E", "-s", ORCH, "--project", pid, "--task", b["task"], "--src", b["src"],
           "--tests", b["tests"], "--ledger", ledger, "--config", config,
           "--decisions", b["decisions"], "--context", ",".join(b["context"]), "--repo", repo]
    if review:
        cmd.append("--review-contract")
    if vplan:
        cmd.append("--vplan")
    if vplan and plain_spec:
        cmd.append("--plain-spec")
    return cmd


def run_brief(b, repo, config, state, review=True, vplan=False, plain_spec=False):
    pid = register(repo)
    ledger = os.path.join(HERE, f"ledger-chat-{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
    state["run_dir"] = os.path.expanduser(
        f"~/cram-runs/{pid}/{os.path.basename(ledger).replace('.jsonl', '')}"
    )
    cmd = build_orchestrator_command(
        b, repo, config, pid, ledger, review=review,
        vplan=vplan, plain_spec=plain_spec,
    )
    with open(ledger + ".stdout", "w") as out:
        proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT)
        try:
            stream(ledger, proc)
        except KeyboardInterrupt:
            proc.terminate()
            print("  interrupted; orchestrator told to stop (it kills its sessions)")
            proc.wait()
        except BaseException:
            # do not leave an orphaned orchestrator running when streaming dies
            proc.terminate()
            proc.wait()
            raise
    state["last"] = ledger
    ev = read_events(ledger)
    done = next((e for e in reversed(ev) if e["event"] == "done"), {})
    ab = next((e for e in reversed(ev) if e["event"] == "aborted"), None)
    dl = next((e for e in reversed(ev) if e["event"] == "delivered"), None)
    u = next((e for e in reversed(ev) if e["event"] == "usage"), None)
    if u:
        usd = sum(v.get("est_cost_usd", 0) for v in u["sessions"].values())
        print(f"  oracle cost ~${usd:.2f} (cheap-worker tokens not measured)  ledger={ledger}")
    note = f"[orchestrator] run finished: {done.get('state', 'UNKNOWN')} in {done.get('seconds', '?')}s."
    if ab:
        note += f" Aborted: {ab.get('why')}."
    if not done and not ab:
        # the orchestrator died before writing a result: say why instead of "UNKNOWN"
        tail = ""
        try:
            tail = open(ledger + ".stdout").read()[-700:].strip()
        except OSError:
            pass
        print(f"  orchestrator exited without a result (code {proc.returncode}): {tr(tail, 700)}")
        note += f" It exited without a result (code {proc.returncode}): {tr(tail, 500)}"
    if dl:
        note += f" Delivered diff {dl.get('diff')} on branch {dl.get('branch')} ({dl.get('summary')})."
    rp = next((e for e in reversed(ev) if e["event"] == "report"), None)
    if dl and dl.get("branch") and rp:
        state["pr"] = {"branch": dl["branch"], "report": rp["file"], "task": b["task"]}
        note += f" Report: {rp['file']}."
    note += f" Ledger: {ledger}. Mention this to the user if relevant; do not re-emit the brief unless it changes."
    state["note"] = note
    if state.get("pr") and done.get("state") == "PASS":
        publish_pr(repo, state["pr"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo", default=None)
    ap.add_argument("--config", default=os.path.join(HERE, "config.json"))
    a = ap.parse_args()
    a.config = os.path.abspath(a.config)
    repo = os.path.abspath(os.path.expanduser(a.repo)) if a.repo else None
    state = {"last": None, "note": None, "brief": None, "pr": None, "run_dir": None}
    ctx = set()
    planner = Planner(repo) if repo else None
    print("orch planning chat. Describe a goal, point at docs with @path. /help for commands.")
    while True:
        try:
            line = input(f"[{os.path.basename(repo) if repo else 'no repo'}|{planner.model if planner else '-'}]> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if not line:
            continue
        cmd = line.split(None, 1)[0] if line.startswith("/") else ""
        arg = line[len(cmd):].strip()
        try:
            if cmd in ("/quit", "/exit"):
                return
            if cmd == "/help":
                print(__doc__)
                continue
            if cmd == "/repo":
                p = os.path.abspath(os.path.expanduser(arg))
                if os.path.isdir(os.path.join(p, ".git")):
                    repo, planner, ctx = p, Planner(p), set()
                    state.update(brief=None, note=None)
                else:
                    print("  not a git repo")
                continue
            if cmd == "/pool":
                print("  " + json.dumps(json.load(open(a.config)).get("pool")))
                continue
            if cmd == "/last":
                print("  " + (state["last"] or "no run yet"))
                continue
            if cmd == "/say":
                if not state.get("run_dir"):
                    print("  no active run")
                    continue
                if not arg:
                    print("  usage: /say <text>")
                    continue
                os.makedirs(state["run_dir"], exist_ok=True)
                with open(os.path.join(state["run_dir"], "inbox.md"), "a", encoding="utf-8") as handle:
                    handle.write("---\n" + arg.strip() + "\n")
                print("  reply added to inbox")
                continue
            if planner is None:
                print("  set a repo first: /repo PATH")
                continue
            if cmd == "/model":
                print(f"  planner={planner.model}  cost sonnet ${planner.cost['sonnet']:.2f} opus ${planner.cost['opus']:.2f} (subscription-equivalent)")
                continue
            if cmd == "/sonnet":
                planner.model = "sonnet"
                print("  planner: sonnet")
                continue
            if cmd == "/new":
                planner, ctx = Planner(repo), set()
                state.update(brief=None, note=None)
                print("  conversation reset")
                continue
            if cmd == "/status":
                print(f"  planner={planner.model} session={planner.sid}\n  context: {sorted(ctx) or '-'}\n  last run: {state['last'] or '-'}")
                if state["brief"]:
                    show_brief(state["brief"])
                else:
                    print("  no brief yet")
                continue
            if cmd == "/brief":
                show_brief(state["brief"]) if state["brief"] else print("  no brief yet; keep talking to the planner")
                continue
            if cmd == "/go":
                b = state["brief"]
                if not b:
                    print("  no brief yet; keep talking to the planner")
                    continue
                show_brief(b)
                state["pr"] = None
                go_args = arg.lower().split()
                vplan = "vplan" in go_args
                plain_spec = vplan and "plain" in go_args
                run_brief({**b, "context": sorted(set(b["context"]) | ctx)}, repo, a.config, state,
                          review="noreview" not in go_args,
                          vplan=vplan, plain_spec=plain_spec)
                continue
            if cmd == "/pr":
                if state.get("pr"):
                    publish_pr(repo, state["pr"])
                else:
                    print("  no finished run with a branch to publish")
                continue
            msg = line
            if cmd == "/opus":
                planner.model = "opus"
                print("  planner: opus (harder help). /sonnet to go back.")
                if not arg:
                    continue
                msg = arg
            elif HARDER.search(line) and planner.model != "opus":
                planner.model = "opus"
                print("  switching planner to opus for this one. /sonnet to go back.")
            elif cmd:
                print("  unknown command, /help")
                continue
            msg = expand_refs(msg, repo, ctx, planner)
            if ctx:
                msg += "\n\n[context files the user pointed at: " + ", ".join(sorted(ctx)) + "]"
            if state["note"]:
                msg = state["note"] + "\n\n" + msg
                state["note"] = None
            reply, c = planner.ask(msg)
            text, b, err = split_brief(reply)
            print(text)
            if err:
                print("  !", err)
            if b:
                state["brief"] = b
                print("  -- brief ready (/brief to view, /go to run, or keep talking to change it) --")
            print(f"  [{planner.model} ${c:.3f}]")
        except KeyboardInterrupt:
            print("  (cancelled)")
        except Exception as e:
            print(f"  error: {type(e).__name__}: {tr(str(e), 400)}")


if __name__ == "__main__":
    main()
