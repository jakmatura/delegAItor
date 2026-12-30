// Pure helpers for the delegAItor OpenCode plugin. No OpenCode imports: run with `node --test`.
import fs from "node:fs"
import os from "node:os"
import path from "node:path"
import { fileURLToPath } from "node:url"

const HERE = path.dirname(fileURLToPath(import.meta.url))
// src -> delegaitor -> plugins -> .opencode -> repo
export const REPO_HINT = path.resolve(HERE, "../../../..")

export function expandHome(value) {
  if (!value) return value
  if (value === "~") return os.homedir()
  if (value.startsWith("~/")) return path.join(os.homedir(), value.slice(2))
  return value
}

export function isDelegaitorHome(dir) {
  return Boolean(dir) && fs.existsSync(path.join(expandHome(dir), "orch", "orch2.py"))
}

export function resolveHome(explicit, locationDir) {
  const candidates = [explicit, process.env.DELEGAITOR_HOME, locationDir, REPO_HINT]
  for (const candidate of candidates) {
    if (isDelegaitorHome(candidate)) return path.resolve(expandHome(candidate))
  }
  throw new Error(
    "delegAItor checkout not found. Set DELEGAITOR_HOME or the plugin option `home` to a directory containing orch/orch2.py",
  )
}

export function deriveProjectID(repo) {
  const base = path.basename(path.resolve(expandHome(repo))).toLowerCase()
  const slug = base.replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "")
  return "plugin-" + (slug || "repo")
}

export function makeRunID(now = new Date()) {
  const pad = (n) => String(n).padStart(2, "0")
  return (
    "dlg-" +
    now.getFullYear() +
    pad(now.getMonth() + 1) +
    pad(now.getDate()) +
    "-" +
    pad(now.getHours()) +
    pad(now.getMinutes()) +
    pad(now.getSeconds())
  )
}

function firstExisting(candidates) {
  return candidates.find((candidate) => candidate && fs.existsSync(candidate)) || null
}

export function buildRun(options) {
  const home = resolveHome(options.home, options.location)
  const repo = path.resolve(expandHome(options.repo || options.location || process.cwd()))
  const project = options.project || deriveProjectID(repo)
  const runID = options.runID || makeRunID()
  const runRoot = path.resolve(expandHome(options.runRoot || path.join("~", "cram-runs")))
  const runDir = path.join(runRoot, project, runID)
  const ledger = path.join(runDir, "ledger.jsonl")
  const config =
    options.config ||
    firstExisting([path.join(home, "orch", "config-opencode.json"), path.join(home, "orch", "config.json")])
  const adapter = path.join(home, "orch", "ocao.py")
  const aoBin =
    options.aoBin ||
    process.env.DELEGAITOR_AO_BIN ||
    (fs.existsSync(adapter) ? adapter : "ao")
  const aoData = path.resolve(
    expandHome(options.aoData || process.env.AO_DATA_DIR || path.join(home, "data")),
  )
  const python = options.python || process.env.DELEGAITOR_PYTHON || "python3"

  const argv = [
    path.join(home, "orch", "orch2.py"),
    "--project", project,
    "--task", String(options.task || ""),
    "--ledger", ledger,
    "--run-dir", runDir,
    "--repo", repo,
    "--board-port", String(options.boardPort ?? 0),
  ]
  if (config) argv.push("--config", config)

  const split = Number(options.split || 0)
  if (split > 0) {
    argv.push("--split", String(split))
  } else {
    argv.push("--src", String(options.src || ""), "--tests", String(options.tests || ""))
  }
  if (options.review !== false) argv.push("--review-contract")
  if (options.vplan) argv.push("--vplan")
  if (options.plainSpec) argv.push("--plain-spec")
  if (options.hypotheses) argv.push("--hypotheses")

  return { home, repo, project, runID, runRoot, runDir, ledger, config, aoBin, aoData, python, argv }
}

