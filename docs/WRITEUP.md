# Spike: multi-source agent orchestration (ao + cline-pass + Copilot MAI Code)

Telemetry stayed off throughout. All code is in `orch/` (`orch.py` v1, `orch2.py` v2), ledgers in `orch/ledger-*.jsonl`.

## 1. What was built

`orch2.py`: a deterministic loop around the `ao` CLI. No model sits in the control path.

1. Persistent oracle (Claude Opus, one `ao` session reused via `ao send`) writes the spec.
2. Two workers in parallel on different harnesses: cline `cline-pass/deepseek-v4.1-flash` and copilot `mai-code-2-flash`.
3. Up to 3 verify rounds. The gate = worker's own tests + hidden contract tests held by the orchestrator + clean tree + commits + tests file extended. Workers see only failure output.
4. Escalation: oracle advice, and an in-place harness/model swap (`ao session switch`).
5. Winner picked, losers killed. A cline peer reviewer messages the winner directly via `ao send`.
6. Post-peer gate, then final oracle VERDICT SHIP/FIX.

## 2. Numbers

| Run | Setup | Result | Time |
|---|---|---|---|
| Calc task, Opus orchestrator | Opus drives cheap workers | 27 tests, ~186k Opus tokens | ~10 min |
| Calc task, cheap orch + Opus oracle | cheap model drives, Opus on demand | 23 tests, ~72k tokens | ~23 min |
| Calc task, deterministic loop v1 (`ledger-d`) | no model in control, 2 oracle calls | PASS | 471 s |
| Intervals, v2 two workers (`ledger-f`) | parallel workers, persistent oracle | PASS, 2 rounds | 357 s |
| Intervals, fault injection (`ledger-h`, run 6) | override contradicting contract, escalate-after 1 | FAILED after peer review (worker regressed `subtract`) | 581 s |
| Intervals, clean (`ledger-l`, run 10) | task names `subtract` | PASS, 1 round, 2 oracle asks | 323 s |

Not measured: tokens per run for v2 (ledger records events and time, not tokens). Do not quote v2 token numbers.
Copilot single call, plain `-p`: 19.4k input tokens, 0.09 AI credits for a one-word reply (system prompt dominates).

Takeaways:
- Orchestrator-on-top-of-cheap-workers is reliable but expensive in big-model tokens. A deterministic loop with an Opus oracle used only for spec and escalation cuts big-model use to about two calls per task.
- Run 10 shows that when spec and contract agree, both cheap workers pass in round 1 (about 30 to 60 s each). The cost is then dominated by the oracle spec (about 50 s) and peer review (about 2.5 min).
- Peer review was the slowest step and found nothing that changed the outcome in run 10. Candidate to make optional.

## 3. Failure modes found

| # | Failure | Cause | Status |
|---|---|---|---|
| 1 | `MESSAGE_TOO_LONG` crashes (3 times) | `ao send` caps at 4096 chars; briefs, failure text, advice and peer reply exceeded it | Capped every message (1700/1700, relay 3500) |
| 2 | Model switch rejected | ao's cached model catalog stale: no `mai-code-2-flash` | Patched sqlite row locally; needs upstream refresh fix |
| 3 | copilot to cline switch rejected | cline catalog lacks `cline-pass/...` ids | Fallback to plain `ao send` |
| 4 | Copilot worker stuck `waiting_input` after finishing work | ao's injected worker prompt tells the agent to read a skill file outside the worktree; copilot trusted-dir guard raises an approval | Loop interrupts (rejects) and continues; never approve on the agent's behalf. Costs about 10 s per turn |
| 5 | Run FAILED for the wrong reason | Task text omitted `subtract` but the contract tested it | Fixed. Rule: derive task text and contract from one source |
| 6 | Post-peer regression | Worker edited code after peer message and broke `subtract` | Gate caught it (works as designed) |
| 7 | Copilot ACP `initialize` timeouts | `copilot` CLI itself hung (even `--version`) for a while, then recovered | 3x spawn retry added; root cause unknown, likely local network/auth/update check |
| 8 | Monitors silent | `cut` in the pipe buffered output | Use `grep --line-buffered` directly on the log |
| 9 | Fault-injection design flaw | Injected override contradicts a contract test on purpose; if it works, the run cannot reach SHIP | Run separately from the happy path |

