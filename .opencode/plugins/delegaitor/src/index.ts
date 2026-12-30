import { Plugin } from "@opencode/plugin"
import { spawn, spawnSync } from "node:child_process"
import fs from "node:fs"
import os from "node:os"
import path from "node:path"

import * as core from "./core.mjs"
import { Delegaitor } from "./rpc.js"

type Run = {
  runID: string
  repo: string
  project: string
  runDir: string
  ledger: string
  runRoot: string
  aoBin: string
  aoData: string
  python: string
  argv: string[]
  startedAt: number
  logPath: string
  child?: ReturnType<typeof spawn>
  exitCode: number | null
}

const runs = new Map<string, Run>()

function optionsOf(ctx: any): Record<string, any> {
  return (ctx.options ?? {}) as Record<string, any>
}

function homeOf(ctx: any, options: Record<string, any>): string {
  return core.resolveHome(options.home, ctx.location?.directory)
}

function runRootOf(options: Record<string, any>): string {
  return path.resolve(core.expandHome(options.runRoot || path.join("~", "cram-runs")))
}

function tail(file: string, limit = 1500): string {
  try {
    const text = fs.readFileSync(file, "utf8")
    return text.slice(-limit)
  } catch {
    return ""
  }
}

function readText(file: string): string {
  try {
    return fs.readFileSync(file, "utf8")
  } catch {
    return ""
  }
}

function sessionStates(aoData: string): any[] {
  const dir = path.join(aoData, "ocao", "sessions")
  const states: any[] = []
  try {
    for (const name of fs.readdirSync(dir)) {
      if (!name.endsWith(".json")) continue
      try {
        states.push(JSON.parse(fs.readFileSync(path.join(dir, name), "utf8")))
      } catch {
        continue
      }
    }
  } catch {
    // no adapter state yet
  }
  return states
}

function writeRunJSON(run: Run): void {
  const body = {
    runID: run.runID,
    repo: run.repo,
    project: run.project,
    runDir: run.runDir,
    ledger: run.ledger,
    runRoot: run.runRoot,
    aoBin: run.aoBin,
    aoData: run.aoData,
    python: run.python,
    argv: run.argv,
    startedAt: run.startedAt,
  }
  fs.writeFileSync(path.join(run.runDir, "run.json"), JSON.stringify(body, null, 2))
}

function fromRunJSON(file: string): Run | undefined {
  try {
    const data = JSON.parse(fs.readFileSync(file, "utf8"))
    if (!data || !data.runID || !data.runDir) return undefined
    return {
      ...data,
      logPath: path.join(data.runDir, "orchestrator.log"),
      exitCode: null,
      startedAt: Number(data.startedAt || 0),
    }
  } catch {
    return undefined
  }
}

function scanRunRoot(runRoot: string): Run[] {
  const found: Run[] = []
  let projects: fs.Dirent[] = []
  try {
    projects = fs.readdirSync(runRoot, { withFileTypes: true })
  } catch {
    return found
  }
  for (const project of projects) {
    if (!project.isDirectory()) continue
    const projectDir = path.join(runRoot, project.name)
    let entries: fs.Dirent[] = []
    try {
      entries = fs.readdirSync(projectDir, { withFileTypes: true })
    } catch {
      continue
    }
    for (const entry of entries) {
      if (!entry.isDirectory()) continue
      const run = fromRunJSON(path.join(projectDir, entry.name, "run.json"))
      if (run) found.push(run)
    }
  }
  return found.sort((left, right) => right.startedAt - left.startedAt)
}

function getRun(runID: string | undefined, runRoot: string): Run | undefined {
  if (runID && runs.has(runID)) return runs.get(runID)
  const ordered = [...runs.values()].sort((left, right) => right.startedAt - left.startedAt)
  if (!runID) return ordered[0] || scanRunRoot(runRoot)[0]
  return scanRunRoot(runRoot).find((candidate) => candidate.runID === runID)
}

