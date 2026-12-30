import { Plugin, usePlugin } from "@opencode/plugin/tui"
import { For, Show, createSignal, onCleanup, onMount } from "solid-js"

import { parseDelegateInput } from "./core.mjs"
import { Delegaitor } from "./rpc.js"

const MODES = [
  {
    title: "Standard",
    value: "standard",
    description: "one source file plus tests; the hidden contract decides",
  },
  {
    title: "V-plan",
    value: "vplan",
    description: "visible request -> subsystems -> units -> reference stages",
  },
  {
    title: "Hypotheses",
    value: "hypotheses",
    description: "parallel approaches, a cheap judge and the live forum",
  },
  {
    title: "Split into parts",
    value: "split",
    description: "independent files merged with an integration contract (no review pause)",
  },
]

let activeRunID: string | null = null
let handledReview = ""
let asking = false

function message(error: unknown): string {
  return error instanceof Error ? error.message : String(error)
}

function rpc(context: any) {
  return context.client.rpc(Delegaitor)
}

async function resolveRunID(context: any): Promise<string | null> {
  if (activeRunID) return activeRunID
  const result: any = await rpc(context).list({})
  activeRunID = result?.runs?.[0]?.runID ?? null
  return activeRunID
}

async function startRun(context: any, input: string | undefined) {
  const parsed = parseDelegateInput(input)
  let task = parsed.task
  if (!task) {
    task =
      (await context.ui.dialog.prompt({
        title: "delegAItor: what should be built?",
        placeholder: "one python file plus one pytest file",
      })) || ""
  }
  if (!task) return

  let mode = parsed.mode
  if (!mode) {
    mode = await context.ui.dialog.select({ title: "delegAItor: mode", options: MODES })
  }
  if (!mode) return

  const repo =
    (await context.ui.dialog.prompt({
      title: "delegAItor: repository",
      placeholder: context.location?.directory ?? "/abs/path/repo",
    })) || context.location?.directory
  if (!repo) return

  const payload: any = { task, repo, review: mode !== "split" }
  if (mode === "vplan") payload.vplan = true
  if (mode === "hypotheses") payload.hypotheses = true
  if (mode === "split") {
    payload.split = Math.min(4, Math.max(2, parsed.parts || 2))
  } else {
    const src = await context.ui.dialog.prompt({
      title: "delegAItor: source file",
      placeholder: "calculator.py (top-level)",
    })
    if (!src) return
    const tests = await context.ui.dialog.prompt({
      title: "delegAItor: test file",
      placeholder: "test_calculator.py (top-level)",
    })
    if (!tests) return
    payload.src = src
    payload.tests = tests
  }

  try {
    const result: any = await rpc(context).start(payload)
    activeRunID = result.runID
    handledReview = ""
    context.ui.toast.show({
      title: "delegAItor",
      message: `${result.runID} started (${mode}) in ${result.repo}`,
      variant: "success",
      duration: 6000,
    })
    context.ui.panel.open("delegaitor.forum")
  } catch (error) {
    await context.ui.dialog.alert({ title: "delegAItor could not start", message: message(error) })
  }
}

async function maybeReview(context: any, status: any) {
  if (!status?.pendingReview || !status.review) return
  const key = `${status.runID}:${status.review.revision}`
  if (asking || handledReview === key) return
  asking = true
  try {
    const items = (status.review.items || [])
      .map((item: any) => `- ${item.test}: ${item.check}`)
      .join("\n")
    await context.ui.dialog.alert({
      title: `Contract review (revision ${status.review.revision})`,
      message:
        `${items}\n\nNOT CHECKED:\n${status.review.notChecked || "-"}\n\n` +
        `Reference passes the contract. Approve to start the cheap workers.`,
    })
    const choice = await context.ui.dialog.select({
      title: "Start the workers on this contract?",
      options: [
        { title: "Approve contract", value: "approve", description: "the race starts now" },
        { title: "Revise contract", value: "revise", description: "describe the correction in plain words" },
        { title: "Abort run", value: "abort", description: "stop before any worker spends tokens" },
      ],
    })
    if (!choice) return
    let text = ""
    if (choice === "revise") {
      text =
        (await context.ui.dialog.prompt({
          title: "What should change?",
          placeholder: "add a test for negative inputs",
        })) || ""
      if (!text.trim()) return
    }
    const result: any = await rpc(context).review({ runID: status.runID, decision: choice, text })
    if (!result?.ok) throw new Error("the orchestrator did not accept the review")
    handledReview = key
  } catch (error) {
    context.ui.toast.show({ title: "delegAItor review", message: message(error), variant: "error" })
  } finally {
    asking = false
  }
}

async function openWorkerTabs(context: any) {
  try {
    const runID = await resolveRunID(context)
    if (!runID) {
      context.ui.toast.show({ title: "delegAItor", message: "no run yet: /delegate", variant: "warning" })
      return
    }
    const status: any = await rpc(context).status({ runID })
    const sessions = status.sessions ?? []
    if (!sessions.length) {
      context.ui.toast.show({
        title: "delegAItor",
        message: "no worker sessions yet (approve the contract first)",
        variant: "warning",
      })
      return
    }
    if (!context.ui.tabs.enabled()) {
      context.ui.toast.show({ title: "delegAItor", message: "session tabs are disabled", variant: "warning" })
      return
    }
    for (const session of sessions) context.ui.tabs.open(session.apiID)
    context.ui.tabs.focus(sessions[0].apiID)
  } catch (error) {
    context.ui.toast.show({ title: "delegAItor", message: message(error), variant: "error" })
  }
}

