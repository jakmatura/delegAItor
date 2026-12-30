# Hypotheses mode

Replaces the staggered race for tasks rated medium or hard. Idea: workers are cheap hypothesis testers, not racers.
Diversity comes from the orchestrator, collaboration from a judge, and a dull idea dies early.

Enable with `--hypotheses` or `"hypotheses": true` in `orch/config.json`. Easy tasks skip it (one worker, as before).

## Flow

1. **Plan.** The orchestrator draws N axes (structure styles: table-driven, precompute-and-cache, invariants-first, ...)
   with an RNG seeded from the run name, so a run is reproducible. The cheap judge (`judge`, default
   `copilot/mai-code-2-flash`) turns each axis into a concrete approach for the spec. Judge failure falls back to the raw axes.
2. **Probe.** N workers start at once, each with its own approach. Before touching a file each replies with one line:
   `PROBE: <confidence> | <plan, main risk, first test>`.
3. **Judge.** The cheap judge reads all probes and answers per worker: `KEEP`, `DIVERGE: <instruction>` (plans overlap),
   or `KILL: <reason>` (cannot meet the spec, or an exact duplicate). At least one worker always survives.
4. **Dispute.** A worker told to diverge answers `ACK` or `REBUT: <reason>`. A rebuttal goes to the Opus oracle,
   which rules `KEEP`, `DIVERGE` or `KILL`. This is the only oracle spend the mode adds.
5. **Forum (mid-run).** Each worker gets an alias and persona (`orch/forum.py`: Ada, Bram, Cleo, ...). Workers write
   only `OUTBOX.md` (posts split by `---`, `re:<id>` first line replies) and read the read-only `THREAD.md`. Every
   `board_seconds` (60) the orchestrator syncs outboxes into `<run-dir>/thread.jsonl`, `thread.log` and an
   auto-refreshing `thread.html`, posts measured facts as **Bot** (contract pass count, commits), and republishes
   `THREAD.md`. **Mod** (cheap judge) answers `@Mod`, `CHALLENGE` posts and quiet workers, adding `ESCALATE` when out
   of depth. **Prof** (Opus) stays silent unless `@Prof`, a Mod `ESCALATE`, or a worker stuck at zero while a peer
   progresses; budget 3 posts per run. Watch live: `tail -f <run-dir>/thread.log` or open `thread.html`.
   All files are untracked and excluded, so the gate ignores them. 
   **Mirror:** `--mirror github:owner/repo` (private repos only, checked via `gh`) or
   `--mirror forgejo:http://host/owner/repo` (token in `FORGEJO_TOKEN`) opens ONE issue per run, comments every post
   one-way, and closes it with the run. The orchestrator is the only writer; inbound comments are never read.
   Local Forgejo: `brew install forgejo`, then `forgejo web --work-path ... --config ...`.
6. **Implement, then checkpoint.** After `probe_seconds` of implementation the orchestrator counts passing hidden-contract
   tests in every worktree (counts only, never names). Workers with zero progress while a peer has some are killed.
7. **Gate and rounds** are unchanged: first to pass the hidden contract wins; failed rounds share one-line REPORTs,
   now labelled with each peer's approach.

## Config

| key | default | meaning |
|---|---|---|
| `hypotheses` | false | turn the mode on |
| `hyp_workers` | 3 | approaches started at once (capped by `max_workers`) |
| `board_seconds` | 60 | board refresh period; 0 turns the board off |
| `probe_seconds` | 300 | implementation time before the checkpoint |
| `judge` | copilot, mai-code-2-flash | cheap judge; set it to the oracle to fall back to "Opus by default" |

## Ledger events

`hypotheses_mode`, `hypotheses`, `probe_verdict`, `dispute_ruling`, `board`, `challenge_ruling`, `checkpoint`, `checkpoint_kill`.

## Not built yet

- Splitting one task into sub-tasks (needs multi-file support in the gate).
- Pieces lifted between surviving workers.

## Why a pull board, not messages (measured 2026-11-23)

`ao send --steer` returns `CHAT_STEER_UNSUPPORTED` for both cline and copilot workers while they work. A plain
`ao send` during a turn is accepted but queued: it becomes a second turn after the first ends, which is too late
and would race the gate. So the board is a file the worker reads itself.

## Board

The local board is available while hypotheses run: a loopback-only HTTP view serves the live
thread and accepts replies from the user. Replies are written to the run inbox and the forum,
and pinned into every worker's `THREAD.md` for the next board tick.

## Ready-made orchestrators considered

- `OrchestratorInc/agent-orchestrator` is `ao`, already the substrate (spawn, send, worktrees). It has no
  cross-worker board or hidden-contract gate; those stay here.
- `google-research/paper-orchestra` is a fixed paper-writing pipeline (outline, literature, sections, refinement).
  Its decompose-then-refine shape is the only transferable idea; no code to reuse.
- Cline subagents would add a second harness model for decomposition; not needed while `ao` drives Cline already.

## Split mode (`--split N --repo <path>`)

For tasks that decompose. Costs one oracle spec+contract call per part (about $2 to $4 each), so use it when the parts
are big enough to matter.

1. The oracle reads the repo and decomposes the task into 1 to N parts: a shared `INTERFACES` text, per part a top-level
   `src`, `tests` and a self-contained `task`, and an `INTEGRATION` pytest file. Parts must not import each other.
   The reply is parsed strictly; a malformed reply is sent back for a fix (3 tries).
2. Every part runs as its own full task in parallel (own oracle session, own hidden contract, own run directory
   `<run-dir>/<part>/`, hypotheses mode and contract review as configured). Sessions are tracked per run, so one part
   finishing does not kill another's workers.
3. When all parts pass, the winning branches are merged on top of `origin/main` in a throwaway worktree
   (`ao/split-<timestamp>`), `test_integration.py` is added, and the whole suite runs.
4. A failure is diagnosed: the integration contract is also run against the oracle's own part references. If that fails,
   the contract is wrong; if it passes, the winners really do not fit together. Ledger event `integration`.

Not built: an integration worker that repairs a failed merge, and parts that depend on each other.

## V planning

Use `--vplan` to decompose the task in visible Request, Subsystems, Units and Reference stages.
The existing forum thread shows the V progress, and stage planning continues in the background.
`--plain-spec` omits the caveman-ultra prefix only from the final worker spec; Opus planning prompts
remain compressed.

Replies go to `<run-dir>/inbox.md`. Put `re:<stage>` on the first line to redo that stage and every later
stage (`request`, `subsystems`, `units`, or `reference`); otherwise the reply is advice for the next stage.
In `orch/chat.py`, `/say <text>` appends the reply to the active run's inbox. Add `re:<stage>` at the start
of `/say` text to target it. Worker `OUTBOX.md` files are never read as planning replies.

Untested live (only pure logic and a real git merge are covered by `orch/test_hypo.py`): the whole of hypotheses mode,
the board, and split mode have not yet run against real models.

### Reaching the board over ssh

The board binds to `127.0.0.1` only (default port 8765, `--board-port N`; a busy port falls back to any free one, and the ledger's `board_server` event prints the exact `ssh -L` line). On your own machine:

    ssh -N -L 8765:127.0.0.1:8765 user@compute-host

then open http://localhost:8765/ and reply from the page. Keep the tunnel as the only way in: do not bind the server to a public interface.
