import { Rpc } from "@opencode/plugin/rpc"

const nullableString = { anyOf: [{ type: "string" }, { type: "null" }] }

const reviewSchema = {
  anyOf: [
    {
      type: "object",
      properties: {
        revision: { type: "number" },
        revisionsLeft: { type: "number" },
        difficulty: { type: "string" },
        runDir: { type: "string" },
        notChecked: { type: "string" },
        items: {
          type: "array",
          items: {
            type: "object",
            properties: {
              test: { type: "string" },
              check: { type: "string" },
            },
            required: ["test", "check"],
            additionalProperties: false,
          },
        },
      },
      required: ["revision", "revisionsLeft", "difficulty", "runDir", "notChecked", "items"],
      additionalProperties: false,
    },
    { type: "null" },
  ],
}

const sessionSchema = {
  type: "object",
  properties: {
    local: { type: "string" },
    apiID: { type: "string" },
    name: { type: "string" },
    model: { type: "string" },
    worktree: { type: "string" },
  },
  required: ["local", "apiID", "name", "model", "worktree"],
  additionalProperties: false,
}

const workerSchema = {
  type: "object",
  properties: {
    sid: { type: "string" },
    round: { type: "number" },
    harness: { type: "string" },
    model: { type: "string" },
    apiID: nullableString,
    worktree: nullableString,
  },
  required: ["sid", "round", "harness", "model", "apiID", "worktree"],
  additionalProperties: false,
}

const verifySchema = {
  type: "object",
  properties: {
    round: { type: "number" },
    harness: { type: "string" },
    model: { type: "string" },
    ok: { type: "boolean" },
    why: { type: "string" },
    seconds: { anyOf: [{ type: "number" }, { type: "null" }] },
  },
  required: ["round", "harness", "model", "ok", "why", "seconds"],
  additionalProperties: false,
}

const postSchema = {
  type: "object",
  properties: {
    id: { type: "number" },
    alias: { type: "string" },
    kind: { type: "string" },
    text: { type: "string" },
  },
  required: ["id", "alias", "kind", "text"],
  additionalProperties: false,
}

const deliveredSchema = {
  anyOf: [
    {
      type: "object",
      properties: {
        branch: nullableString,
        diff: nullableString,
        summary: { type: "string" },
      },
      required: ["branch", "diff", "summary"],
      additionalProperties: false,
    },
    { type: "null" },
  ],
}

const statusOutput = {
  type: "object",
  properties: {
    runID: { type: "string" },
    repo: { type: "string" },
    project: { type: "string" },
    runDir: { type: "string" },
    ledger: { type: "string" },
    state: { type: "string" },
    rounds: { type: "number" },
    seconds: { anyOf: [{ type: "number" }, { type: "null" }] },
    costUSD: { type: "number" },
    pendingReview: { type: "boolean" },
    review: reviewSchema,
    boardUrl: nullableString,
    report: nullableString,
    delivered: deliveredSchema,
    aborted: nullableString,
    problems: { anyOf: [{ type: "array", items: { type: "string" } }, { type: "null" }] },
    lastEvent: nullableString,
    workers: { type: "array", items: workerSchema },
    sessions: { type: "array", items: sessionSchema },
    verifies: { type: "array", items: verifySchema },
    posts: { type: "array", items: postSchema },
    exitCode: { anyOf: [{ type: "number" }, { type: "null" }] },
    log: { type: "string" },
  },
  required: [
    "runID", "repo", "project", "runDir", "ledger", "state", "rounds", "seconds",
    "costUSD", "pendingReview", "review", "boardUrl", "report", "delivered", "aborted",
    "problems", "lastEvent", "workers", "sessions", "verifies", "posts", "exitCode", "log",
  ],
  additionalProperties: false,
}

const runSummary = {
  type: "object",
  properties: {
    runID: { type: "string" },
    repo: { type: "string" },
    project: { type: "string" },
    runDir: { type: "string" },
    state: { type: "string" },
    startedAt: { type: "number" },
  },
  required: ["runID", "repo", "project", "runDir", "state", "startedAt"],
  additionalProperties: false,
}

export const Delegaitor = Rpc.define({
  id: "delegaitor",
  events: {},
  methods: {
    start: {
      input: {
        type: "object",
        properties: {
          task: { type: "string" },
          repo: { type: "string" },
          src: { type: "string" },
          tests: { type: "string" },
          config: { type: "string" },
          review: { type: "boolean" },
          vplan: { type: "boolean" },
          plainSpec: { type: "boolean" },
          hypotheses: { type: "boolean" },
          split: { type: "number" },
        },
        required: ["task"],
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: {
          runID: { type: "string" },
          repo: { type: "string" },
          project: { type: "string" },
          runDir: { type: "string" },
          ledger: { type: "string" },
        },
        required: ["runID", "repo", "project", "runDir", "ledger"],
        additionalProperties: false,
      },
      errors: {
        invalid: {
          type: "object",
          properties: { message: { type: "string" } },
          required: ["message"],
          additionalProperties: false,
        },
      },
    },
    status: {
      input: {
        type: "object",
        properties: { runID: { type: "string" } },
        additionalProperties: false,
      },
      output: statusOutput,
      errors: {
        not_found: {
          type: "object",
          properties: { runID: { type: "string" } },
          required: ["runID"],
          additionalProperties: false,
        },
      },
    },
    review: {
      input: {
        type: "object",
        properties: {
          runID: { type: "string" },
          decision: { type: "string", enum: ["approve", "revise", "abort"] },
          text: { type: "string" },
        },
        required: ["decision"],
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: { ok: { type: "boolean" } },
        required: ["ok"],
        additionalProperties: false,
      },
      errors: {
        not_found: {
          type: "object",
          properties: { runID: { type: "string" } },
          required: ["runID"],
          additionalProperties: false,
        },
      },
    },
    stop: {
      input: {
        type: "object",
        properties: { runID: { type: "string" } },
        additionalProperties: false,
      },
      output: {
        type: "object",
        properties: { ok: { type: "boolean" } },
        required: ["ok"],
        additionalProperties: false,
      },
    },
    list: {
      input: { type: "object", properties: {}, additionalProperties: false },
      output: {
        type: "object",
        properties: { runs: { type: "array", items: runSummary } },
        required: ["runs"],
        additionalProperties: false,
      },
    },
  },
} as const)