## 4. Upstream candidates

- ao: refresh the model catalog from the harness (`session/new` returns the live list). Fixes #2.
- ao: allow `customModelEntry` ids such as `cline-pass/...` in the switch validator. Fixes #3.
- ao: make `maxMessageLen` (4096) visible in the error and docs, or chunk.
- ao worker prompt: skill path inside the worktree, or no outside read. Fixes #4 at the source.
- ao `clineacp` chat driver (branch `cline-acp-chat`, commit c3408e5).

## 5. Open items

- Failure path now ran end to end through SHIP (run d2, section 7).
- Not tested: more than two workers, MAI Code as orchestrator, cline as the first worker, circuit-breaker spawn-failure path.
- Peer reviewer's own `ao send` is unreliable; the orchestrator relays the reply (worked in d2).

## 6. Plan: from spike to working system

**Phase 0, stabilize (1 to 2 days).** Make the loop a tool, not a script run.
- Move `orch2.py` config to a file (pool, oracle, caps). Add a `max_message_len` helper that trims every outgoing message in one place.
- Record tokens per step in the ledger (from `ao session get` or harness usage) so cost per task is a number, not an estimate.
- Add a watchdog: per-turn timeout, circuit breaker after N consecutive spawn failures, abort cleanly with a report.
- Ship a `doctor` step: check `copilot --version`, `ao` daemon, catalog contains pool models, before dispatch.

**Phase 1, contract from spec (2 to 3 days).** The biggest reliability lever.
- Oracle writes the spec and the hidden contract tests together in one turn; orchestrator stores the contract outside the worktree. Removes failure #5.
- Task intake script: one command takes a task text and a repo, produces the project, runs the loop, prints the ledger.

**Phase 2, routing (3 to 5 days).**
- Start with one cheap worker by default; add the second only after a failed round (saves tokens when round 1 passes, as in run 10).
- Skill-driven routing: a small table (task type, harness, model) and escalation ladder: cheap, cheap on other harness, oracle advice, oracle takeover.
- Make peer review conditional (diff size or risk) given its cost.

**Phase 3, chat front end (3 to 5 days).**
- A CLI chat that accepts a goal, calls the loop as a tool and streams the ledger. Orchestrator brain = deterministic loop; the chat model only translates goals into task + contract. Keep Opus out of the control path.
- Decide: build on `ao` chat sessions, or a thin Python CLI calling `orch2` (recommend the thin CLI first).

**Phase 4, upstream and harden.** Land the catalog refresh, custom model ids and `clineacp` driver; delete local workarounds (sqlite patch, send caps).

**Success metrics.**
- Pass rate on 10 mixed tasks without human help.
- Median wall time and big-model calls per task (target 2).
- Cheap-token cost per task from the ledger.



## 7. Phases 0 to 2 built and measured

Built in `orch2.py`: config file, central message trim, spawn retry + circuit breaker, run watchdog (1800 s), `doctor` pre-flight, oracle-written spec + hidden contract (+ reference implementation), delivery of diff and branch, one-worker-first routing, conditional peer review, respawn when a model switch is refused, usage read after sessions close.

### Pass rate (6 mixed tasks, clean runs)

| Task | Result | Time | Notes |
|---|---|---|---|
| intervals (b1) | PASS | 291 s | copilot, round 1 |
| TTLCache (b2) | PASS | 297 s | copilot, round 1 |
| wrap bugfix (b3) | FAILED | 387 s | bad oracle contract (tab vs `split()`); all 3 worker sessions failed the same test |
| semver (b4) | PASS | 339 s | copilot, round 1 |
| calc (b5) | PASS | 574 s | copilot, round 1, peer review ran |
| wrap rerun (c3) | PASS | 149 s | after reference check |
| calc rerun (c5) | PASS | 263 s | peer review skipped (136 lines) |

