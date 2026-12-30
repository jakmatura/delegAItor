import assert from "node:assert/strict"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import test from "node:test"

import {
  buildRun,
  deriveProjectID,
  isDelegaitorHome,
  makeRunID,
  parseLedger,
  parseSessions,
  parseDelegateInput,
  postsFromThread,
  REPO_HINT,
  resolveHome,
  reviewLine,
  statusPayload,
} from "../src/core.mjs"

function fakeHome() {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), "delegaitor-plugin-"))
  fs.mkdirSync(path.join(home, "orch"), { recursive: true })
  fs.writeFileSync(path.join(home, "orch", "orch2.py"), "")
  fs.writeFileSync(path.join(home, "orch", "config-opencode.json"), "{}")
  fs.writeFileSync(path.join(home, "orch", "ocao.py"), "")
  return home
}

test("deriveProjectID is stable and path safe", () => {
  assert.equal(deriveProjectID("/tmp/My Repo!"), "plugin-my-repo")
  assert.equal(deriveProjectID("/tmp/---"), "plugin-repo")
})

test("makeRunID is a sortable stamp", () => {
  assert.equal(makeRunID(new Date(2026, 0, 2, 3, 4, 5)), "dlg-20260102-030405")
})

test("resolveHome finds a checkout and falls back to the plugin's own repo", () => {
  const home = fakeHome()
  assert.ok(isDelegaitorHome(home))
  assert.equal(resolveHome(home), home)
  assert.equal(resolveHome("/definitely/not/here", "/nope"), REPO_HINT)
})

test("buildRun wires orch2, adapter, config and review pause", () => {
  const home = fakeHome()
  const spec = buildRun({
    home,
    location: "/tmp/proj",
    repo: "/tmp/proj",
    task: "add numbers",
    src: "calc.py",
    tests: "test_calc.py",
    runID: "dlg-test",
    runRoot: "/tmp/runs",
  })
  assert.equal(spec.runID, "dlg-test")
  assert.equal(spec.project, "plugin-proj")
  assert.equal(spec.runDir, "/tmp/runs/plugin-proj/dlg-test")
  assert.equal(spec.ledger, "/tmp/runs/plugin-proj/dlg-test/ledger.jsonl")
  assert.equal(spec.config, path.join(home, "orch", "config-opencode.json"))
  assert.equal(spec.aoBin, path.join(home, "orch", "ocao.py"))
  assert.ok(spec.argv.includes("--review-contract"))
  const pairs = Object.fromEntries(
    spec.argv
      .map((value, index) => [value, spec.argv[index + 1]])
      .filter(([key]) => key.startsWith("--")),
  )
  assert.equal(pairs["--src"], "calc.py")
  assert.equal(pairs["--tests"], "test_calc.py")
  assert.equal(pairs["--board-port"], "0")
  assert.equal(pairs["--repo"], "/tmp/proj")
})

test("buildRun supports split and hypotheses without src/tests", () => {
  const home = fakeHome()
  const spec = buildRun({
    home,
    location: "/tmp/proj",
    task: "two parts",
    split: 2,
    hypotheses: true,
    runID: "x",
  })
  assert.ok(spec.argv.includes("--split") && spec.argv.includes("2"))
  assert.ok(!spec.argv.includes("--src"))
  assert.ok(spec.argv.includes("--hypotheses"))
})

test("buildRun passes the vplan preset flags", () => {
  const home = fakeHome()
  const spec = buildRun({
    home,
    location: "/tmp/proj",
    task: "plan it",
    src: "a.py",
    tests: "test_a.py",
    vplan: true,
    plainSpec: true,
    runID: "x",
  })
  assert.ok(spec.argv.includes("--vplan"))
  assert.ok(spec.argv.includes("--plain-spec"))
  assert.ok(spec.argv.includes("--review-contract"))
})

function ledger(events) {
  return events.map((event) => JSON.stringify(event)).join("\n") + "\n"
}

