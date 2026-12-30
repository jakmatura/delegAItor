# opencode-delegaitor

`/delegate` for OpenCode. Cheap workers race on a hidden pytest contract; you read the contract
before they start; the forum is a live session panel.

This is the OpenCode client for the [delegAItor](https://github.com/jakmatura/delegAItor)
orchestrator. It does not replace the loop: it starts the same `orch/orch2.py` with the same flags,
and writes your review decisions to the same `review.in`.

## Install

```sh
opencode plugin add opencode-delegaitor
```

Then point the plugin at a delegAItor checkout (the repo that contains `orch/orch2.py`):

```jsonc
{
  "plugins": [
    {
      "package": "opencode-delegaitor",
      "options": { "home": "/abs/path/delegAItor" }
    }
  ]
}
```

or set `DELEGAITOR_HOME=/abs/path/delegAItor` in the environment that starts OpenCode.

You do not need this install when working inside the delegAItor repo itself: OpenCode auto-loads
`.opencode/plugins/delegaitor/`.

Reload the app after installing (`/reload` or reopen).

## Use

```
/delegate
/delegate vplan: add a parser with edge-case tests
/delegate hypotheses: rewrite the interval merging
/delegate split 2: two independent modules
```

`/delegate` with no arguments asks for the task, mode, repository, source file and test file.
A mode prefix and a colon let you skip the mode question; the rest is the task.

| Mode | What it does |
|---|---|
| `standard` | one source file + one test file; the hidden contract decides |
| `vplan` | visible request → subsystems → units → reference stages |
| `hypotheses` | parallel approaches, a cheap judge, and the live forum |
| `split [N]` | N independent parts merged with an integration contract (review pause skipped) |

After the oracle writes and validates the contract, a dialog shows every hidden test and the blind
spots:

- **Approve** starts the cheap workers.
- **Revise** takes a plain-words correction and rewrites the contract.
- **Abort** stops before any worker spends tokens.

While the run is live:

- The session panel shows state, round, cost, workers, forum posts, delivered branch and report path.
- `/delegate-forum` (alias `/forum`) opens it again.
- `/delegate-tabs`, or the palette entry **delegAItor: open worker tabs**, opens every worker session.
- Palette: **delegAItor: stop the run** (writes abort while a review is pending, else signals the run).

## Options

| key | default | meaning |
|---|---|---|
| `home` | current location, then `DELEGAITOR_HOME`, then this package's checkout | delegAItor checkout with `orch/orch2.py` |
| `runRoot` | `~/cram-runs` | where run dirs and reports are written |
| `aoBin` | `DELEGAITOR_AO_BIN`, `<home>/orch/ocao.py`, else `ao` | agent CLI used by the orchestrator |
| `aoData` | `AO_DATA_DIR`, else `<home>/data` | adapter data dir (worktrees, session state) |
| `python` | `DELEGAITOR_PYTHON`, else `python3` | interpreter for `orch2.py` |

## Requirements

- a delegAItor checkout (this plugin drives it, it is not a copy of the orchestrator)
- the target repo has a clean `origin/main` (the orchestrator diffs against it)
- `python3` and `pytest` in the target repo
- either the OpenCode adapter (`orch/ocao.py`, used by default) or a working `ao` CLI
- for real runs: the models in `orch/config-opencode.json` must exist in your OpenCode providers

Split mode skips the contract-review pause because each part would need its own `review.in`; a
part-level review flow is not implemented yet.

## How it works

- The server part registers the RPC `delegaitor.{start,status,review,stop,list}`. `start` validates
  the repo, registers the project with the adapter, creates a run dir with `run.json`, and spawns
  `orch2.py`. `status` merges the ledger, `thread.jsonl` and adapter session state; `review` writes
  `review.in`.
- The TUI part registers `/delegate`, the review dialogs and a `session.panel` contribution. It polls
  `status` every two seconds.
- Runs survive an OpenCode reload: `list` and `status` fall back to scanning `runRoot`.

## Development

```sh
npm install
npm test          # node --test test/core.test.mjs
npm run typecheck # tsc against @opencode/plugin
npm run pack:check
```

The server part is type-checked with `@opencode/plugin` 2.4.1 and was exercised in a live OpenCode
server with a fake `ao`: start → PASS, and start → pending contract review → approve → PASS.