5 of 5 on a valid contract; the one failure was the contract, which the reference check now guards. Small sample; no cline-first runs.

### Fault injection (d2, PASS 906 s, 3 rounds)
Injected override contradicts the contract. Round 1 copilot obeys and fails 2 contract tests. Oracle escalation correctly says the override contradicts its spec, not the worker's fault. `ao session switch` to cline refused (catalog), orchestrator killed and respawned cline with failure + advice. Cline failed round 2, passed round 3, peer review ran (3 rounds), post-peer gate passed, final verdict SHIP, diff and branch delivered.

### Cost
Oracle (Opus) per task: 4 to 6 calls, about 42k to 52k uncached input, 5k to 11k output, about $0.52 to $0.65 estimated. It is the main cost. Cheap workers (copilot, cline) report context size only, so their token cost is not measured; do not quote it.

### New failure modes found
| # | Failure | Fix |
|---|---|---|
| 10 | Hidden contract path leaked through pytest output; copilot tried to read it, trusted-dir guard blocked, turn aborted, no commit | Sanitize path in failure text; NUDGE after interrupt |
| 11 | Oracle contract self-contradiction or contradicting the task (b3) | Oracle also writes a reference; orchestrator runs contract against it, 2 retries |
| 12 | Usage undercounted: Opus usage rows land only after the session closes | Kill sessions first, then poll until row count is stable |
| 13 | Respawn left worker list inconsistent (KeyError) | Late-join only when every worker has a result |
| 14 | Late-join picked pool entries by count and added a duplicate cline worker (seen in d2, the extra worker was killed at the end) | Pick by harness not already present |
| 15 | Winner session left alive after PASS | Kill all sessions at end |
| 16 | Peer review costs 2.5 to 3 min and has not changed an outcome | Only when diff >= 150 lines or win took more than one round |

### Decisions and defaults
- First worker is copilot (`mai-code-2-flash`) because of the stated preference; cline joins after a failed round or on escalation. Not a measured routing result.
- Switch-then-fallback replaced by kill-and-respawn on the other harness; needs no ao change.
- Hidden contract is shown to the user as a condensed table, without waiting for approval.

### Next
1. Batch with cline as first worker on the same tasks to compare against copilot.
2. ~~Phase 3~~ done, see section 9.
3. Cost levers if oracle spend matters: skip the reference on small tasks, trim what the oracle reads, cheaper contract writer.
4. Upstream: catalog refresh, custom model ids in the switch validator, `clineacp` driver.

## 8. Cline-first batch (e1-e5)

Same five tasks as b1-b5, pool order flipped (`orch/config-clinefirst.json`, `batch/run3.sh`). All 5 PASS in round 1, no second worker added.

| task | copilot-first (b) | cline-first (e) |
|---|---|---|
| intervals | PASS 291 s | PASS 154 s |
| cache | PASS 297 s | PASS 124 s |
| wrap | FAILED (oracle contract bug, pre reference-check) | PASS 128 s |
| semver | PASS 339 s | PASS 180 s |
| calc | PASS 574 s | PASS 171 s |

Caveats: b-runs had peer review on (threshold was 60 lines then, now 150) and the pre-fix usage undercount, so wall time and cost are not like-for-like; b3 predates the reference check. Wall time gap is mostly peer review plus copilot turn latency. Worker tokens still unmeasured for both. N=5 per side, all round-1 passes: no evidence of a quality difference, only a speed one.

## 9. Phase 3: planning chat (`orch/chat.py`)

First version (goal translator, haiku) was a command runner, not a conversation; replaced.

Now: REPL on a persistent `claude -p --resume` session. Planner = Sonnet by default; `/opus [msg]` (or phrases like "harder help") switches the same session to Opus, `/sonnet` goes back. Planner is read-only (Read/Grep/Glob), reads the repo and anything pointed at with `@path` (any dir, via `--add-dir`), plays back its understanding, asks at most two material questions per turn, flags contradictions between docs and code, and ends with a JSON BRIEF {task, src, tests, decisions, context}. `/brief` shows it, `/go` runs `orch2.py` with `--decisions` and `--context` (new flags; oracle prompt gets the decisions as binding and the doc paths to read; verified the claude-code oracle can read absolute paths outside its worktree). Ledger streams as one line per event; run outcome is fed back to the planner on the next message. Other commands: `/status /model /new /repo /pool /last /help /quit`.

