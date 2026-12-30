# delegAItor

Cheap models write the code. An expensive model writes the exam and grades it. You can read the exam before anyone sits it.

delegAItor is a deterministic orchestrator around the [`ao`](#requirements) agent CLI. It pools token sources (Cline `cline-pass`, GitHub Copilot `mai-code-2-flash`) and spends Opus tokens only on judging.

## The idea: blind grading with a reference-checked contract

1. **Oracle (Opus)** reads the repo and your task, then writes a spec, a hidden test **contract** and a **reference solution**.
2. **Validation** before anything is built: the reference passes the contract, and the contract *fails* on the untouched repo. The oracle also lists what the contract does **not** check.
3. **You review** the contract in chat, correct it in plain words, then approve.
4. **Cheap workers** get only the spec. They never see the contract. A gate runs the hidden tests against their diff and returns only failure names.
5. Failures escalate: fix rounds, a second worker on the other harness, an advisor note, peer review, then a final oracle verdict.
6. **After the run**, the contract, spec, blind spots and verdict become a draft PR description (only after you say yes).

A worker that cannot see the tests cannot overfit to them, so a pass is real evidence. A contract you cannot read would be a risk, hence step 3.

![delegAItor architecture](docs/diagram/architecture.png)

Source: `docs/diagram/architecture.tex` (TikZ; rebuild with `pdflatex`, vector copies as PDF and SVG).

## How many agents per task

At most `max_workers` (default 3) workers race on one task, each a different harness and model from the pool, plus the oracle:

| Role | Count | Notes |
|---|---|---|
| Oracle (Opus) | 1 | one persistent session: spec, revisions, escalation advice, final verdict |
| Workers | 1 to `max_workers` | the oracle rates the task `easy` / `medium` / `hard` and 1 / 2 / 3 workers start. If nobody passes within `stagger_seconds` (90) the next pool model is added, up to the cap. First worker to pass the hidden gate wins, the others are killed |
| Peer reviewer | 0 or 1 | only after a winner exists, when the diff is large or took more than one round |

Pool order (cheapest first, in `orch/config.json`): `mai-code-2-flash`, `cline-pass/glm-5.3-flash`, `cline-pass/deepseek-v4.1-flash-1017`, `cline-pass/muse-spark-1.3-contributor`, `claude-haiku-5.5`, `gpt-6-luna`. `cline-pass/mimo-v2.6-flash` is left out: it returned nothing on two probes. Workers never see each other's reasoning. Each ends its reply with a one-line `REPORT:` (what it tried, what it doubts); after a failed round the orchestrator passes those lines, and only those, to the other failed workers and to any worker added later, together with the gate's failure names. Everything exchanged is logged as `exchange` events; set `"exchange": false` in the config to switch it off for an A/B. Every `verify` event records seconds-to-result per model, which is the data for choosing who starts first.

## Use

```
python3 orch/chat.py --repo /abs/path/to/git/repo --config orch/config-clinefirst.json
```

A planner (Sonnet; `/opus` for harder help) reads the repo and any `@path` documents, asks about unclear points and writes a brief. `/go` runs it with contract review. `/pr` publishes the last winning branch as a draft PR. See `python3 orch/chat.py` docstring or `/help`.

`orch/orch2.py` can be run directly (`--help`); `--review-contract` adds the pause, `--repo` enables the baseline check.

## Step by step: use it on your own project (beginner version)

Assume your project lives in `/path/to/myproject`. Do these in order. Nothing here changes your code until you approve a run.

**Step 0. Check your project is ready.** Open a terminal and run:
```
cd /path/to/myproject
git remote -v          # must show a line starting with "origin"
git fetch origin
git branch -a          # must list "remotes/origin/main"
```
- No `origin`? Add one: `git remote add origin <url-of-your-repo>` then `git fetch origin`.
- Your main branch is called `master`? delegAItor needs the name `main`: `git branch -m master main`, push it, and make sure `origin/main` exists.
- No tests yet? Fine, the run adds them, but `python3 -m pytest` must work in the project.
- Commit or stash your own changes first so the project is clean.

**Step 1. Tell delegAItor where the `ao` tool lives** (any folder, once per terminal window):
```
export AO_BIN=/path/to/ao
export AO_DATA_DIR=/path/to/ao/data
```

**Step 2. Start the chat** (any folder, you do not need to `cd` into the project):
```
python3 /path/to/delegAItor/orch/chat.py --repo /path/to/myproject
```

**Step 3. Describe what you want** in plain words. Good first tasks fit in ONE python file plus ONE test file (a parser, a validator, a helper function). The planner reads your code, asks at most two questions, then writes a brief. Check it with `/brief`.

**Step 4. Run it:** type `/go`. After a minute or two you see the hidden tests (the contract) the workers will be graded on, plus a list of what they do NOT check.
- Looks right: type `/approve`.
- Something is missing or wrong: just write the correction in plain words. The advisor rewrites the tests.
- Not what you wanted: `/abort`.

**Step 5. Wait.** Cheap workers race, the first to pass wins. Ctrl-C stops everything.

**Step 6. Take the result.** The winning code is on a branch in the run's worktree. Type `/pr` to push it and open a draft pull request (it asks `y/N` first, and needs `gh` logged in). Or look at the branch yourself. Spec, contract and report are saved in `~/cram-runs/<project>/<run>/`.

**If it fails right away:** it is almost always `origin/main` missing (Step 0), `ao` not found (Step 1), or a task that touches more than one source file. The `--doctor` pre-flight lives on `orch/orch2.py` and does not check `origin/main`.

## Requirements

- the `ao` CLI/daemon (set `AO_BIN`, or put it in `bin/ao`; `AO_DATA_DIR` for its data) with harnesses for Cline, Copilot and claude-code
- *or* skip `ao` entirely and use OpenCode as the worker pool and front end: `AO_BIN=orch/ocao.py` (see [docs/OPENCODE.md](docs/OPENCODE.md))
- `claude` CLI for the planner, python3 and pytest, git, optionally `gh`
- the target repo needs an `origin/main` remote (diffs are taken against it)
- telemetry is off for the planner (`DISABLE_TELEMETRY=1`)

## Limits

One python source file plus one pytest file per run. Cheap-worker token use is not measured, only the oracle's. Pass rates in `docs/WRITEUP.md` are small samples (N=5). The hidden contract is only as good as the oracle's reading of the task; the review step and the blind-spot list exist for that reason.

## Docs

- `docs/WRITEUP.md`: design, measurements, failure modes found, phases 0 to 3, contract review
- `docs/OPENCODE.md`: using OpenCode sessions as workers, the `/delegate` plugin, the forum panel and the live board
- `docs/example-run/`: a real spec, contract, blind-spot list and PR report from a test run

## Tests

```sh
python3 -m pytest orch -q
```

- `orch/test_e2e.py` runs the whole loop as a subprocess against a **mock project** (`orch/mock_project.py`: a
  real git repo with a real `origin/main`) and a scripted **fake `ao`** (`orch/fake_ao.py`). It covers the
  happy path, fix rounds, contract retries, the baseline check, review/revise, vplan, hypotheses mode with
  the live board, split mode and the failure/abort paths. No models, network or `ao` daemon needed.
- `orch/test_ocao.py` drives the OpenCode adapter against `orch/fake_opencode.py`.
- `orch/test_plugin.py` runs the `/delegate` plugin's core tests with Node (`node --test`); the TS/TSX
  parts are type-checked against `@opencode/plugin` and exercised in a live OpenCode server.
- `orch/test_orch_core.py` covers the pieces the e2e run cannot reach cheaply: chat→orch2 command
  construction, contract file naming, gate rules, oracle serialisation and stale-answer handling.
- `orch/test_*.py` (forum, board, vplan, mirror, hypotheses) are pure-logic unit tests.

Runtime is about 2–3 minutes, almost all of it real subprocesses and pytest runs inside temporary worktrees.

## Start from OpenCode (`/delegate`)

The local plugin in `.opencode/plugins/delegaitor/` is also the package `opencode-delegaitor`. This is a
**hidden directory in the delegAItor checkout** (`/path/to/delegAItor/.opencode/plugins/delegaitor`), not
in the target project and not in `~/.config/opencode`. OpenCode auto-loads it when it opens the
delegAItor repo. It adds `/delegate`, the contract-review dialogs and a session panel with the run
state, workers and forum.

**Install it for other repos.** Easiest is to point OpenCode at this checkout (no npm publish needed), in
`~/.config/opencode/opencode.jsonc`:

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

Alternatives:

- from the git repo: `opencode plugin add 'github:jakmatura/delegAItor#main::path:.opencode/plugins/delegaitor'`
  and set `DELEGAITOR_HOME=/abs/path/delegAItor` before starting OpenCode;
- after publishing:
  `cd /path/to/delegAItor/.opencode/plugins/delegaitor && npm publish`, then
  `opencode plugin add opencode-delegaitor` and add the `options.home` object above.

Reload the app (`/reload` or reopen), then:

```
/delegate
/delegate vplan: add a parser with edge-case tests
/delegate hypotheses: rewrite the interval merging
/delegate split 2: two independent modules
```

With no arguments it asks for the task, mode, repository, source file and test file. A mode prefix
(`standard`, `vplan`, `hypotheses`, `split [N]`) plus a colon skips the mode question.

1. The oracle writes the spec, the hidden pytest contract and a reference solution; the contract is
   validated before anything is built.
2. A dialog shows every contract test and what it does **not** check. Choose **Approve** to start the
   cheap workers, **Revise** to correct the contract in plain words, or **Abort** to spend nothing.
3. The session panel shows state, round, cost, workers, forum posts, delivered branch and report path.
   `/delegate-forum` (or `/forum`) reopens it; `/delegate-tabs` opens every worker session as a tab;
   the palette has *delegAItor: stop the run*.
4. Review decisions and diffs are the same files the CLI uses (`review.in`, `report.md`), so a run can be
   started in OpenCode and inspected with the commands above.

Split mode skips the review pause (per-part reviews would need part-level `review.in`; not implemented).
The panel is a TUI session panel; there is no GUI/artifact view. Requirements and options are in
[`.opencode/plugins/delegaitor/README.md`](.opencode/plugins/delegaitor/README.md) and
[docs/OPENCODE.md](docs/OPENCODE.md).

## License

[MIT](LICENSE)