function gitHasOriginMain(repo: string): string {
  const result = spawnSync("git", ["-C", repo, "rev-parse", "--verify", "origin/main"], {
    encoding: "utf8",
  })
  if (result.status !== 0) return "target repo has no origin/main (see README step 0)"
  return ""
}

function registerProject(run: Run): Promise<void> {
  return new Promise((resolve) => {
    let settled = false
    const done = () => {
      if (!settled) {
        settled = true
        resolve()
      }
    }
    try {
      const child = spawn(
        run.aoBin,
        ["project", "add", "--path", run.repo, "--id", run.project, "--name", run.project],
        {
          env: { ...process.env, AO_DATA_DIR: run.aoData },
          stdio: "ignore",
        },
      )
      child.on("error", done)
      child.on("exit", done)
      setTimeout(done, 15000)
    } catch {
      done()
    }
  })
}

async function startRun(ctx: any, options: Record<string, any>, input: any, context: any) {
  const task = String(input?.task || "").trim()
  if (!task) return context.error("invalid", "task is required", { message: "task is required" })
  const repo = path.resolve(core.expandHome(input?.repo || ctx.location?.directory || ""))
  if (!repo || !fs.existsSync(repo)) {
    return context.error("invalid", `repo not found: ${repo}`, { message: `repo not found: ${repo}` })
  }
  if (!fs.existsSync(path.join(repo, ".git"))) {
    return context.error("invalid", `${repo} is not a git repository`, {
      message: `${repo} is not a git repository`,
    })
  }
  const gitProblem = gitHasOriginMain(repo)
  if (gitProblem) return context.error("invalid", gitProblem, { message: gitProblem })
  if (!input?.split && (!String(input?.src || "").trim() || !String(input?.tests || "").trim())) {
    const missing = "src and tests are required (top-level file names)"
    return context.error("invalid", missing, { message: missing })
  }

  const home = homeOf(ctx, options)
  let runID = core.makeRunID()
  let attempt = 1
  const runRoot = runRootOf(options)
  let spec = core.buildRun({
    home,
    location: ctx.location?.directory,
    repo,
    project: undefined,
    task,
    src: input?.src,
    tests: input?.tests,
    config: input?.config,
    split: input?.split,
    review: input?.review,
    vplan: input?.vplan,
    plainSpec: input?.plainSpec,
    hypotheses: input?.hypotheses,
    runRoot,
    runID,
    aoBin: options.aoBin,
    aoData: options.aoData,
    python: options.python,
  })
  while (fs.existsSync(spec.runDir)) {
    attempt += 1
    runID = `${core.makeRunID()}-${attempt}`
    spec = core.buildRun({
      home,
      location: ctx.location?.directory,
      repo,
      task,
      src: input?.src,
      tests: input?.tests,
      config: input?.config,
      split: input?.split,
      review: input?.review,
      vplan: input?.vplan,
      plainSpec: input?.plainSpec,
      hypotheses: input?.hypotheses,
      runRoot,
      runID,
      aoBin: options.aoBin,
      aoData: options.aoData,
      python: options.python,
    })
  }

  fs.mkdirSync(spec.runDir, { recursive: true })
  fs.mkdirSync(spec.aoData, { recursive: true })
  const run: Run = {
    ...spec,
    startedAt: Date.now(),
    logPath: path.join(spec.runDir, "orchestrator.log"),
    exitCode: null,
  }
  writeRunJSON(run)
  runs.set(run.runID, run)
  await registerProject(run)

  const log = fs.createWriteStream(run.logPath, { flags: "a" })
  const child = spawn(run.python, run.argv, {
    cwd: run.repo,
    env: {
      ...process.env,
      AO_BIN: run.aoBin,
      AO_DATA_DIR: run.aoData,
      DISABLE_TELEMETRY: "1",
      PYTHONUNBUFFERED: "1",
    },
    stdio: ["ignore", "pipe", "pipe"],
  })
  run.child = child
  child.stdout?.pipe(log)
  child.stderr?.pipe(log)
  child.on("error", (error) => {
    log.write(`\n[plugin] spawn failed: ${error.message}\n`)
    run.exitCode = -1
  })
  child.on("exit", (code) => {
    run.exitCode = code ?? -1
    log.end()
  })

  return {
    runID: run.runID,
    repo: run.repo,
    project: run.project,
    runDir: run.runDir,
    ledger: run.ledger,
  }
}