Test (calc parser, notes doc outside repo, cline-first): Sonnet read the doc + code and caught that the doc's "Python precedence" contradicts calc.py's strict left-to-right evaluation; two question rounds, then a brief; `/opus` sanity check found two real gaps (unary plus not in the notes, `inf` results). `/go`: PASS round 1, 893 s, 440-line diff, peer review ran (212 lines), oracle ~$1.39. Planner cost ~$0.34 total (Sonnet $0.06, Opus $0.28 for one short turn, subscription-equivalent).

Bugs found by the test: planner gave absolute `src`/`tests` and the "tests extended" gate compares repo-relative names, so a correct worker FAILED all 3 rounds (850 s, $1.24 wasted) - fixed by making the prompt ask for repo-relative paths and normalizing in `run_brief`. Same run exercised the reference-check retry for the first time on a real inconsistent contract: it caught it, retried in the same oracle session and verified.

Not tested: Ctrl-C mid-run, `/go` after a failed run then brief edit, URLs as context, repos without `origin/main` (orch2 requires it), more than one run per chat session.

## 10. Contract review and PR report (validated before, published after)

The hidden contract was hidden from the user too, so a wrong oracle reading of the task
would end in a green PASS for the wrong thing. Fixes, all in `orch2.py` and `chat.py`:

- **Validation before any worker starts:** the reference passes the contract, and the contract
  FAILS on the untouched `origin/main` (`--repo`, so it tests something new). The oracle also
  returns a `NOT CHECKED` list of blind spots.
- **Review pause (`--review-contract`, default in the chat):** the chat shows the condensed contract,
  the validation result and the blind spots, then waits. Plain-language corrections go to the
  oracle in the same session, which revises spec, contract and reference; validation reruns.
  `/approve` starts the workers, `/abort` stops. Cap of 3 revisions. Standalone `orch2.py` is
  unchanged unless the flag is passed (control file: `<run-dir>/review.in`).
- **Run folder outside the repo:** `~/cram-runs/<project>/<run>/` holds `spec.md`, `contract.py`,
  `reference.py`, `not_checked.md` and `report.md`. Outside the repo so workers cannot see it.
- **Report after the run:** `report.md` is a PR body (decisions, spec, blind spots, verdict, cost,
  contract in a collapsed block). `/pr` (offered automatically after a PASS) shows it, asks, then
  pushes the winning branch and opens a DRAFT PR. Contract tests go in the body only, never
  committed. Nothing is published without a `y`.