export function parseLedger(text) {
  const summary = {
    state: "starting",
    pendingReview: false,
    review: null,
    boardUrl: null,
    workers: [],
    verifies: [],
    delivered: null,
    report: null,
    costUSD: 0,
    rounds: 0,
    seconds: null,
    aborted: null,
    lastEvent: null,
    problems: null,
  }
  const workers = new Map()
  for (const line of String(text || "").split("\n")) {
    const trimmed = line.trim()
    if (!trimmed) continue
    let event
    try {
      event = JSON.parse(trimmed)
    } catch {
      continue
    }
    summary.lastEvent = event.event
    switch (event.event) {
      case "doctor":
        summary.problems = event.ok ? null : event.problems || []
        break
      case "worker_dispatch":
        workers.set(event.sid, {
          sid: event.sid,
          round: event.round,
          harness: event.harness,
          model: event.model,
        })
        break
      case "verify":
        summary.verifies.push({
          round: event.round,
          harness: event.harness,
          model: event.model,
          ok: Boolean(event.ok),
          why: String(event.why || "").slice(0, 400),
          seconds: event.seconds ?? null,
        })
        break
      case "contract_review":
        summary.pendingReview = true
        summary.review = {
          revision: event.revision ?? 0,
          revisionsLeft: event.revisions_left ?? 0,
          difficulty: event.difficulty || "",
          runDir: event.run_dir || "",
          notChecked: String(event.not_checked || ""),
          items: Array.isArray(event.items)
            ? event.items.map((item) => ({
                test: String(item.test || ""),
                check: String(item.check || ""),
              }))
            : [],
        }
        break
      case "contract_approved":
      case "revision_requested":
      case "aborted":
        summary.pendingReview = false
        if (event.event === "aborted") {
          summary.state = "ABORTED"
          summary.aborted = String(event.why || "")
        }
        break
      case "done":
        summary.pendingReview = false
        summary.state = String(event.state || "FAILED")
        summary.rounds = event.rounds ?? summary.rounds
        summary.seconds = event.seconds ?? summary.seconds
        break
      case "board_server":
        summary.boardUrl = event.url || null
        break
      case "delivered":
        summary.delivered = {
          branch: event.branch || null,
          diff: event.diff || null,
          summary: event.summary || "",
        }
        break
      case "report":
        summary.report = event.file || null
        break
      case "usage":
        summary.costUSD = Number(event.big_model_cost_usd || 0)
        break
      default:
        break
    }
  }
  summary.workers = [...workers.values()]
  return summary
}

export function postsFromThread(text, limit = 12) {
  const posts = []
  for (const line of String(text || "").split("\n")) {
    if (!line.trim()) continue
    try {
      const post = JSON.parse(line)
      if (post && post.id != null) {
        posts.push({
          id: Number(post.id),
          alias: String(post.alias || "?"),
          kind: String(post.kind || "post"),
          text: String(post.text || "").slice(0, 280),
        })
      }
    } catch {
      continue
    }
  }
  return posts.slice(-limit)
}

export function reviewLine(decision, text) {
  if (decision === "approve") return "approve"
  if (decision === "abort") return "abort"
  return "revise: " + String(text || "").trim()
}

// `/delegate vplan: add a parser` or `/delegate split 3: two modules`.
// A colon is required so ordinary tasks that start with "split" are not misread.
export function parseDelegateInput(input) {
  const text = String(input || "").trim()
  const match = text.match(/^(standard|vplan|hypotheses|split)(?:\s+(\d+))?\s*:\s*([\s\S]*)$/i)
  if (!match) return { mode: null, parts: undefined, task: text }
  const parts = match[2] ? Number(match[2]) : undefined
  return {
    mode: match[1].toLowerCase(),
    parts: parts && parts > 0 ? parts : undefined,
    task: (match[3] || "").trim(),
  }
}

export function parseSessions(states, project, startedAt = 0) {
  const sessions = []
  for (const state of states || []) {
    if (!state || !state.api_id) continue
    if (project && state.project !== project) continue
    if (startedAt && Number(state.created || 0) * 1000 < startedAt - 5000) continue
    sessions.push({
      local: String(state.id || ""),
      apiID: String(state.api_id),
      name: String(state.name || ""),
      model: String(state.model || ""),
      worktree: String(state.worktree || ""),
    })
  }
  return sessions.sort((a, b) => a.local.localeCompare(b.local))
}

export function statusPayload(run, summary, sessions, posts, extra = {}) {
  return {
    runID: run.runID,
    repo: run.repo,
    project: run.project,
    runDir: run.runDir,
    ledger: run.ledger,
    state: summary.state,
    rounds: summary.rounds,
    seconds: summary.seconds,
    costUSD: summary.costUSD,
    pendingReview: summary.pendingReview,
    review: summary.review,
    boardUrl: summary.boardUrl,
    report: summary.report,
    delivered: summary.delivered,
    aborted: summary.aborted,
    problems: summary.problems,
    lastEvent: summary.lastEvent,
    workers: summary.workers.map((worker) => {
      const live = sessions.find((session) => session.local === worker.sid)
      return { ...worker, apiID: live ? live.apiID : null, worktree: live ? live.worktree : null }
    }),
    sessions,
    verifies: summary.verifies.slice(-8),
    posts,
    exitCode: extra.exitCode ?? null,
  }
}