function statusRun(ctx: any, options: Record<string, any>, input: any, context: any) {
  const runRoot = runRootOf(options)
  const run = getRun(input?.runID, runRoot)
  if (!run) return context.error("not_found", "no delegAItor run found", { runID: input?.runID || "" })
  const summary = core.parseLedger(readText(run.ledger))
  if (summary.state === "starting" && run.exitCode !== null) summary.state = "exited"
  const sessions = core.parseSessions(sessionStates(run.aoData), run.project, run.startedAt)
  const posts = core.postsFromThread(readText(path.join(run.runDir, "thread.jsonl")))
  const payload = core.statusPayload(run, summary, sessions, posts, { exitCode: run.exitCode })
  return { ...payload, log: tail(run.logPath) }
}

function reviewRun(ctx: any, options: Record<string, any>, input: any, context: any) {
  const runRoot = runRootOf(options)
  const run = getRun(input?.runID, runRoot)
  if (!run) return context.error("not_found", "no delegAItor run found", { runID: input?.runID || "" })
  const line = core.reviewLine(input.decision, input.text)
  const target = path.join(run.runDir, "review.in")
  const tmp = `${target}.tmp`
  fs.writeFileSync(tmp, line + "\n")
  fs.renameSync(tmp, target)
  return { ok: true }
}

function stopRun(ctx: any, options: Record<string, any>, input: any) {
  const runRoot = runRootOf(options)
  const run = getRun(input?.runID, runRoot)
  if (!run || !run.child || run.exitCode !== null) return { ok: false }
  if (core.parseLedger(readText(run.ledger)).pendingReview) {
    // the orchestrator is waiting for a review decision: let it stop cleanly instead of signalling it
    try {
      fs.writeFileSync(path.join(run.runDir, "review.in"), "abort\n")
      return { ok: true }
    } catch {
      // fall through to a signal
    }
  }
  try {
    run.child.kill("SIGTERM")
  } catch {
    // already gone
  }
  return { ok: true }
}

function listRuns(ctx: any, options: Record<string, any>) {
  let runRoot: string
  try {
    runRoot = runRootOf(options)
  } catch {
    return { runs: [] }
  }
  const seen = new Set<string>()
  const all: any[] = []
  for (const run of [...runs.values(), ...scanRunRoot(runRoot)]) {
    if (seen.has(run.runDir)) continue
    seen.add(run.runDir)
    const summary = core.parseLedger(readText(run.ledger))
    all.push({
      runID: run.runID,
      repo: run.repo,
      project: run.project,
      runDir: run.runDir,
      state: summary.state === "starting" && run.exitCode !== null ? "exited" : summary.state,
      startedAt: run.startedAt,
    })
  }
  all.sort((left, right) => right.startedAt - left.startedAt)
  return { runs: all.slice(0, 30) }
}

export default Plugin.define({
  id: "delegaitor",
  async setup(ctx) {
    const options = optionsOf(ctx)
    const registration = await ctx.rpc.register(Delegaitor, {
      start: (input, context) => startRun(ctx, options, input, context),
      status: async (input, context) => statusRun(ctx, options, input, context),
      review: async (input, context) => reviewRun(ctx, options, input, context),
      stop: async (input) => stopRun(ctx, options, input),
      list: async () => listRuns(ctx, options),
    })
    return () => {
      const disposable = registration as { dispose?: () => Promise<void> | void }
      if (disposable && typeof disposable.dispose === "function") void disposable.dispose()
    }
  },
})