async function stopRun(context: any) {
  try {
    const runID = await resolveRunID(context)
    if (!runID) return
    const result: any = await rpc(context).stop({ runID })
    context.ui.toast.show({
      title: "delegAItor",
      message: result?.ok ? `${runID}: stop requested` : `${runID} is not running here`,
      variant: result?.ok ? "success" : "warning",
    })
  } catch (error) {
    context.ui.toast.show({ title: "delegAItor", message: message(error), variant: "error" })
  }
}

function ForumPanel(_props: { panel: any }) {
  const context = usePlugin()
  const [status, setStatus] = createSignal<any>(null)
  const [error, setError] = createSignal("")
  let timer: ReturnType<typeof setInterval> | undefined

  const refresh = async () => {
    try {
      const runID = await resolveRunID(context)
      if (!runID) {
        setError("no delegAItor run yet: type /delegate")
        return
      }
      const next: any = await rpc(context).status({ runID })
      setStatus(next)
      setError("")
      void maybeReview(context, next)
    } catch (cause) {
      setError(message(cause))
    }
  }

  onMount(() => {
    void refresh()
    timer = setInterval(() => void refresh(), 2000)
  })
  onCleanup(() => {
    if (timer) clearInterval(timer)
  })

  return (
    <box flexDirection="column">
      <text>delegAItor</text>
      <Show when={error()}>
        <text>  {error()}</text>
      </Show>
      <Show when={status()}>
        <text>
          {"  run "}
          {status().runID}
          {" · "}
          {status().state}
          {" · rounds "}
          {status().rounds ?? 0}
          {" · $"}
          {Number(status().costUSD ?? 0).toFixed(2)}
        </text>
        <Show when={status().boardUrl}>
          <text>  board {status().boardUrl}</text>
        </Show>
        <Show when={status().aborted}>
          <text>  aborted: {status().aborted}</text>
        </Show>
        <Show when={status().problems?.length}>
          <text>  preflight: {status().problems.join("; ")}</text>
        </Show>
        <text> </text>
        <text>  workers</text>
        <Show when={(status().workers ?? []).length === 0}>
          <text>    (none yet)</text>
        </Show>
        <For each={status().workers ?? []}>
          {(worker: any) => (
            <text>
              {"    "}
              {worker.sid}
              {" "}
              {worker.harness}/{worker.model}
              {worker.apiID ? "  [tab]" : ""}
            </text>
          )}
        </For>
        <text> </text>
        <text>  forum</text>
        <Show when={(status().posts ?? []).length === 0}>
          <text>    (no posts yet)</text>
        </Show>
        <For each={status().posts ?? []}>
          {(post: any) => (
            <text>
              {"    #"}
              {post.id}
              {" "}
              {post.alias}: {post.text}
            </text>
          )}
        </For>
        <Show when={status().pendingReview}>
          <text>  contract review pending (answer the dialog)</text>
        </Show>
        <Show when={status().delivered}>
          <text>
            {"  delivered "}
            {status().delivered.branch}
            {"  "}
            {status().delivered.summary}
          </text>
        </Show>
        <Show when={status().report}>
          <text>  report {status().report}</text>
        </Show>
        <Show when={status().state === "ABORTED" || status().state === "exited"}>
          <text>  log: {String(status().log || "").slice(-600)}</text>
        </Show>
        <text> </text>
        <text>  /delegate [mode: task] · /delegate-forum · palette: worker tabs, stop</text>
      </Show>
    </box>
  )
}

export default Plugin.define({
  id: "delegaitor.tui",
  setup(context) {
    context.keymap.layer(() => ({
      mode: "global",
      priority: 10,
      commands: [
        {
          id: "delegaitor.start",
          title: "delegAItor: start a run",
          group: "delegAItor",
          palette: true,
          suggested: true,
          slash: { name: "delegate", aliases: ["dlg"], arguments: true },
          run: (input: string | undefined) => {
            void startRun(context, input)
          },
        },
        {
          id: "delegaitor.forum",
          title: "delegAItor: forum and status",
          group: "delegAItor",
          palette: true,
          slash: { name: "delegate-forum", aliases: ["forum"] },
          run: () => {
            if (!context.ui.panel.open("delegaitor.forum")) {
              context.ui.toast.show({
                title: "delegAItor",
                message: "open a session first; the forum is a session panel",
                variant: "warning",
              })
            }
          },
        },
        {
          id: "delegaitor.tabs",
          title: "delegAItor: open worker tabs",
          group: "delegAItor",
          palette: true,
          slash: { name: "delegate-tabs" },
          run: () => {
            void openWorkerTabs(context)
          },
        },
        {
          id: "delegaitor.stop",
          title: "delegAItor: stop the run",
          group: "delegAItor",
          palette: true,
          run: () => {
            void stopRun(context)
          },
        },
      ],
    }))

    return context.ui.slot({
      append: "session.panel",
      render: (panel: any) => (
        <Show when={panel.name === "delegaitor.forum"}>
          <ForumPanel panel={panel} />
        </Show>
      ),
    })
  },
})