Test (tiny `slugify` task, cline first): contract of 12 tests validated, a revision ("keep accented
letters, `None` raises TypeError") produced 13 tests in 53 s, approve, PASS round 1, 248 s total,
oracle ~$0.68, report written. Not tested live: the `gh pr create` step (needs a GitHub remote).

## 11. Racing different models (staggered, capped)

Replaced "one worker, then add the other harness" with a race across distinct (harness, model)
pairs from `pool`. The oracle returns a difficulty rating with the contract; easy/medium/hard starts
1/2/3 workers (cap `max_workers`, default 3). Workers wait in threads and the main loop gates each one as it
finishes, so the first pass wins and the rest are killed. With no pass after `stagger_seconds` (90) the next pool
model joins, independent and given the spec only. After a failed round a joiner is told only the gate failure
names. Model swapping between harnesses was removed; diversity now comes from the pool.

Candidate models probed with a trivial prompt (19 to 30 s each): glm-5.3-flash, deepseek-v4.1-flash-1017,
muse-spark-1.3-contributor, claude-haiku-5.5, mai-code-2-flash, gpt-6-luna all answered. mimo-v2.6-flash
returned nothing twice (idle without a turn, about 175 s) and is excluded.

Test (duration parse/format task): oracle rated it medium, started mai-code-2-flash and glm-5.3-flash,
mai passed the hidden gate in 75 s in round 1, glm killed, 222 s total, oracle ~$0.54. One run, so no ranking
of models yet; the ledger's per-model `verify.seconds` is what to aggregate.

Federation (agents messaging each other on purpose) is the planned next layer: phases (independent
attempt, then typed short messages routed by the orchestrator, then revise), no transcripts shared, a
red-team worker whose extra tests the oracle can add to the contract after validating them against the reference,
and an A/B of messaging versus none with a diff-similarity measure of diversity.

## 12. Federation stage 1: failure self-reports

Every worker's brief now ends with "finish your reply with one line `REPORT: <what you tried, what you are
least sure about, max 300 chars>`". After a failed round the orchestrator reads that line (never the
transcript) and puts the OTHER failed workers' reports into each fix message, framed as data, not instructions
("keep your own judgement"). A worker added after a failed round gets the gate failure names plus the same
reports. Everything is logged as `exchange` events, so the chatter is auditable by you and invisible to the
workers beyond those lines. `exchange: false` in the config turns it off, for an A/B.

Test (forced conflict: the task text says weeks have 6 days, contradicting the hidden contract):
both workers (mai-code-2-flash, glm-5.3-flash) failed round 1 on `1w == 604800`. glm's report said it
followed the 6-day override and was unsure about the week examples; mai's said no remaining issues.
Each received the other's report, deepseek joined with the failure names, and mai passed round 2 after
122 s (399 s total, oracle ~$0.55).

What this does and does not show: the exchange mechanism works and is logged. It does NOT show the reports
helped, because the gate failure already said `518400 != 604800`, so the fix may not need the peer note.
Also visible: a self-report can be wrong (mai wrote "no remaining issues" while failing), which is why it
is passed as data with the instruction to keep one's own judgement. Needed before claiming a benefit:
the same tasks with `exchange` on and off, and a diff-similarity measure of whether messaging reduced
diversity.

## 13. Claims, edit-based revisions, and the first hard task

**Stage 2, claims (`claims` config key, default off).** With more than one worker, each first replies with one `CLAIM:` line, then the orchestrator sends GO. Later workers see earlier claims and are told to diverge when theirs is materially the same. Small A/B (`bench/ab.sh`, 6 runs on a forced-conflict task): exchange off mean 116 s, exchange on 144 s, claims 169 s; within-arm spread (70 to 233 s) is larger than any gap, so no benefit is shown. Claims cost 25 to 60 s for the extra turn. On the hard task two workers were told to diverge and all three still built the same kind of design.

**Revisions by edits.** The oracle used to resend the whole spec, contract and reference after feedback (about 12 minutes, 40k characters). Now it replies with `=== EDIT <file> ===` blocks of exact `OLD` and `NEW` text; the orchestrator applies them, re-validates (reference passes, contract fails on `origin/main`), and retries on a mismatch. Tested offline; not yet run against a live oracle.

**Hard task.** The task was the first part of a private project (one module of about 550 lines, 14 contract tests after one revision). `glm-5.3-flash` won in 651 s in one round, the contract passed 48 of 48, and the oracle said SHIP with four non-blocking notes. Oracle cost was $3.82 for spec, contract and revision, $0.90 for the final review, plus $1.95 lost to an earlier abort. The peer reviewer timed out after 25 minutes and added nothing. Worker token cost was not measured.

**Bugs the hard task exposed (fixed):** nested `--src` paths crashed the reference check after the oracle was paid (now rejected up front, and the raw oracle answer is saved first); the watchdog counted oracle and review time (now restarts when the race starts); a relative `--contract` path made every gate run fail with "no tests ran" (now absolute); a reused contract lost its difficulty rating (new `--difficulty` and `--spec` flags).

**Open:** the contract left known gaps (see `not_checked.md` of the run); a peer-review time cap; whether the philosophy should change (discussion pending).
