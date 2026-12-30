# delegAItor on OpenCode

OpenCode can be both the **front end** (one place to talk to the orchestrator and watch workers) and the
**worker pool** (sessions on cheap or free models, each in its own git worktree). The deterministic loop
does not change: `orch2.py` still decides, the hidden contract still grades.

Two pieces make that work:

- `orch/ocao.py` — an `ao`-compatible CLI adapter over the OpenCode HTTP API. Set `AO_BIN` to it and
  `orch2.py` / `chat.py` need no changes.
- `ocao forum` — mirrors the orchestrator's forum thread into every worker session as synthetic context,
  so each session can be opened as a tab and read like a conversation.

## Quick start

```sh
export AO_BIN="$PWD/orch/ocao.py"
export AO_DATA_DIR="$HOME/.delegaitor-data"     # worktrees + adapter state

# register the target repo once (chat.py also does this automatically)
python3 orch/ocao.py project add --path /abs/path/repo --id chat-myrepo --name chat-myrepo

# orchestrate exactly as before, but with OpenCode sessions as workers
python3 orch/chat.py --repo /abs/path/repo --config orch/config-opencode.json
```

While a run is in progress, mirror peer posts into the worker sessions (second terminal):

```sh
python3 orch/ocao.py forum --project chat-myrepo \
  --run-dir ~/cram-runs/chat-myrepo/<run-id> --follow
```

Then open the OpenCode app: every worker is a session titled `worker-*`, in its own worktree, with the
peer forum already in its context. The compact live view is still the loopback board
(`<run-dir>/thread.html`, or the URL logged as `board_server`).

## `/delegate` inside OpenCode (plugin)

The repo ships a local OpenCode plugin in the delegAItor checkout at
`.opencode/plugins/delegaitor/` (a hidden directory; use
`/abs/path/delegAItor/.opencode/plugins/delegaitor` from elsewhere):

- **Server part** (`src/index.ts`): RPC methods `delegaitor.{start,status,review,stop,list}`. It validates
  the repo, registers the project with the adapter, spawns `orch2.py`, writes `run.json`, and reads the
  ledger, thread and OpenCode session state.
- **TUI part** (`src/tui.tsx`): the `/delegate` command, the contract-review dialogs, and a session panel
  with run state, cost, workers and recent forum posts.

OpenCode auto-loads it when it opens this repo. To use it from other projects, load it globally:

```jsonc
{
  "plugins": [
    {
      "package": "/abs/path/delegAItor/.opencode/plugins/delegaitor",
      "options": { "home": "/abs/path/delegAItor" }
    }
  ]
}
```

The directory is also the npm package `opencode-delegaitor`, so you can install it without copying the
checkout:

```sh
# from the git repo (no publish needed)
opencode plugin add 'github:jakmatura/delegAItor#main::path:.opencode/plugins/delegaitor'
# after `npm publish` in .opencode/plugins/delegaitor
opencode plugin add opencode-delegaitor
```

For either package install, point it at the checkout with `options.home` (object form above) or
`DELEGAITOR_HOME=/abs/path/delegAItor` in the environment that starts OpenCode.

Usage:

1. `/delegate [mode:] [task]` asks for the task, mode, repo (default: current location), source file
   and test file, then starts a run with the contract review pause. Modes: `standard` (default),
   `vplan`, `hypotheses`, `split [N]`. A colon-separated prefix skips the mode dialog:
   `/delegate vplan: add a parser` or `/delegate split 2: two modules`.
2. The panel opens. When validation finishes, a dialog shows the contract tests and the blind spots:
   **Approve** starts the workers, **Revise** takes a plain-words correction, **Abort** stops first.
3. Workers appear as OpenCode sessions. The palette has *delegAItor: open worker tabs*, *delegAItor: forum
   and status* and *delegAItor: stop the run*; `/delegate-forum` (alias `/forum`) reopens the panel and
   `/delegate-tabs` opens the workers.
4. The panel polls `status` every 2 seconds: state, cost, workers, forum posts, delivered branch and the
   report path.

Split mode starts without the review pause: each part would wait on its own `review.in`, and part-level
review is not implemented yet. The other modes keep the pause.

The plugin does not bypass the loop: it starts the same `orch2.py` with the same flags, and review
decisions are written to the same `review.in`. Runs survive an OpenCode reload because each run dir has a
`run.json`; `list` and `status` fall back to scanning `~/cram-runs`.

Verified in this repo with `node --test` (core), `tsc` against `@opencode/plugin@2.4.1` (all parts), and
a live private OpenCode server: `/delegate`-style `start` → `PASS`, and `start` → contract review →
`review approve` → `PASS`, both with a fake `ao` and real worktrees.

`orch/config-opencode.json` uses free tiers first and keeps a stronger model for the oracle. Replace
`github-copilot/claude-sonnet-5.5` in `oracle` with the strongest model you actually have. List what is
available at a location with:

```sh
opencode api get /api/model
```