test("parseLedger tracks review, done, workers and delivery", () => {
  const text = ledger([
    { event: "doctor", ok: true },
    { event: "worker_dispatch", sid: "oc0001", round: 1, harness: "opencode", model: "github-copilot/mai-code-2-flash" },
    { event: "board_server", url: "http://127.0.0.1:9999/" },
    { event: "contract_review", revision: 0, revisions_left: 3, difficulty: "medium",
      run_dir: "/runs/x", not_checked: "- speed",
      items: [{ test: "test_add", check: "assert add(2, 3) == 5" }] },
  ])
  const review = parseLedger(text)
  assert.equal(review.pendingReview, true)
  assert.equal(review.review.revision, 0)
  assert.equal(review.review.items[0].test, "test_add")
  assert.equal(review.boardUrl, "http://127.0.0.1:9999/")
  assert.deepEqual(review.workers.map((w) => w.sid), ["oc0001"])

  const done = parseLedger(text + ledger([
    { event: "contract_approved", revision: 0 },
    { event: "verify", round: 1, harness: "opencode", model: "m", ok: true, why: "ok", seconds: 12 },
    { event: "delivered", branch: "ao/oc0001", diff: "/d.diff", summary: "1 file changed" },
    { event: "report", file: "/runs/x/report.md" },
    { event: "usage", big_model_cost_usd: 0.5 },
    { event: "done", state: "PASS", rounds: 1, seconds: 42 },
  ]))
  assert.equal(done.pendingReview, false)
  assert.equal(done.state, "PASS")
  assert.equal(done.rounds, 1)
  assert.equal(done.seconds, 42)
  assert.equal(done.delivered.branch, "ao/oc0001")
  assert.equal(done.report, "/runs/x/report.md")
  assert.equal(done.costUSD, 0.5)
  assert.equal(done.verifies[0].ok, true)
})

test("parseLedger keeps only the latest dispatch per session and handles aborts", () => {
  const summary = parseLedger(ledger([
    { event: "worker_dispatch", sid: "a", round: 1, model: "one" },
    { event: "worker_dispatch", sid: "a", round: 2, model: "two" },
    { event: "contract_review", revision: 1, items: [] },
    { event: "aborted", why: "watchdog: run exceeded" },
  ]))
  assert.equal(summary.workers.length, 1)
  assert.equal(summary.workers[0].round, 2)
  assert.equal(summary.pendingReview, false)
  assert.equal(summary.state, "ABORTED")
  assert.match(summary.aborted, /watchdog/)
})

test("parseDelegateInput reads a colon-prefixed mode", () => {
  assert.deepEqual(parseDelegateInput("vplan: add a parser"), { mode: "vplan", parts: undefined, task: "add a parser" })
  assert.deepEqual(parseDelegateInput("split 3: two modules"), { mode: "split", parts: 3, task: "two modules" })
  assert.deepEqual(parseDelegateInput("HYPOTHESES:"), { mode: "hypotheses", parts: undefined, task: "" })
  assert.deepEqual(parseDelegateInput("standard: ship it"), { mode: "standard", parts: undefined, task: "ship it" })
})

test("parseDelegateInput leaves ordinary task text alone", () => {
  assert.deepEqual(parseDelegateInput("split the string on commas"), {
    mode: null,
    parts: undefined,
    task: "split the string on commas",
  })
  assert.deepEqual(parseDelegateInput(""), { mode: null, parts: undefined, task: "" })
})

test("reviewLine produces the tokens orch2 reads", () => {
  assert.equal(reviewLine("approve"), "approve")
  assert.equal(reviewLine("abort"), "abort")
  assert.equal(reviewLine("revise", "  add a negative test  "), "revise: add a negative test")
})

test("postsFromThread skips junk and keeps the tail", () => {
  const text = [
    JSON.stringify({ id: 1, alias: "Ada", kind: "post", text: "one" }),
    "not json",
    JSON.stringify({ id: 2, alias: "Bot", kind: "bot", text: "facts" }),
  ].join("\n")
  assert.deepEqual(postsFromThread(text).map((p) => p.id), [1, 2])
  assert.equal(postsFromThread(text, 1)[0].id, 2)
})

test("parseSessions filters by project and age", () => {
  const states = [
    { id: "oc0002", api_id: "ses_2", project: "p", name: "Bram", model: "m", created: 200 },
    { id: "oc0001", api_id: "ses_1", project: "p", name: "Ada", model: "m", created: 200 },
    { id: "oc0003", api_id: "ses_3", project: "other", name: "Cleo", model: "m", created: 200 },
    { id: "oc0004", api_id: "ses_4", project: "p", name: "Old", model: "m", created: 1 },
  ]
  const sessions = parseSessions(states, "p", 100000)
  assert.deepEqual(sessions.map((s) => s.local), ["oc0001", "oc0002"])
})

test("statusPayload joins ledger workers to OpenCode sessions", () => {
  const run = { runID: "r", repo: "/r", project: "p", runDir: "/runs/p/r", ledger: "/l" }
  const summary = parseLedger(ledger([
    { event: "worker_dispatch", sid: "oc0001", round: 1, harness: "opencode", model: "m" },
  ]))
  const sessions = parseSessions([{ id: "oc0001", api_id: "ses_1", project: "p", worktree: "/wt" }], "p")
  const payload = statusPayload(run, summary, sessions, [], { exitCode: 0 })
  assert.equal(payload.workers[0].apiID, "ses_1")
  assert.equal(payload.workers[0].worktree, "/wt")
  assert.equal(payload.exitCode, 0)
})