## What a worker is

`ocao spawn` does four things:

1. `git worktree add -b ao/<local-id> $AO_DATA_DIR/worktrees/<project>/<local-id> origin/main`
2. `POST /api/session` with `location.directory` set to that worktree and `model` set from `POOL`
3. `POST /api/session/{id}/prompt` with the worker brief
4. writes `$AO_DATA_DIR/ocao/sessions/<local-id>.json` (local id → API session id, worktree, branch)

The local id is what `orch2.py` prints and what appears in its ledger and gate messages. The API id is an
implementation detail, so the orchestrator does not depend on OpenCode id formats.

Because each worker is a normal OpenCode session, you get for free: the TUI transcript, tool-call view,
permission dialogs, per-session model switching, and the session list. A human can also type into a
worker session directly; the orchestrator will not know, which is useful for rescue and dangerous
otherwise. Treat worker sessions as read-mostly while a run is live.

## Command mapping

| `ao` command | OpenCode API | Notes |
|---|---|---|
| `project ls` / `project add` | adapter state (`projects.json`) | `orch2` only needs the id to appear |
| `spawn --project --model --name --prompt` | `POST /api/worktree` (via git) + `POST /api/session` + `POST /api/session/{id}/prompt` | one worktree per session |
| `send --session --message` | `POST /api/session/{id}/prompt` | queued as the next turn |
| `session history` | `GET /api/session/{id}/message?order=asc` | grouped into `## Turn N` blocks, newest first |
| `session get` | `GET /api/session/active`, `.../permission`, `.../form` | maps to `working` / `idle` / `waiting_input` / `exited` |
| `session interrupt` | `POST /api/session/{id}/interrupt` | same as rejecting a blocked read |
| `session kill` | `DELETE /api/session/{id}` | worktree is kept unless `OCAO_REMOVE_WORKTREES=1` |
| `usage --json` | `GET /api/session/{id}` (cost, tokens) | `orch2` prefers this over `ao.db` |

`session get` reporting `waiting_input` when a permission or form request is pending is what lets the
existing `wait_turn` logic interrupt the request and nudge the worker, exactly as it does for copilot.

## The forum

Two views, one source of truth:

- **Files:** `thread.jsonl` / `thread.log` / `thread.html` in the run dir, plus `THREAD.md` and
  `OUTBOX.md` in each worktree. Unchanged from the hypotheses mode.
- **Sessions:** `ocao forum` posts each new non-Bot thread post into every worker session as a
  **synthetic** message (`POST /api/session/{id}/synthetic`). Synthetic messages are context only: they
  do not wake the agent or start a turn, so they cannot race the gate. Dedup state lives in
  `$AO_DATA_DIR/ocao/forum.json`.

The result: the agents exchange ideas in the thread, and a human can open
any worker tab and see the same posts in context. Mod and Prof stay orchestrator-side (cheap judge and
oracle), so the "expensive model only judges" property is preserved.

A TUI plugin can later replace the loopback HTML with a native panel reading `thread.jsonl`. Until then
the HTML board is the compact view and the sessions are the verbose one.

## Free and cheap workers

The `opencode` provider currently exposes free chat models (for example `opencode/deepseek-v4.1-flash-free`,
`opencode/tidepool-alpha-free`, `opencode/mimo-v2.6-flash-free`) and the configured subscription
providers expose `github-copilot/*` and `cline-pass/*`. Put them in `pool`, cheapest first; `orch2`'s
staggered race and hypotheses mode already spread work across them. The oracle should stay a strong
model: it writes the exam, and a weak exam makes every pass meaningless.

## Permissions and safety

- Workers run with the project's OpenCode permissions. Prefer rules that allow edits and test runs inside
  the worktree and deny paths outside it; the orchestrator's `wait_turn` will reject anything that asks.
- The adapter never approves a permission request on the agent's behalf.
- `ocao` keeps worktrees after a kill so a human can inspect a failed attempt; clean them with
  `git -C <repo> worktree list` and the OpenCode worktree UI/API.
- OpenCode's HTTP API is marked experimental and requires the background service. `ocao` shells out to
  `opencode api`, which handles discovery and authentication, so no token or port is stored here.

## Limits

- One OpenCode server; sessions are not isolated processes. A crash of the service stops all workers.
- Token/cost numbers come from session info and are only as fresh as the last turn.
- No cross-machine fan-out yet. `POST /api/session` + `parentID` allows subagent sessions that report to
  a parent; that is a different topology (one parent, many children) and is not what the race needs.
- The gate, contract, blind spots and review flow are unchanged, which is the point: swapping the
  substrate must not weaken the exam.

## Tests

`orch/test_ocao.py` drives the adapter against `orch/fake_opencode.py` (an offline `opencode api`), and
`orch/test_orch_core.py` checks the usage fallback. No network or model calls are needed:

```sh
python3 -m pytest orch/test_ocao.py orch/test_orch_core.py -q
```
